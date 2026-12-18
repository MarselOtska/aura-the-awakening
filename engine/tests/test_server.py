import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from aura_engine.server import Settings, create_app


class Clock:
    def __init__(self) -> None:
        self.offset = 0.0

    def __call__(self) -> float:
        return time.time() + self.offset


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def client(clock):
    settings = Settings(public_origin="https://192.168.1.20:8443", hello_timeout_s=0.3,
                        sweep_interval_s=3600, secret=b"test-secret-test-secret-test-sec", clock=clock)
    with TestClient(create_app(settings)) as c:
        yield c


def new_session(client):
    r = client.post("/api/sessions")
    assert r.status_code == 201
    return r.json()


def pair_token(data):
    return data["pairUrl"].split("&t=", 1)[1]


def hello(ws, role, token):
    ws.send_json({"v": 1, "type": "hello", "role": role, "token": token, "client": {"ua": "t", "caps": []}})
    return ws.receive_json()


def expect_close(ws, code):
    with pytest.raises(WebSocketDisconnect) as e:
        ws.receive_json()
    assert e.value.code == code


def test_health(client):
    r = client.get("/api/health")
    body = r.json()
    assert body["ok"] is True and set(body["engine"]) == {"camera", "mediapipe"}
    assert r.headers["referrer-policy"] == "no-referrer"


def test_create_session_shape(client):
    data = new_session(client)
    assert data["sessionId"].startswith("s_")
    assert data["pairUrl"].startswith(f"https://192.168.1.20:8443/phone.html#s={data['sessionId']}&t=")
    assert data["qrSvg"].startswith("<svg")
    assert data["expiresAt"] - time.time() == pytest.approx(120, abs=3)
    assert "?" not in data["pairUrl"]  # token only in the fragment


def test_pair_flow_relay_and_peer_events(client):
    data = new_session(client)
    sid = data["sessionId"]
    with client.websocket_connect(f"/ws/{sid}") as desk:
        w = hello(desk, "desktop", data["desktopToken"])
        assert w["type"] == "welcome" and w["role"] == "desktop" and w["peers"] == ["desktop"]
        with client.websocket_connect(f"/ws/{sid}") as phone:
            w2 = hello(phone, "phone", pair_token(data))
            assert w2["peers"] == ["desktop", "phone"]
            assert desk.receive_json() == {"v": 1, "type": "peer", "role": "phone", "state": "joined"}
            msg = {"v": 1, "type": "landmarks", "seq": 1, "t": 5,
                   "face": {"yaw": 0.1, "pitch": 0, "roll": 0, "nose": [0.5, 0.5], "conf": 0.9}}
            phone.send_json(msg)
            got = desk.receive_json()
            assert isinstance(got.pop("srvT"), int)
            assert got.pop("from") == "phone"
            assert got == msg
            phone.send_json({"v": 1, "type": "ping", "t": 42})
            pong = phone.receive_json()
            assert pong["type"] == "pong" and pong["t"] == 42
            desk.send_json({"v": 1, "type": "rtc", "kind": "answer", "data": {}})
            assert phone.receive_json()["kind"] == "answer"
            phone.send_text("not json")  # ignored, connection survives
            phone.send_json({"v": 1, "type": "unknown-thing"})
            assert desk.receive_json()["type"] == "unknown-thing"
        assert desk.receive_json() == {"v": 1, "type": "peer", "role": "phone", "state": "left"}


def test_engine_joins_with_desktop_token(client):
    data = new_session(client)
    sid = data["sessionId"]
    with client.websocket_connect(f"/ws/{sid}") as desk, client.websocket_connect(f"/ws/{sid}") as eng:
        hello(desk, "desktop", data["desktopToken"])
        w = hello(eng, "engine", data["desktopToken"])
        assert w["role"] == "engine"
        assert desk.receive_json()["role"] == "engine"
        eng.send_json({"v": 1, "type": "stats", "fps": 30})
        assert desk.receive_json()["fps"] == 30


def test_pair_token_reuse_rejected(client):
    data = new_session(client)
    sid = data["sessionId"]
    with client.websocket_connect(f"/ws/{sid}") as phone:
        hello(phone, "phone", pair_token(data))
    with client.websocket_connect(f"/ws/{sid}") as again:
        again.send_json({"v": 1, "type": "hello", "role": "phone", "token": pair_token(data)})
        expect_close(again, 4403)


def test_role_taken(client):
    data = new_session(client)
    sid = data["sessionId"]
    with client.websocket_connect(f"/ws/{sid}") as a:
        hello(a, "desktop", data["desktopToken"])
        with client.websocket_connect(f"/ws/{sid}") as b:
            b.send_json({"v": 1, "type": "hello", "role": "desktop", "token": data["desktopToken"]})
            expect_close(b, 4403)


@pytest.mark.parametrize("role,which", [("desktop", "pair"), ("phone", "desktop"), ("engine", "pair")])
def test_wrong_role_token(client, role, which):
    data = new_session(client)
    token = pair_token(data) if which == "pair" else data["desktopToken"]
    with client.websocket_connect(f"/ws/{data['sessionId']}") as ws:
        ws.send_json({"v": 1, "type": "hello", "role": role, "token": token})
        expect_close(ws, 4401)


def test_token_for_other_session_rejected(client):
    a, b = new_session(client), new_session(client)
    with client.websocket_connect(f"/ws/{b['sessionId']}") as ws:
        ws.send_json({"v": 1, "type": "hello", "role": "desktop", "token": a["desktopToken"]})
        expect_close(ws, 4401)


def test_bad_hello_and_timeout(client):
    data = new_session(client)
    with client.websocket_connect(f"/ws/{data['sessionId']}") as ws:
        ws.send_json({"v": 1, "type": "landmarks"})
        expect_close(ws, 4401)
    with client.websocket_connect(f"/ws/{data['sessionId']}") as ws:
        t0 = time.monotonic()
        expect_close(ws, 4401)  # nothing sent: hello timeout (0.3 s in tests)
        assert time.monotonic() - t0 < 2


def test_expired_pair_token(client, clock):
    data = new_session(client)
    clock.offset = 121
    with client.websocket_connect(f"/ws/{data['sessionId']}") as ws:
        ws.send_json({"v": 1, "type": "hello", "role": "phone", "token": pair_token(data)})
        expect_close(ws, 4401)


def test_expired_session_closes_4408(client, clock):
    data = new_session(client)
    sid = data["sessionId"]
    with client.websocket_connect(f"/ws/{sid}") as desk:
        hello(desk, "desktop", data["desktopToken"])
        clock.offset = 31 * 60
        client.portal.call(client.app.state.hub.sweep)
        expect_close(desk, 4408)
    with client.websocket_connect(f"/ws/{sid}") as ws:
        ws.send_json({"v": 1, "type": "hello", "role": "desktop", "token": data["desktopToken"]})
        expect_close(ws, 4408)


def test_revoke_closes_both_4410(client):
    data = new_session(client)
    sid = data["sessionId"]
    with client.websocket_connect(f"/ws/{sid}") as desk, client.websocket_connect(f"/ws/{sid}") as phone:
        hello(desk, "desktop", data["desktopToken"])
        hello(phone, "phone", pair_token(data))
        assert desk.receive_json()["state"] == "joined"
        r = client.delete(f"/api/sessions/{sid}", headers={"Authorization": f"Bearer {data['desktopToken']}"})
        assert r.status_code == 204
        expect_close(desk, 4410)
        expect_close(phone, 4410)
    with client.websocket_connect(f"/ws/{sid}") as ws:
        ws.send_json({"v": 1, "type": "hello", "role": "desktop", "token": data["desktopToken"]})
        expect_close(ws, 4410)


def test_phone_bye_revokes(client):
    data = new_session(client)
    sid = data["sessionId"]
    with client.websocket_connect(f"/ws/{sid}") as desk, client.websocket_connect(f"/ws/{sid}") as phone:
        hello(desk, "desktop", data["desktopToken"])
        hello(phone, "phone", pair_token(data))
        desk.receive_json()
        phone.send_json({"v": 1, "type": "bye"})
        expect_close(desk, 4410)


def test_delete_requires_desktop_token(client):
    data = new_session(client)
    sid = data["sessionId"]
    assert client.delete(f"/api/sessions/{sid}").status_code == 401
    bad = {"Authorization": f"Bearer {pair_token(data)}"}
    assert client.delete(f"/api/sessions/{sid}", headers=bad).status_code == 401
    other = new_session(client)
    wrong = {"Authorization": f"Bearer {other['desktopToken']}"}
    assert client.delete(f"/api/sessions/{sid}", headers=wrong).status_code == 401


def test_rtc_offer_requires_auth(client):
    assert client.post("/api/rtc/offer", json={"sdp": "x", "type": "offer"}).status_code == 401


# ---------------------------------------------------------------- phone resume


def test_phone_drops_and_rejoins_with_resume_token(client):
    data = new_session(client)
    sid = data["sessionId"]
    with client.websocket_connect(f"/ws/{sid}") as desk:
        hello(desk, "desktop", data["desktopToken"])
        with client.websocket_connect(f"/ws/{sid}") as phone:
            w = hello(phone, "phone", pair_token(data))
            resume = w["resumeToken"]
            assert resume and resume != pair_token(data)
        assert desk.receive_json()["state"] == "joined"
        assert desk.receive_json()["state"] == "left"
        for _ in range(2):  # reusable across several drops
            with client.websocket_connect(f"/ws/{sid}") as phone:
                w = hello(phone, "phone", resume)
                assert w["type"] == "welcome" and w["role"] == "phone"
                assert w["resumeToken"] == resume
                assert desk.receive_json() == {"v": 1, "type": "peer", "role": "phone", "state": "joined"}
                phone.send_json({"v": 1, "type": "touch", "seq": 1, "t": 1, "action": "tap"})
                assert desk.receive_json()["action"] == "tap"
            assert desk.receive_json()["state"] == "left"


def test_second_concurrent_phone_with_resume_token_4403(client):
    data = new_session(client)
    sid = data["sessionId"]
    with client.websocket_connect(f"/ws/{sid}") as phone:
        resume = hello(phone, "phone", pair_token(data))["resumeToken"]
        with client.websocket_connect(f"/ws/{sid}") as other:
            other.send_json({"v": 1, "type": "hello", "role": "phone", "token": resume})
            expect_close(other, 4403)


def test_resume_token_rejected_after_revoke(client):
    data = new_session(client)
    sid = data["sessionId"]
    with client.websocket_connect(f"/ws/{sid}") as phone:
        resume = hello(phone, "phone", pair_token(data))["resumeToken"]
    client.delete(f"/api/sessions/{sid}", headers={"Authorization": f"Bearer {data['desktopToken']}"})
    with client.websocket_connect(f"/ws/{sid}") as ws:
        ws.send_json({"v": 1, "type": "hello", "role": "phone", "token": resume})
        expect_close(ws, 4410)


def test_resume_token_rejected_after_session_expiry(client, clock):
    data = new_session(client)
    sid = data["sessionId"]
    with client.websocket_connect(f"/ws/{sid}") as phone:
        resume = hello(phone, "phone", pair_token(data))["resumeToken"]
    clock.offset = 31 * 60
    with client.websocket_connect(f"/ws/{sid}") as ws:
        ws.send_json({"v": 1, "type": "hello", "role": "phone", "token": resume})
        expect_close(ws, 4408)


def test_resume_token_not_valid_for_desktop_or_other_session(client):
    a, b = new_session(client), new_session(client)
    with client.websocket_connect(f"/ws/{a['sessionId']}") as phone:
        resume = hello(phone, "phone", pair_token(a))["resumeToken"]
    for sid, role in ((a["sessionId"], "desktop"), (a["sessionId"], "engine"), (b["sessionId"], "phone")):
        with client.websocket_connect(f"/ws/{sid}") as ws:
            ws.send_json({"v": 1, "type": "hello", "role": role, "token": resume})
            expect_close(ws, 4401)
    r = client.delete(f"/api/sessions/{a['sessionId']}", headers={"Authorization": f"Bearer {resume}"})
    assert r.status_code == 401


def test_pair_token_still_single_use_after_resume_exists(client):
    data = new_session(client)
    sid = data["sessionId"]
    with client.websocket_connect(f"/ws/{sid}") as phone:
        hello(phone, "phone", pair_token(data))
    with client.websocket_connect(f"/ws/{sid}") as ws:
        ws.send_json({"v": 1, "type": "hello", "role": "phone", "token": pair_token(data)})
        expect_close(ws, 4403)

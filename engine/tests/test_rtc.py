"""End-to-end WebRTC ingest: aiortc client sends a video track, desktop receives landmarks."""

import asyncio
import fractions

import numpy as np
import pytest
from fastapi.testclient import TestClient

from aura_engine.server import Settings, create_app
from aura_engine.vision import MODELS_DIR, models_available

pytestmark = pytest.mark.skipif(
    not models_available() or not (MODELS_DIR / "sample_portrait.jpg").is_file(),
    reason="models or sample images not downloaded",
)


def test_rtc_offer_feeds_pipeline():
    import cv2
    from aiortc import RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
    from av import VideoFrame

    bgr = cv2.resize(cv2.imread(str(MODELS_DIR / "sample_portrait.jpg")), (480, 600))
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

    class Still(VideoStreamTrack):
        async def recv(self):
            pts, _ = await self.next_timestamp()
            frame = VideoFrame.from_ndarray(np.ascontiguousarray(rgb), format="rgb24")
            frame.pts, frame.time_base = pts, fractions.Fraction(1, 90000)
            return frame

    settings = Settings(public_origin="https://127.0.0.1:8443", secret=b"x" * 32, sweep_interval_s=3600)
    with TestClient(create_app(settings)) as client:
        data = client.post("/api/sessions").json()
        with client.websocket_connect(f"/ws/{data['sessionId']}") as desk:
            desk.send_json({"v": 1, "type": "hello", "role": "desktop", "token": data["desktopToken"]})
            assert desk.receive_json()["type"] == "welcome"

            async def run_client():
                pc = RTCPeerConnection()
                pc.addTrack(Still())
                await pc.setLocalDescription(await pc.createOffer())
                resp = await asyncio.to_thread(
                    client.post, "/api/rtc/offer",
                    json={"sdp": pc.localDescription.sdp, "type": "offer"},
                    headers={"Authorization": f"Bearer {data['desktopToken']}"},
                )
                assert resp.status_code == 200, resp.text
                answer = resp.json()
                await pc.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))

                def wait_landmarks():
                    for _ in range(200):
                        msg = desk.receive_json()
                        if msg["type"] == "landmarks" and "face" in msg:
                            return msg
                    return None

                msg = await asyncio.wait_for(asyncio.to_thread(wait_landmarks), 30)
                await pc.close()
                return msg

            msg = asyncio.run(run_client())
            assert msg is not None
            assert set(msg["face"]) == {"yaw", "pitch", "roll", "nose", "conf"}
            assert isinstance(msg["srvT"], int)

"""FastAPI app: pairing REST, session WebSocket relay, QR, static web, WebRTC ingest."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import segno
from fastapi import FastAPI, Header, HTTPException, Request, Response, WebSocket
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.websockets import WebSocketDisconnect, WebSocketState

from . import __version__
from .netutil import CERT_DIR, ENGINE_ROOT, lan_ip
from .security import (
    DESKTOP_TOKEN_TTL_S,
    PAIR_TTL_S,
    SESSION_IDLE_TTL_S,
    Clock,
    NonceStore,
    TokenError,
    TokenSigner,
)
from .sessions import RoleTaken, Session, SessionRegistry
from .vision import models_available

log = logging.getLogger("aura.server")

CLOSE_BAD_TOKEN = 4401
CLOSE_FORBIDDEN = 4403
CLOSE_EXPIRED = 4408
CLOSE_REVOKED = 4410
MAX_MESSAGE_BYTES = 64 * 1024
MAX_SESSIONS = 64
RESUME_ROLE = "phone-resume"
SERVER_ONLY_TYPES = {"hello", "welcome", "peer", "pong"}


@dataclass
class Settings:
    port: int = 8443
    scheme: str = "https"
    public_origin: str | None = None  # e.g. https://192.168.1.20:8443 (else LAN IP + port)
    web_dist: Path | None = None
    hello_timeout_s: float = 5.0
    sweep_interval_s: float = 5.0
    pair_ttl_s: int = PAIR_TTL_S
    session_idle_ttl_s: int = SESSION_IDLE_TTL_S
    secret: bytes | None = None
    clock: Clock = time.time
    camera_index: int | None = None  # run the local webcam pipeline in-process
    extra: dict[str, Any] = field(default_factory=dict)

    def origin(self) -> str:
        if self.public_origin:
            return self.public_origin.rstrip("/")
        env = os.environ.get("AURA_PUBLIC_ORIGIN")
        if env:
            return env.rstrip("/")
        return f"{self.scheme}://{lan_ip()}:{self.port}"


class WsPeer:
    def __init__(self, ws: WebSocket, role: str) -> None:
        self.ws, self.role = ws, role
        self.closed = False

    async def send_json(self, data: dict[str, Any]) -> None:
        if self.closed or self.ws.application_state != WebSocketState.CONNECTED:
            return
        try:
            await self.ws.send_text(json.dumps(data, separators=(",", ":")))
        except (RuntimeError, WebSocketDisconnect, OSError):
            self.closed = True

    async def close(self, code: int, reason: str = "") -> None:
        if self.closed:
            return
        self.closed = True
        with contextlib.suppress(RuntimeError, WebSocketDisconnect, OSError):
            await self.ws.close(code=code, reason=reason)


def now_ms() -> int:
    return int(time.time() * 1000)


def qr_svg(url: str) -> str:
    return segno.make(url, error="m").svg_inline(scale=6, border=2, dark="#0b0b10", light="#ffffff")


class Hub:
    """Server state shared by REST and WS handlers."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.signer = TokenSigner(settings.secret, settings.clock)
        self.nonces = NonceStore(settings.clock)
        self.registry = SessionRegistry(settings.clock, settings.session_idle_ttl_s)
        self.camera_active = False

    async def broadcast(self, session: Session, msg: dict[str, Any], exclude: str | None = None) -> None:
        for role, peer in list(session.peers.items()):
            if role != exclude:
                await peer.send_json(msg)

    async def revoke(self, sid: str) -> bool:
        existed = self.registry.get(sid) is not None
        for peer in self.registry.revoke(sid):
            await peer.close(CLOSE_REVOKED, "revoked")
        return existed

    async def sweep(self) -> None:
        for _, peers in self.registry.sweep():
            for peer in peers:
                await peer.close(CLOSE_EXPIRED, "expired")

    async def publish_engine(self, msg: dict[str, Any]) -> None:
        """In-process engine output goes to every live session's desktop."""
        msg = {**msg, "srvT": now_ms()}
        for session in self.registry.active():
            desktop = session.peers.get("desktop")
            if desktop is not None:
                await desktop.send_json(msg)

    def bearer(self, authorization: str | None, sid: str | None = None) -> Any:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(401, "missing bearer token")
        try:
            return self.signer.verify(authorization[7:].strip(), sid=sid, roles=("desktop",))
        except TokenError as exc:
            raise HTTPException(401, exc.reason) from exc


def default_web_dist() -> Path | None:
    env = os.environ.get("AURA_WEB_DIST")
    path = Path(env) if env else ENGINE_ROOT.parent / "web" / "dist"
    return path if path.is_dir() else None


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings(web_dist=default_web_dist())
    hub = Hub(settings)
    rtc_holder: dict[str, Any] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async def sweeper() -> None:
            while True:
                await asyncio.sleep(settings.sweep_interval_s)
                await hub.sweep()

        task = asyncio.create_task(sweeper())
        camera = _start_camera(hub, settings) if settings.camera_index is not None else None
        try:
            yield
        finally:
            task.cancel()
            if camera is not None:
                await camera()
            if "rtc" in rtc_holder:
                await rtc_holder["rtc"].close_all()
            for session in hub.registry.active():
                await hub.revoke(session.sid)

    app = FastAPI(title="AURA engine", version=__version__, lifespan=lifespan)
    app.state.hub = hub

    @app.middleware("http")
    async def headers(request: Request, call_next: Any) -> Response:
        response: Response = await call_next(request)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "version": __version__,
            "engine": {"camera": hub.camera_active, "mediapipe": models_available()},
        }

    @app.post("/api/sessions", status_code=201)
    async def create_session() -> dict[str, Any]:
        await hub.sweep()
        if len(hub.registry) >= MAX_SESSIONS:
            raise HTTPException(503, "too many sessions")
        session = hub.registry.create()
        desktop_token, _ = hub.signer.issue(session.sid, "desktop", DESKTOP_TOKEN_TTL_S)
        pair_token, pair = hub.signer.issue(session.sid, "phone", settings.pair_ttl_s)
        session.pair_nonce = pair.nonce
        pair_url = f"{settings.origin()}/phone.html#s={session.sid}&t={pair_token}"
        return {
            "sessionId": session.sid,
            "desktopToken": desktop_token,
            "pairUrl": pair_url,
            "qrSvg": qr_svg(pair_url),
            "expiresAt": pair.exp,
            "sessionExpiresAt": session.expires_at,
        }

    @app.delete("/api/sessions/{sid}", status_code=204)
    async def delete_session(sid: str, authorization: str | None = Header(default=None)) -> Response:
        hub.bearer(authorization, sid)
        if not await hub.revoke(sid):
            raise HTTPException(404, "unknown session")
        return Response(status_code=204)

    @app.post("/api/rtc/offer")
    async def rtc_offer(request: Request, authorization: str | None = Header(default=None)) -> dict[str, str]:
        token = hub.bearer(authorization)
        session = hub.registry.get(token.sid)
        if session is None:
            raise HTTPException(404, "unknown session")
        if not models_available():
            raise HTTPException(503, "mediapipe models missing")
        body = await request.json()
        if not isinstance(body, dict) or body.get("type") != "offer" or not isinstance(body.get("sdp"), str):
            raise HTTPException(400, "expected {sdp, type:'offer'}")
        if "rtc" not in rtc_holder:
            from .rtc import RtcReceiver  # aiortc import is heavy; load on first use

            rtc_holder["rtc"] = RtcReceiver()

        async def sink(msg: dict[str, Any]) -> None:
            live = hub.registry.get(token.sid)
            if live is not None:
                await hub.broadcast(live, {**msg, "srvT": now_ms()}, exclude="engine")

        return await rtc_holder["rtc"].accept_offer(token.sid, body["sdp"], "offer", sink)

    @app.get("/api/cert")
    async def cert() -> Response:
        path = CERT_DIR / "cert.pem"
        if not path.is_file():
            raise HTTPException(404, "no certificate (server runs without TLS)")
        return FileResponse(path, media_type="application/x-x509-ca-cert", filename="aura-engine.crt")

    @app.websocket("/ws/{sid}")
    async def session_socket(ws: WebSocket, sid: str) -> None:
        await ws.accept()
        joined = await _handshake(hub, ws, sid)
        if joined is None:
            return
        session, peer = joined
        try:
            await _relay_loop(hub, ws, session, peer)
        finally:
            if hub.registry.release(session, peer.role, peer):
                await hub.broadcast(session, {"v": 1, "type": "peer", "role": peer.role, "state": "left"})

    if settings.web_dist is not None and settings.web_dist.is_dir():
        app.mount("/", StaticFiles(directory=settings.web_dist, html=True), name="web")
    else:
        @app.get("/")
        async def index() -> JSONResponse:
            return JSONResponse({"aura": "engine", "web": "not built (run the web build)"})

    return app


async def _handshake(hub: Hub, ws: WebSocket, sid: str) -> tuple[Session, WsPeer] | None:
    async def reject(code: int, reason: str) -> None:
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await ws.close(code=code, reason=reason)

    try:
        raw = await asyncio.wait_for(ws.receive_text(), timeout=hub.settings.hello_timeout_s)
        hello = json.loads(raw)
    except TimeoutError:
        await reject(CLOSE_BAD_TOKEN, "hello timeout")
        return None
    except (ValueError, KeyError):
        await reject(CLOSE_BAD_TOKEN, "bad hello")
        return None
    except WebSocketDisconnect:
        return None
    if not isinstance(hello, dict) or hello.get("type") != "hello":
        await reject(CLOSE_BAD_TOKEN, "expected hello")
        return None
    role = hello.get("role")
    if role not in ("desktop", "phone", "engine"):
        await reject(CLOSE_BAD_TOKEN, "bad role")
        return None
    token_roles = ("phone", RESUME_ROLE) if role == "phone" else ("desktop",)
    try:
        payload = hub.signer.verify(str(hello.get("token", "")), sid=sid, roles=token_roles)
    except TokenError as exc:
        await reject(CLOSE_BAD_TOKEN, exc.reason)
        return None
    session = hub.registry.get(sid)
    if session is None:
        ended = hub.registry.ended_reason(sid)
        code = {"revoked": CLOSE_REVOKED, "expired": CLOSE_EXPIRED}.get(ended or "", CLOSE_BAD_TOKEN)
        await reject(code, ended or "unknown session")
        return None
    resuming = payload.role == RESUME_ROLE
    expected_nonce = session.resume_nonce if resuming else session.pair_nonce
    if role == "phone" and (not expected_nonce or payload.nonce != expected_nonce):
        await reject(CLOSE_BAD_TOKEN, "stale token")
        return None
    if role in session.peers:
        await reject(CLOSE_FORBIDDEN, "role taken")
        return None
    if role == "phone" and not resuming and not hub.nonces.burn(payload.nonce, payload.exp):
        await reject(CLOSE_FORBIDDEN, "token reused")
        return None
    peer = WsPeer(ws, role)
    try:
        hub.registry.claim(session, role, peer)
    except RoleTaken:
        await reject(CLOSE_FORBIDDEN, "role taken")
        return None
    welcome: dict[str, Any] = {
        "v": 1, "type": "welcome", "sid": sid, "role": role,
        "peers": session.roles(), "expiresAt": session.expires_at,
    }
    if role == "phone":
        if not session.resume_token:
            # Reusable while the session lives; validity is bounded by the session
            # (revoke/expiry remove it), the token exp is only an upper bound.
            session.resume_token, resume = hub.signer.issue(sid, RESUME_ROLE, DESKTOP_TOKEN_TTL_S)
            session.resume_nonce = resume.nonce
        welcome["resumeToken"] = session.resume_token
    await peer.send_json(welcome)
    await hub.broadcast(session, {"v": 1, "type": "peer", "role": role, "state": "joined"}, exclude=role)
    return session, peer


async def _relay_loop(hub: Hub, ws: WebSocket, session: Session, peer: WsPeer) -> None:
    while True:
        try:
            raw = await ws.receive_text()
        except (WebSocketDisconnect, RuntimeError):
            return
        if peer.closed or hub.registry.get(session.sid) is not session:
            return
        if len(raw) > MAX_MESSAGE_BYTES:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
            continue
        hub.registry.touch(session)
        kind = msg["type"]
        if kind == "ping":
            await peer.send_json({"v": 1, "type": "pong", "t": msg.get("t"), "srvT": now_ms()})
            continue
        if kind == "bye":
            await hub.revoke(session.sid)
            return
        if kind in SERVER_ONLY_TYPES:
            continue
        msg["srvT"] = now_ms()
        msg["from"] = peer.role
        await hub.broadcast(session, msg, exclude=peer.role)


def _start_camera(hub: Hub, settings: Settings) -> Any:
    """Start the in-process webcam pipeline; returns an async stopper or None."""
    from .runtime import VisionRunner

    if not models_available():
        log.warning("camera requested but MediaPipe models are missing")
        return None
    loop = asyncio.get_running_loop()

    def sink(msg: dict[str, Any]) -> None:
        loop.call_soon_threadsafe(lambda: asyncio.ensure_future(hub.publish_engine(msg)))

    runner = VisionRunner(sink)
    runner.start()
    source = runner.open_camera(settings.camera_index or 0)
    if source is None:
        from .pipeline import camera_help, probe_cameras

        log.warning(camera_help(settings.camera_index or 0, probe_cameras()))
        runner.stop()
        return None
    hub.camera_active = True

    async def stats_loop() -> None:
        while True:
            await asyncio.sleep(1.0)
            await hub.publish_engine(runner.stats_message())

    stats_task = asyncio.create_task(stats_loop())

    async def stop() -> None:
        stats_task.cancel()
        source.stop()
        await asyncio.to_thread(runner.stop)
        hub.camera_active = False

    return stop

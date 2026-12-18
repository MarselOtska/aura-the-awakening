"""`aura-engine camera`: local webcam -> pipeline -> session socket as role `engine`."""

from __future__ import annotations

import asyncio
import json
import ssl
import urllib.request
from typing import Any

from websockets.asyncio.client import connect

from .netutil import CERT_DIR
from .pipeline import camera_help, probe_cameras
from .runtime import Message, VisionRunner


def ssl_context(insecure: bool) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    cert = CERT_DIR / "cert.pem"
    if insecure:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    elif cert.is_file():
        ctx.load_verify_locations(cafile=str(cert))
    return ctx


def create_session(server: str, ctx: ssl.SSLContext | None) -> dict[str, Any]:
    req = urllib.request.Request(f"{server}/api/sessions", method="POST")
    with urllib.request.urlopen(req, context=ctx, timeout=10) as resp:  # noqa: S310
        return json.loads(resp.read())


async def run_camera(server: str, index: int, sid: str | None, token: str | None,
                     insecure: bool = False, width: int = 640, height: int = 480) -> int:
    https = server.startswith("https")
    ctx = ssl_context(insecure) if https else None
    if not sid or not token:
        created = create_session(server, ctx)
        sid, token = created["sessionId"], created["desktopToken"]
        print(f"created session {sid}\npair url: {created['pairUrl']}")
    queue: asyncio.Queue[Message] = asyncio.Queue(maxsize=64)
    loop = asyncio.get_running_loop()

    def sink(msg: Message) -> None:
        def put() -> None:
            if queue.full():  # drop oldest rather than stall the inference thread
                queue.get_nowait()
            queue.put_nowait(msg)

        loop.call_soon_threadsafe(put)

    runner = VisionRunner(sink)
    runner.start()
    source = runner.open_camera(index, width, height)
    if source is None:
        runner.stop()
        print(camera_help(index, probe_cameras()))
        return 2
    ws_url = server.replace("https://", "wss://").replace("http://", "ws://") + f"/ws/{sid}"
    try:
        async with connect(ws_url, ssl=ctx) as ws:
            await ws.send(json.dumps({"v": 1, "type": "hello", "role": "engine", "token": token,
                                      "client": {"ua": "aura-engine", "caps": ["camera"]}}))
            print("joined:", await ws.recv())

            async def stats() -> None:
                while True:
                    await asyncio.sleep(1.0)
                    await ws.send(json.dumps(runner.stats_message()))

            stats_task = asyncio.create_task(stats())
            try:
                while True:
                    await ws.send(json.dumps(await queue.get(), separators=(",", ":")))
            finally:
                stats_task.cancel()
    finally:
        source.stop()
        runner.stop()

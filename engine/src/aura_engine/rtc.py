"""aiortc receiver: a browser offers a video track, frames feed the CV pipeline."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import numpy as np
from aiortc import MediaStreamTrack, RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import MediaStreamError

from .runtime import Message, VisionRunner

log = logging.getLogger("aura.rtc")
AsyncSink = Callable[[Message], Awaitable[None]]


class RtcReceiver:
    """One peer connection per session; replaced when the same session offers again."""

    def __init__(self) -> None:
        self._pcs: dict[str, RTCPeerConnection] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    async def accept_offer(self, sid: str, sdp: str, kind: str, sink: AsyncSink) -> dict[str, str]:
        await self.close(sid)
        pc = RTCPeerConnection()
        self._pcs[sid] = pc
        loop = asyncio.get_running_loop()

        def thread_sink(msg: Message) -> None:
            loop.call_soon_threadsafe(lambda: self._spawn(sink(msg)))

        @pc.on("track")
        def on_track(track: MediaStreamTrack) -> None:
            if track.kind == "video":
                self._spawn(self._consume(track, thread_sink, sink))

        @pc.on("connectionstatechange")
        async def on_state() -> None:
            if pc.connectionState in ("failed", "closed"):
                await self.close(sid)

        await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type=kind))
        answer = await pc.createAnswer()
        await pc.setLocalDescription(answer)
        local = pc.localDescription
        return {"sdp": local.sdp, "type": local.type}

    def _spawn(self, coro: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _consume(self, track: MediaStreamTrack, thread_sink: Callable[[Message], None],
                       sink: AsyncSink) -> None:
        runner = VisionRunner(thread_sink)
        runner.start()
        last_stats = asyncio.get_running_loop().time()
        try:
            while True:
                frame = await track.recv()
                rgb: np.ndarray[Any, Any] = frame.to_ndarray(format="rgb24")  # type: ignore[attr-defined]
                runner.submit(np.ascontiguousarray(rgb[:, ::-1]))  # mirror for selfie coords
                now = asyncio.get_running_loop().time()
                if now - last_stats >= 1.0:
                    last_stats = now
                    await sink(runner.stats_message())
        except MediaStreamError:
            pass
        finally:
            await asyncio.to_thread(runner.stop)

    async def close(self, sid: str) -> None:
        pc = self._pcs.pop(sid, None)
        if pc is not None:
            with contextlib.suppress(Exception):
                await pc.close()

    async def close_all(self) -> None:
        for sid in list(self._pcs):
            await self.close(sid)

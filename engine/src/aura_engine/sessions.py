"""In-memory session registry with role slots, idle expiry and revocation."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from .security import SESSION_IDLE_TTL_S, Clock

ROLES = ("desktop", "phone", "engine")
TOMBSTONE_TTL_S = 10 * 60


class Peer(Protocol):
    role: str

    async def send_json(self, data: dict[str, Any]) -> None: ...

    async def close(self, code: int, reason: str = "") -> None: ...


class RoleTaken(Exception):
    pass


@dataclass
class Session:
    sid: str
    created: float
    last_seen: float
    idle_ttl_s: int
    pair_nonce: str = ""
    resume_nonce: str = ""  # nonce of the reusable phone resume token ("" until first pairing)
    resume_token: str = ""
    peers: dict[str, Peer] = field(default_factory=dict)

    @property
    def expires_at(self) -> int:
        return int(self.last_seen + self.idle_ttl_s)

    def roles(self) -> list[str]:
        return [r for r in ROLES if r in self.peers]


class SessionRegistry:
    def __init__(self, clock: Clock = time.time, idle_ttl_s: int = SESSION_IDLE_TTL_S) -> None:
        self._clock = clock
        self._idle_ttl_s = idle_ttl_s
        self._sessions: dict[str, Session] = {}
        self._tombstones: dict[str, tuple[str, float]] = {}  # sid -> (reason, at)

    def create(self) -> Session:
        now = self._clock()
        sid = "s_" + secrets.token_hex(12)
        session = Session(sid=sid, created=now, last_seen=now, idle_ttl_s=self._idle_ttl_s)
        self._sessions[sid] = session
        return session

    def get(self, sid: str) -> Session | None:
        session = self._sessions.get(sid)
        if session is not None and session.expires_at <= self._clock():
            self._bury(sid, "expired")
            return None
        return session

    def ended_reason(self, sid: str) -> str | None:
        """'expired' | 'revoked' for recently ended sessions, else None."""
        entry = self._tombstones.get(sid)
        return entry[0] if entry else None

    def touch(self, session: Session) -> None:
        session.last_seen = self._clock()

    def claim(self, session: Session, role: str, peer: Peer) -> None:
        if role not in ROLES:
            raise ValueError(role)
        if role in session.peers:
            raise RoleTaken(role)
        session.peers[role] = peer
        self.touch(session)

    def release(self, session: Session, role: str, peer: Peer) -> bool:
        if session.peers.get(role) is peer:
            del session.peers[role]
            return True
        return False

    def revoke(self, sid: str) -> list[Peer]:
        """Remove the session and return the peers that must be closed with 4410."""
        return self._bury(sid, "revoked")

    def sweep(self) -> list[tuple[Session, list[Peer]]]:
        """Expire idle sessions; returns (session, peers-to-close-with-4408)."""
        now = self._clock()
        out: list[tuple[Session, list[Peer]]] = []
        for sid, session in list(self._sessions.items()):
            if session.expires_at <= now:
                peers = list(session.peers.values())
                self._bury(sid, "expired")
                out.append((session, peers))
        for sid, (_, at) in list(self._tombstones.items()):
            if now - at > TOMBSTONE_TTL_S:
                del self._tombstones[sid]
        return out

    def _bury(self, sid: str, reason: str) -> list[Peer]:
        session = self._sessions.pop(sid, None)
        if session is None:
            return []
        self._tombstones[sid] = (reason, self._clock())
        peers = list(session.peers.values())
        session.peers.clear()
        return peers

    def active(self) -> list[Session]:
        return list(self._sessions.values())

    def __len__(self) -> int:
        return len(self._sessions)

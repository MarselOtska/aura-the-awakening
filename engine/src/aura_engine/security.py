"""Signed tokens per shared/PROTOCOL.md.

Token format: base64url(payload_json) + "." + base64url(HMAC-SHA256(secret, payload_b64)).
Payload: {sid, role, exp, nonce}. Signature check uses hmac.compare_digest.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

PAIR_TTL_S = 120
SESSION_IDLE_TTL_S = 30 * 60
DESKTOP_TOKEN_TTL_S = 12 * 60 * 60  # bounded by the session idle TTL anyway

Clock = Callable[[], float]


class TokenError(Exception):
    """Raised for any token that must be rejected. `reason` is machine-readable."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class TokenPayload:
    sid: str
    role: str
    exp: int
    nonce: str


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def load_secret() -> bytes:
    env = os.environ.get("AURA_SECRET")
    if env:
        return env.encode("utf-8")
    return secrets.token_bytes(32)


class TokenSigner:
    def __init__(self, secret: bytes | None = None, clock: Clock = time.time) -> None:
        self._secret = secret if secret is not None else load_secret()
        if len(self._secret) < 16:
            raise ValueError("secret must be at least 16 bytes")
        self._clock = clock

    def _sign(self, body: str) -> str:
        mac = hmac.new(self._secret, body.encode("ascii"), hashlib.sha256).digest()
        return _b64e(mac)

    def issue(self, sid: str, role: str, ttl_s: int) -> tuple[str, TokenPayload]:
        payload = TokenPayload(
            sid=sid, role=role, exp=int(self._clock()) + ttl_s, nonce=secrets.token_urlsafe(12)
        )
        raw = json.dumps(
            {"sid": payload.sid, "role": payload.role, "exp": payload.exp, "nonce": payload.nonce},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        body = _b64e(raw)
        return f"{body}.{self._sign(body)}", payload

    def verify(
        self, token: str, *, sid: str | None = None, roles: tuple[str, ...] | None = None
    ) -> TokenPayload:
        if not isinstance(token, str) or token.count(".") != 1 or len(token) > 1024:
            raise TokenError("malformed")
        body, sig = token.split(".", 1)
        if not hmac.compare_digest(self._sign(body), sig):
            raise TokenError("bad-signature")
        try:
            data = json.loads(_b64d(body))
            payload = TokenPayload(
                sid=str(data["sid"]), role=str(data["role"]), exp=int(data["exp"]),
                nonce=str(data["nonce"]),
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise TokenError("malformed") from exc
        if payload.exp <= self._clock():
            raise TokenError("expired")
        if sid is not None and not hmac.compare_digest(payload.sid, sid):
            raise TokenError("wrong-session")
        if roles is not None and payload.role not in roles:
            raise TokenError("wrong-role")
        return payload


class NonceStore:
    """Single-use nonce registry. burn() returns False if the nonce was already used."""

    def __init__(self, clock: Clock = time.time) -> None:
        self._used: dict[str, int] = {}
        self._lock = threading.Lock()
        self._clock = clock

    def burn(self, nonce: str, exp: int) -> bool:
        with self._lock:
            self._prune()
            if nonce in self._used:
                return False
            self._used[nonce] = exp
            return True

    def is_burned(self, nonce: str) -> bool:
        with self._lock:
            return nonce in self._used

    def _prune(self) -> None:
        now = self._clock()
        for key in [k for k, exp in self._used.items() if exp <= now]:
            del self._used[key]

    def __len__(self) -> int:
        return len(self._used)

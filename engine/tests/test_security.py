import pytest

from aura_engine.security import NonceStore, TokenError, TokenSigner, _b64d, _b64e


class FakeClock:
    def __init__(self, t: float = 1_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


SECRET = b"0123456789abcdef0123456789abcdef"


def test_sign_and_verify_roundtrip():
    signer = TokenSigner(SECRET, FakeClock())
    token, payload = signer.issue("s_1", "phone", 120)
    got = signer.verify(token, sid="s_1", roles=("phone",))
    assert got == payload
    assert got.exp == 1_000_120


def test_expired_token_rejected():
    clock = FakeClock()
    signer = TokenSigner(SECRET, clock)
    token, _ = signer.issue("s_1", "phone", 120)
    clock.t += 119
    signer.verify(token)
    clock.t += 1
    with pytest.raises(TokenError) as e:
        signer.verify(token)
    assert e.value.reason == "expired"


@pytest.mark.parametrize("mutate", [
    lambda body, sig: body[:-2] + ("A" if body[-2] != "A" else "B") + body[-1:] + "." + sig,
    lambda body, sig: body + "." + sig[:-1] + ("A" if sig[-1] != "A" else "B"),
    lambda body, sig: body + "." + "",
    lambda body, sig: "garbage",
    lambda body, sig: body + "." + sig + ".x",
])
def test_tampered_token_rejected(mutate):
    signer = TokenSigner(SECRET, FakeClock())
    token, _ = signer.issue("s_1", "desktop", 60)
    body, sig = token.split(".")
    with pytest.raises(TokenError):
        signer.verify(mutate(body, sig))


def test_forged_payload_with_other_secret_rejected():
    a = TokenSigner(SECRET, FakeClock())
    b = TokenSigner(b"another-secret-of-sufficient-len", FakeClock())
    token, _ = b.issue("s_1", "desktop", 60)
    with pytest.raises(TokenError) as e:
        a.verify(token)
    assert e.value.reason == "bad-signature"


def test_role_escalation_by_editing_payload_rejected():
    signer = TokenSigner(SECRET, FakeClock())
    token, _ = signer.issue("s_1", "phone", 60)
    body, sig = token.split(".")
    forged = _b64e(_b64d(body).replace(b'"phone"', b'"desktop"'))
    with pytest.raises(TokenError) as e:
        signer.verify(f"{forged}.{sig}")
    assert e.value.reason == "bad-signature"


def test_wrong_session_and_role():
    signer = TokenSigner(SECRET, FakeClock())
    token, _ = signer.issue("s_1", "phone", 60)
    with pytest.raises(TokenError) as e:
        signer.verify(token, sid="s_2")
    assert e.value.reason == "wrong-session"
    with pytest.raises(TokenError) as e:
        signer.verify(token, roles=("desktop",))
    assert e.value.reason == "wrong-role"


def test_nonce_single_use_and_prune():
    clock = FakeClock()
    store = NonceStore(clock)
    assert store.burn("n1", int(clock.t) + 120)
    assert not store.burn("n1", int(clock.t) + 120)
    clock.t += 121
    store.burn("n2", int(clock.t) + 5)  # triggers prune
    assert not store.is_burned("n1")
    assert len(store) == 1


def test_short_secret_refused():
    with pytest.raises(ValueError):
        TokenSigner(b"short")


def test_unique_nonces():
    signer = TokenSigner(SECRET, FakeClock())
    nonces = {signer.issue("s", "phone", 10)[1].nonce for _ in range(200)}
    assert len(nonces) == 200

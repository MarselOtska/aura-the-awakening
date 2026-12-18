# AURA engine (Python)

Pairing and relay server, local computer-vision pipeline and gesture interpretation for
AURA: The Awakening. The wire contract is `../shared/PROTOCOL.md`.

## Setup

```bash
cd engine
uv sync                          # Python 3.12, installs deps into .venv
uv run aura-engine fetch-models  # MediaPipe .task models + sample images -> engine/models/ (gitignored)
uv run pytest                    # full test suite
```

## Run

```bash
uv run aura-engine serve --port 8443            # HTTPS on 0.0.0.0, cert generated into engine/.certs/
uv run aura-engine serve --camera 0             # also run the local webcam pipeline in-process
uv run aura-engine camera --index 0 --sid <sid> --token <desktopToken>   # publish as role "engine"
uv run aura-engine camera --index 0             # no sid: creates a session and prints its pairUrl
uv run aura-engine bench [--webcam --index 0]   # writes ../docs/benchmarks/engine-<date>.{json,md}
# camera and bench accept --width/--height (default 640x480)
```

If `../web/dist` exists it is served at `/` (`index.html`, `phone.html`, `site.html`).
Override with `AURA_WEB_DIST`. Other env vars: `AURA_SECRET` (token HMAC secret, else
random per process), `AURA_LAN_IP`, `AURA_PUBLIC_ORIGIN` (origin used in `pairUrl`).

Endpoints: `POST /api/sessions`, `DELETE /api/sessions/{sid}` (Bearer desktop token),
`GET /api/health`, `GET /api/cert`, `POST /api/rtc/offer` (Bearer desktop token,
body `{sdp, type:"offer"}`), `WS /ws/{sid}`.

Notes on the contract as implemented:
- `POST /api/sessions` `expiresAt` is the pair-token (QR) expiry; `sessionExpiresAt` is the idle session expiry.
- Relayed messages get `srvT` and `from` (sender role) added; everything else is verbatim.
- A wrong-role token in `hello` closes with 4401. A burned pair token or occupied role closes with 4403.
- `welcome` for the phone carries a reusable `resumeToken` for automatic reconnection (see PROTOCOL.md).
- When `actions` are enabled (default) the engine also publishes `{type:"actions", actions:[GameAction...]}`; clients that do not know the type ignore it.

## Camera problems

If the webcam cannot be opened or sends no frame within 3 s, `camera` and `bench --webcam`
exit with code 2. They print the camera indices that work (probing 0 to 4) and, on macOS, the fix:
System Settings > Privacy & Security > Camera, enable your terminal app, then restart it.
If the camera is unplugged while running, tracking reports `lost`. The engine keeps
trying to reopen it with backoff and resumes on its own.

## Trusting the certificate on a phone

The server uses a self-signed certificate (SAN: `localhost`, `127.0.0.1`, LAN IP). It is
regenerated when the LAN IP changes, so re-trust after switching networks.

- Quick path: open `https://<lan-ip>:8443/` on the phone and accept the warning. Camera and
  motion sensors work once the page is in a secure context.
- iOS, permanent: open `https://<lan-ip>:8443/api/cert`, install the profile (Settings >
  General > VPN and Device Management), then enable it under Settings > General > About >
  Certificate Trust Settings.
- Android, permanent: download `/api/cert`, then Settings > Security > Encryption and
  credentials > Install a certificate > CA certificate.

## Modules (`src/aura_engine/`)

| module | role |
|---|---|
| `security.py` | HMAC-SHA256 tokens, constant-time verify, single-use nonces, TTLs |
| `sessions.py` | session registry, role slots, idle expiry, revoke, tombstones |
| `server.py` | FastAPI app, WS handshake/relay, QR, static files, RTC ingest |
| `netutil.py` | LAN IP detection, self-signed certificate |
| `pipeline.py` | capture -> drop-oldest queue (2) -> inference thread, latency stats |
| `vision.py` | MediaPipe Tasks face/hand landmarkers -> PROTOCOL landmark shape |
| `gestures.py` | pure gesture engine: One Euro, hysteresis, dwell, push, grab, tracking state |
| `runtime.py` | glue: pipeline + vision + gestures -> messages |
| `rtc.py` | aiortc receiver for the WebRTC fallback path |
| `bench.py` | benchmarks |

Privacy: frames never leave the process; no blendshapes, face mesh or identity
features are exposed, only head pose, nose point and coarse hand features.

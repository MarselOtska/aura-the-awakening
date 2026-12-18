# AURA wire protocol (v1)

Single source of truth shared by the Python engine (`engine/`), the game (`web/src/game`) and the phone companion (`web/src/phone`). Every message is a JSON object with a `type` and `v: 1`. Unknown types are ignored, never fatal.

## Origins and transport

- One HTTPS origin serves everything in production: `https://<lan-ip>:8443` (Python, self-signed cert generated on first run into `engine/.certs/`). The phone needs a secure context for camera and motion sensors.
- In development Vite serves the web app on `https://localhost:5173` (basic-ssl) and proxies `/api` and `/ws` to the engine on `https://127.0.0.1:8443`.

## Pairing (REST)

`POST /api/sessions` -> 201
```json
{ "sessionId": "s_9f2c...", "desktopToken": "<signed>", "pairUrl": "https://192.168.1.20:8443/phone.html#s=s_9f2c...&t=<signed>", "qrSvg": "<svg ...>", "expiresAt": 1766070000, "sessionExpiresAt": 1766071800 }
```
- `expiresAt` is the pair-token (QR) expiry in epoch seconds; `sessionExpiresAt` is the current idle expiry of the session.
- Tokens are `base64url(payload).base64url(HMAC-SHA256(secret, payload))`; payload `{sid, role, exp, nonce}`. Secret is random per server process (or `AURA_SECRET`).
- Pair token TTL: 120 s, single use (nonce burned on first successful phone `hello`). Session TTL: 30 min idle, refreshed by traffic.
- The token lives in the URL fragment (`#`) so it never reaches server logs or Referer headers; the phone page reads it and sends it inside the WS `hello`.

`DELETE /api/sessions/{sid}` (desktop token in `Authorization: Bearer`) -> 204, closes both sockets immediately.
`GET /api/health` -> `{ ok, version, engine: { camera: bool, mediapipe: bool } }`
`GET /api/cert` -> the server's self-signed certificate (`application/x-x509-ca-cert`) so a phone can install and trust it; 404 when the server runs without TLS.

## Session socket

`WSS /ws/{sid}`. First frame from the client must be `hello` within 5 s, otherwise close 4401.

```json
{ "v":1, "type":"hello", "role":"desktop"|"phone"|"engine", "token":"<signed>", "client": { "ua": "...", "caps": ["camera","motion","touch"] } }
```
Server replies `{type:"welcome", sid, role, peers:["desktop","phone"], expiresAt, resumeToken?}` and broadcasts `{type:"peer", role, state:"joined"|"left"}` to the others.

Token roles accepted per `hello.role`: `desktop` and `engine` need the desktop token; `phone` needs the pair token or the resume token. A token for another role or another session closes with 4401.

**Phone reconnection.** On every successful phone `hello`, `welcome` carries `resumeToken` (signed, token role `phone-resume`, bound to `sid`). The phone keeps it in memory or `sessionStorage` and, after a drop, reconnects with `hello { role: "phone", token: <resumeToken> }`. It is reusable for the life of the session, but only while the phone slot is empty: if another phone socket is live, the attempt closes with 4403. Revoke (`DELETE`, `bye`) or idle expiry ends the session and with it the resume token (4410 / 4408). The pair token stays single use. Recommended client backoff: 0.5 s, 1 s, 2 s, 4 s, capped at 5 s; stop on 4401, 4408 and 4410.

Close codes: 4401 bad/expired/wrong-role token, 4403 role taken or pair token reused, 4408 session expired, 4410 session revoked (immediate disconnect).

### Phone -> desktop (relayed verbatim by server, with server stamp `srvT` and sender role `from`)

Every relayed message is delivered to all other peers of the session with two fields added: `srvT` (server epoch ms) and `from` (`"desktop"|"phone"|"engine"`), so the desktop can tell phone landmarks from engine landmarks. `ping` is answered by the server with `pong {t, srvT}` and not relayed; `hello`, `welcome`, `peer` and `pong` from clients are dropped.

| type | fields | rate |
|---|---|---|
| `landmarks` | `seq, t, face?: {yaw,pitch,roll (radians), nose:[x,y], conf}`, `hands?: [{side:"L"\|"R", pinch (0..1), openness (0..1), tip:[x,y], palm:[x,y], conf, scale?}]` | <= 30 Hz |
| `motion` | `seq, t, orient: {alpha,beta,gamma} (deg), accel?: {x,y,z} (m/s2)` | <= 60 Hz |
| `touch` | `seq, t, action: "tap"\|"hold-start"\|"hold-end"\|"swipe", dir?: "up"\|"down"\|"left"\|"right"`, `pad?: [x,y]` | event |
| `rtc` | `kind: "offer"\|"answer"\|"ice", data` | event |
| `ping` / `pong` | `t` echo; RTT and jitter drive the connection quality meter | 1 Hz |
| `bye` | user tapped Disconnect; server revokes the session | event |

Coordinates are normalized: `x,y` in `[0,1]`, origin top-left of the camera frame, already mirrored for selfie view.

Head pose convention (verified on real images in `engine/tests/test_vision.py`): `yaw > 0` = face turned towards screen right of the mirrored frame (nose right of face centre); `pitch > 0` = looking up; `roll > 0` = head tilted counter-clockwise on screen.

`scale` (optional) is the apparent palm size: wrist to middle-finger knuckle distance divided by frame height. It is a depth proxy (it grows as the hand approaches the camera). The engine's `push` requires both a fast opening of the hand and `scale` growing by at least 15% within 250 ms; hands without `scale` never produce `push`.

### Engine -> desktop

The Python engine joins as role `engine` (desktop token) and publishes `landmarks` in the same shape, plus `stats {fps, inferMs: {p50, p95}, latencyMs: {p50, p95}, dropped, queue, processed, errors, camera: "ok"|"lost"|"n/a"}` at 1 Hz. If the webcam stalls for more than 1 s (for example, unplugged), the engine publishes `tracking: lost` actions for `head` and `hand`, retries opening the camera with backoff (0.5 to 5 s), and resumes without a restart.

It may also publish already-interpreted input as `actions`:

```json
{ "v":1, "type":"actions", "t": 1766070000123, "actions": [ { "kind":"select", "phase":"start", "source":"hand" } ] }
```
`actions` holds `GameAction` objects (see below) with sources `head` or `hand`. Clients that run their own interpretation may ignore it.

## Raw video (optional path)

Default is landmarks-only: the phone runs MediaPipe locally and sends ~300 bytes per frame. If the phone cannot run inference (old GPU), it falls back to WebRTC: `rtc` offer/answer is relayed to the desktop browser, which runs inference on the remote track in the same pipeline as the local webcam. `POST /api/rtc/offer` (desktop token) lets the Python engine (aiortc) be the receiver instead.

## Game actions (after the input abstraction layer)

All sources (camera, phone, keyboard, mouse, touch, gamepad) are normalized to:

```ts
type Source = 'head' | 'hand' | 'phone-motion' | 'phone-touch' | 'keyboard' | 'mouse' | 'touch';
type GameAction =
  | { kind: 'aim';     x: number; y: number; source: Source; conf: number }   // -1..1, y up
  | { kind: 'select';  phase: 'start' | 'end'; source: Source }               // pinch, click, Space, tap
  | { kind: 'grab';    phase: 'start' | 'move' | 'end'; x: number; y: number; z: number; source: Source }
  | { kind: 'push';    strength: number; source: Source }                     // open palm thrust
  | { kind: 'steer';   x: number; y: number; source: Source }                 // -1..1 bank / pitch
  | { kind: 'boost';   phase: 'start' | 'end'; source: Source }
  | { kind: 'confirm'; source: Source }
  | { kind: 'back';    source: Source }
  | { kind: 'pause';   source: Source }
  | { kind: 'tracking'; state: 'ok' | 'degraded' | 'lost'; source: Source };
```

# Architecture

```
 phone (phone.html)                     desktop browser (index.html)
 ┌──────────────────────┐               ┌─────────────────────────────────────────────┐
 │ camera -> MediaPipe  │  landmarks    │ net/  session client (WS, RTT, reconnect)   │
 │ (local, on device)   │──────────┐    │   │                                         │
 │ DeviceOrientation    │  motion  │    │ vision/ webcam -> MediaPipe (off render loop)│
 │ touch pad            │  touch   │    │   │                                         │
 │ WebRTC fallback      │  rtc     │    │ input/  adapters -> smoothing -> gestures   │
 └──────────────────────┘          │    │         -> typed GameAction bus             │
                                   ▼    │   │                                         │
                    ┌──────────────────┐│ game/  XState machine (chapters, checkpoints│
                    │ engine/ (Python) ││        pause, assist)                       │
                    │ FastAPI signaling││   │                                         │
                    │ HMAC pairing, QR ││ chapters/ 1..5  ── render/ R3F + Rapier +   │
                    │ WS relay, expiry ││                   GLSL + postprocessing     │
                    │ aiortc receiver  ││ cinematic/ Theatre.js sheets + GSAP         │
                    │ CV pipeline      ││ audio/ Howler (spatial)  a11y/  ui/ HUD     │
                    └──────────────────┘└─────────────────────────────────────────────┘
```

## Layers and the rule each one keeps

| Layer | Location | Rule |
|---|---|---|
| Python CV engine | `engine/aura_engine/vision.py`, `pipeline.py` | Inference runs in its own thread; capture feeds a bounded queue (size 2, drop-oldest). The renderer never waits on it. |
| Gesture interpretation | `engine/aura_engine/gestures.py`, `web/src/input/` | Pure functions over timestamped samples: confidence gate, One Euro filter, hysteresis, debounce, dwell, tracking-loss state machine. Deterministic, so it is unit-tested with scripted sequences. |
| Input abstraction | `web/src/input/` | Every source becomes the same `GameAction` union (see `shared/PROTOCOL.md`). Chapters never know whether the player used a head, a phone or a keyboard. |
| Smartphone companion | `web/src/phone/` | Runs inference on the phone and sends landmarks, not video. WebRTC video only as a fallback. |
| Session signaling | `engine/aura_engine/server.py`, `sessions.py`, `security.py` | Signed, expiring, single-use pairing tokens in the URL fragment; role slots; immediate revoke. |
| Game state machine | `web/src/game/` | XState v5. Chapters, checkpoints, pause and assist are explicit states, so progression is testable without a GPU. |
| Rendering | `web/src/render/` | React Three Fiber, custom GLSL (hologram, energy orb, portal, light shafts, particles), postprocessing. |
| Physics | Ch3-5 | Rapier via `@react-three/rapier`. |
| Audio | `web/src/audio/` | Howler; sounds synthesized procedurally (original, no licensing). |
| Cinematics | `web/src/cinematic/` | Theatre.js core sheets drive the camera; GSAP drives UI and chapter transitions. `@theatre/r3f` is not used because it peers on R3F 8. |
| Accessibility | `web/src/a11y/` | Reduced motion, captions, assist mode, full keyboard path. |

## Why inference is decoupled from rendering

The render loop targets 16.6 ms. Face plus hand inference costs several milliseconds and varies. Coupling them makes every slow inference a dropped frame. Instead the vision loop runs at its own cadence (driven by `requestVideoFrameCallback` in the browser, a worker thread in Python), drops frames when busy, and publishes the newest result. The renderer reads the latest smoothed value each frame and interpolates. Measured numbers are in `docs/benchmarks/`.

## Tracking loss

`ok -> degraded` after 150 ms below the confidence threshold: aim freezes at its last value and the HUD meter drops a segment. `degraded -> lost` after 600 ms: the game softly pauses timers and AURA says where to look. Recovery needs 200 ms of good frames, so one lucky frame does not snap the cursor.

## Privacy and security

- Camera starts only after an explicit button press, with a visible indicator while active. No covert processing.
- Landmarks are computed on the device that owns the camera. Video leaves the phone only in the WebRTC fallback, peer-to-peer on the LAN.
- No identity matching, no emotion inference; blendshapes are not exposed.
- Pairing token: HMAC-SHA256, 120 s TTL, single use, carried in the URL fragment (never logged). Session expires after 30 min idle. Disconnect revokes immediately for both sides.
- HTTPS everywhere (self-signed LAN cert generated on first run), because camera and motion APIs require a secure context.

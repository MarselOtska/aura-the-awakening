# AURA: The Awakening

A cinematic science fiction browser game you play with your body. It is 2086, an AI research facility is dark, and an AI called AURA needs your face, your hands and your phone to come back online.

- **Play:** https://marselotska.github.io/aura-the-awakening/ (webcam or keyboard; phone pairing needs the local engine)
- **Tech stack:** https://marselotska.github.io/aura-the-awakening/stack/
- **Architecture:** [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **Wire protocol:** [shared/PROTOCOL.md](shared/PROTOCOL.md)
- **Design system:** [DESIGN.md](DESIGN.md)
- **Benchmarks:** [docs/benchmarks/](docs/benchmarks/)

## Run locally

```bash
# engine (Python 3.12 via uv): pairing server, CV pipeline, HTTPS on :8443
cd engine && uv sync && uv run aura-engine fetch-models && uv run aura-engine serve

# web (game, phone companion, site)
cd web && npm ci && npm run dev     # https://localhost:5173
```

Open the game, choose **Pair phone**, scan the QR code with your phone on the same Wi-Fi. Or choose **Webcam only**, or play with keyboard and mouse.

## Stack

Python 3.12, MediaPipe, OpenCV, FastAPI, aiortc, WebSockets on the engine side. React 19, React Three Fiber, Drei, Rapier, Theatre.js, GSAP, Zustand, XState and Howler on the web side. Full list with versions and reasons on the [tech stack page](https://marselotska.github.io/aura-the-awakening/stack/).

## Privacy

The camera starts only when you press a button. Landmarks are computed on the device that owns the camera; video is not uploaded. No identity matching, no emotion inference.

## Tests

```bash
cd engine && uv run pytest     # 74 tests
cd web && npm test
```

MIT licensed.

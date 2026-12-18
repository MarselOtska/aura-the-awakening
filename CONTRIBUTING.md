# Contributing

- Engine: `cd engine && uv sync && uv run pytest`
- Web: `cd web && npm ci && npm test && npm run build`
- Wire format changes start in `shared/PROTOCOL.md`, then both sides.
- Visual changes follow `DESIGN.md`.
- Every essential action needs a keyboard, mouse and touch path. Never add input that requires rapid blinking or repeated strain.

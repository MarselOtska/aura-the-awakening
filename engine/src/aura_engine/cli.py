"""Command line entry point: `aura-engine serve|camera|bench|fetch-models`."""

from __future__ import annotations

import argparse
import asyncio
import sys


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .netutil import ensure_cert, lan_ip
    from .server import Settings, create_app, default_web_dist

    scheme = "http" if args.http else "https"
    settings = Settings(port=args.port, scheme=scheme, public_origin=args.public_origin,
                        web_dist=default_web_dist(), camera_index=args.camera)
    app = create_app(settings)
    ssl_kwargs: dict[str, str] = {}
    if not args.http:
        cert, key = ensure_cert()
        ssl_kwargs = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
    print(f"AURA engine on {scheme}://{lan_ip()}:{args.port}  (web: {settings.web_dist or 'not built'})")
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level, **ssl_kwargs)
    return 0


def _camera(args: argparse.Namespace) -> int:
    from .camera_client import run_camera

    try:
        return asyncio.run(run_camera(args.server, args.index, args.sid, args.token, args.insecure,
                                      args.width, args.height)) or 0
    except KeyboardInterrupt:
        return 0


def _bench(args: argparse.Namespace) -> int:
    from .bench import run_bench
    from .pipeline import CameraUnavailable, camera_help, probe_cameras

    try:
        run_bench(frames=args.frames, webcam=args.webcam, out_dir=args.out,
                  index=args.index, width=args.width, height=args.height)
    except CameraUnavailable as exc:
        print(camera_help(exc.index, probe_cameras()))
        return 2
    return 0


def _fetch(args: argparse.Namespace) -> int:
    from .models import fetch_models

    for path in fetch_models(force=args.force):
        print("downloaded", path)
    print("models ready")
    return 0


def _camera_args(p: argparse.ArgumentParser, with_index: bool) -> None:
    if with_index:
        p.add_argument("--index", type=int, default=0, help="webcam index")
    p.add_argument("--width", type=int, default=640)
    p.add_argument("--height", type=int, default=480)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="aura-engine", description="AURA engine")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="run the pairing/relay server")
    s.add_argument("--port", type=int, default=8443)
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--http", action="store_true", help="plain HTTP (no cert); phones will refuse sensors")
    s.add_argument("--public-origin", default=None, help="origin used in pairUrl, e.g. https://192.168.1.20:8443")
    s.add_argument("--camera", type=int, default=None, help="also run the local webcam pipeline in-process")
    s.add_argument("--log-level", default="info")
    s.set_defaults(func=_serve)

    c = sub.add_parser("camera", help="publish local webcam landmarks into a session as role engine")
    c.add_argument("--index", type=int, default=0)
    c.add_argument("--server", default="https://127.0.0.1:8443")
    c.add_argument("--sid", default=None, help="session id (omit to create a new session)")
    c.add_argument("--token", default=None, help="desktop token for --sid")
    c.add_argument("--insecure", action="store_true", help="skip TLS verification")
    _camera_args(c, with_index=False)
    c.set_defaults(func=_camera)

    b = sub.add_parser("bench", help="measure inference and gesture latency")
    b.add_argument("--frames", type=int, default=300)
    b.add_argument("--webcam", action="store_true", help="also benchmark a live webcam")
    b.add_argument("--out", default=None, help="output dir (default: aura/docs/benchmarks)")
    _camera_args(b, with_index=True)
    b.set_defaults(func=_bench)

    f = sub.add_parser("fetch-models", help="download MediaPipe .task models into engine/models")
    f.add_argument("--force", action="store_true")
    f.set_defaults(func=_fetch)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())

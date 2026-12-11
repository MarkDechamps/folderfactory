"""The ``factory`` command."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _validate(path: Path) -> int:
    from .bundle import check_bundle
    from .flow import validate_flow

    if not path.exists():
        print(f"{path}: not found")
        return 2
    if path.is_dir():
        result = check_bundle(path)
    else:
        result = validate_flow(json.loads(path.read_text("utf-8")))
    print(result.format())
    return 0 if result.ok else 1


def _start(args: argparse.Namespace) -> int:
    if args.check:
        return 0
    import uvicorn

    from .container_agent import ContainerAgent, remove_leftovers
    from .fakes import FakeAgent
    from .server import Worker, create_app

    root = Path(args.root)
    root.mkdir(parents=True, exist_ok=True)
    if args.agent == "container":
        remove_leftovers()  # janitor: containers a dead engine left behind
        make_agent = lambda: ContainerAgent(image=args.image)  # noqa: E731
    else:
        make_agent = lambda: FakeAgent()  # noqa: E731
    worker = Worker(root, make_agent)
    worker.start()
    ui = Path(__file__).resolve().parents[2] / "ui" / "dist"
    print(f"factory: runs in {root}, http://{args.host}:{args.port}", flush=True)
    uvicorn.run(create_app(root, worker, ui_dir=ui), host=args.host, port=args.port, log_level="warning")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="factory")
    sub = p.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="validate a flow.json or a bundle directory")
    v.add_argument("path", type=Path)
    s = sub.add_parser("start", help="run the web server and the worker")
    s.add_argument("--root", default="runs", help="directory holding Run records")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--agent", choices=["fake", "container"], default="fake")
    s.add_argument("--image", default="fx-agent:spike")
    s.add_argument("--check", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    if args.cmd == "validate":
        return _validate(args.path)
    return _start(args)


if __name__ == "__main__":
    sys.exit(main())

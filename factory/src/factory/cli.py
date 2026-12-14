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


def _doctor(args: argparse.Namespace) -> int:
    from .runtime import doctor, load_project

    checks = doctor(load_project(args.project), args.issue)
    for c in checks:
        print(f"{'ok  ' if c.ok else 'FAIL'} {c.name}" + (f": {c.detail}" if c.detail else ""))
    return 0 if all(c.ok for c in checks) else 1


def _enqueue(args: argparse.Namespace) -> int:
    from .runtime import enqueue, load_project

    try:
        d = enqueue(load_project(args.project), args.issue)
    except (RuntimeError, ValueError) as e:
        print(f"error: {e}")
        return 1
    print(f"queued {d}")
    return 0


def _start_project(args: argparse.Namespace) -> int:
    import uvicorn

    from .runtime import TrackerIntake, build_worker, load_project
    from .server import create_app

    project = load_project(args.project)
    worker, teardown = build_worker(project)
    worker.start()
    ui = Path(__file__).resolve().parents[2] / "ui" / "dist"
    print(f"factory: project {project.name}, runs in {project.runs_dir}, http://{args.host}:{args.port}", flush=True)
    try:
        uvicorn.run(create_app(project.runs_dir, worker, ui_dir=ui, intake=TrackerIntake(project), glossary=project.glossary_entries), host=args.host, port=args.port, log_level="warning")
    finally:
        worker.stop()  # from here on, an agent that dies is "interrupted by shutdown", not "failed"
        teardown()  # removes the agent containers
        worker.join()  # let the Runs record that, so the next start continues them
    return 0


def _start(args: argparse.Namespace) -> int:
    if args.project:
        return _start_project(args)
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
    uvicorn.run(create_app(root, worker, ui_dir=ui, glossary=Path(__file__).resolve().parents[3] / "GLOSSARY.md"), host=args.host, port=args.port, log_level="warning")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="factory")
    sub = p.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="validate a flow.json or a bundle directory")
    v.add_argument("path", type=Path)
    s = sub.add_parser("start", help="run the web server and the worker")
    s.add_argument("--project", type=Path, help="project.json: run the real components for this project")
    s.add_argument("--root", default="runs", help="directory holding Run records (without --project)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--agent", choices=["fake", "container"], default="fake")
    s.add_argument("--image", default="fx-agent:spike")
    s.add_argument("--check", action="store_true", help=argparse.SUPPRESS)
    d = sub.add_parser("doctor", help="check that everything a project needs is in place")
    d.add_argument("--project", type=Path, required=True)
    d.add_argument("--issue", help="a GitHub issue number or a Jira key to check")
    q = sub.add_parser("enqueue", help="create a queued Run from a ticket (GitHub issue number or Jira key)")
    q.add_argument("--project", type=Path, required=True)
    q.add_argument("--issue", required=True)
    args = p.parse_args(argv)
    if args.cmd == "validate":
        return _validate(args.path)
    if args.cmd == "doctor":
        return _doctor(args)
    if args.cmd == "enqueue":
        return _enqueue(args)
    return _start(args)


if __name__ == "__main__":
    sys.exit(main())

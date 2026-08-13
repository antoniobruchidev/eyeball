from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import config, digest as digest_mod, store


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="eyeball")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the dashboard web server")
    serve.add_argument("--port", type=int, default=None)
    serve.add_argument("--host", default="127.0.0.1")

    sub.add_parser("mcp", help="run the MCP stdio server")
    sub.add_parser("digest", help="print outstanding eyeballs (always exits 0)")
    sub.add_parser("init", help="set up eyeball in this repository")
    return parser


def cmd_digest(_: argparse.Namespace) -> int:
    """Never fails. A broken tracker must not break session startup."""
    try:
        eyeball_dir = config.find_dir(Path.cwd())
        if eyeball_dir is None:
            return 0
        db = config.db_path(eyeball_dir)
        if not db.exists():
            return 0
        conn = store.connect(db)
        try:
            text = digest_mod.render(conn)
        finally:
            conn.close()
        if text:
            print(text)
    except Exception:
        return 0
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from . import api

    eyeball_dir = config.require_dir(Path.cwd())
    store.init_db(config.db_path(eyeball_dir))
    settings = config.load(eyeball_dir)
    port = args.port if args.port is not None else settings["port"]
    app = api.create_app(eyeball_dir)
    print(f"Eyeball dashboard on http://{args.host}:{port}")
    try:
        uvicorn.run(app, host=args.host, port=port, log_level="warning")
    except SystemExit as exc:
        # uvicorn.run() does not raise OSError on a bind failure: Server's
        # startup catches it internally, logs it, and calls
        # sys.exit(STARTUP_FAILURE) (3) itself. A clean shutdown (Ctrl+C)
        # returns normally with no SystemExit, so any SystemExit reaching
        # here means startup failed — uvicorn uses the same exit code for
        # every startup failure, so we can name the likely cause (the port)
        # without asserting it's the only possible one.
        code = exc.code
        if code in (0, None):
            return 0
        print(
            f"eyeball dashboard could not start on port {port} "
            f"(it may already be in use). "
            f"Change \"port\" in {eyeball_dir}/config.json or pass --port.",
            file=sys.stderr,
        )
        return 1
    return 0


def cmd_mcp(_: argparse.Namespace) -> int:
    from . import mcp_server

    eyeball_dir = config.require_dir(Path.cwd())
    store.init_db(config.db_path(eyeball_dir))
    mcp_server.build_server(eyeball_dir.parent).run()
    return 0


def cmd_init(_: argparse.Namespace) -> int:
    from .install import setup

    for action in setup.run_init(Path.cwd()):
        print(f"  {action}")
    print("\nNext: run `eyeball serve` and open http://localhost:7317")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)

    handlers = {
        "serve": cmd_serve,
        "mcp": cmd_mcp,
        "digest": cmd_digest,
        "init": cmd_init,
    }
    handler = handlers.get(args.command)
    if handler is None:
        print(f"command not implemented: {args.command}", file=sys.stderr)
        return 1
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(main())

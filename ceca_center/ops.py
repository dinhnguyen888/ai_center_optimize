"""Local, trusted operator CLI. Read credentials from a file, JSON from stdin."""
import argparse
import asyncio
import json
import signal
import sys
from pathlib import Path

from ceca_center.main import create_app
from ceca_center.models.schemas import ServiceError


async def serve(app):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        async with app.router.lifespan_context(app):
            await stop.wait()
    finally:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(sig)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--workspace", default="default")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("worker")
    commands.add_parser("vectors").add_argument("operation", choices=["status", "reindex"])
    evaluation = commands.add_parser("eval")
    evaluation.add_argument("mode", choices=["run", "history", "compare"])
    evaluation.add_argument("suite")
    commands.add_parser("metrics").add_argument("--hours", type=int, default=24)
    commands.add_parser("list")
    start = commands.add_parser("start")
    start.add_argument("flow")
    start.add_argument("--request-id")
    for kind, choices in (("secret", ("set", "status", "delete")), ("config", ("get", "set", "reset"))):
        command = commands.add_parser(kind)
        command.add_argument("operation", choices=choices)
        command.add_argument("name")
    for name in ("show", "approve", "reject", "retry", "reconcile"):
        command = commands.add_parser(name)
        command.add_argument("id")
        if name in ("approve", "reject", "reconcile"):
            command.add_argument("--revision", required=True, type=int)
    args = parser.parse_args(argv)
    if args.action != "worker" and not args.key_file:
        parser.error("--key-file is required")
    app = create_app()
    if not hasattr(app.state, "addons"):
        parser.error("requires generic profile")
    if args.action == "worker":
        return asyncio.run(serve(app))
    registry = app.state.addons
    try:
        ctx = registry.identity.authenticate("Bearer " + args.key_file.read_text(encoding="utf8").strip())
        env = registry.env(ctx, args.workspace)
        catalog = getattr(registry, "ai", None)
        if args.action == "vectors":
            if "knowledge.vectors" not in registry.services:
                parser.error("enable knowledge")
            result = registry.services["knowledge.vectors"](env, args.operation)
        elif args.action == "eval":
            if not catalog:
                parser.error("enable ai_base")
            if args.mode == "history":
                result = catalog.evaluations.history(env, args.suite)
            elif args.mode == "compare":
                result = catalog.evaluations.compare(env, args.suite)
            else:
                result = asyncio.run(catalog.evaluations.run(env, args.suite))
        elif args.action == "secret":
            value = None
            if args.operation == "set":
                from getpass import getpass
                value = getpass() if sys.stdin.isatty() else sys.stdin.read(8194).rstrip("\r\n")
            result = registry.secrets.manage(env, args.name, args.operation, value)
        elif args.action == "config":
            if args.name not in registry.config.spec:
                parser.error("unknown parameter")
            if args.operation != "get":
                registry.config.set_param(env, args.name, json.load(sys.stdin) if args.operation == "set" else None)
            result = {args.name: registry.config.get_param(env, args.name)}
        elif args.action == "metrics":
            if not catalog or not 1 <= args.hours <= 8760:
                parser.error("enable ai_base and specify 1..8760 hours")
            result = catalog.metrics.report(env, args.hours)
        else:
            engine = getattr(catalog, "workflows", None)
            if not engine:
                parser.error("enable workflow")
            if args.action == "start":
                result = {"id": engine.start(env, args.flow, json.load(sys.stdin), args.request_id)}
            elif args.action == "list":
                result = engine.manage(env)
            else:
                result = engine.manage(env, args.id, args.action, getattr(args, "revision", None),
                                       json.load(sys.stdin) if args.action == "reconcile" else None)
        print(json.dumps(result, ensure_ascii=False, default=str))
        if args.action == "eval" and args.mode == "run" and result["passed"] != result["total"]:
            raise SystemExit(1)
    except ServiceError as exc:
        parser.error(exc.code)
    except json.JSONDecodeError:
        parser.error("expected JSON on stdin")


if __name__ == "__main__":
    main()


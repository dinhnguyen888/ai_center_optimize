"""Unified console. Import Textual only when opening a terminal session."""
import argparse
from ceca_center import __version__
from ceca_center.config import option
import sys
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ceca", description="CECA Center · local operator console")
    parser.add_argument("--version", action="version", version="CECA " + __version__)
    parser.add_argument("--key-file")
    parser.add_argument("--workspace")
    parser.add_argument("--json", action="store_true", help="structured output (default for ops)")
    parser.add_argument("command", nargs="?", default="tui",
                        choices=["tui", "addons", "scaffold", "workflow", "jobs", "metrics",
                                 "worker", "vectors", "config", "secret", "clients", "chat", "eval", "project",
                                 "doctor", "backup", "restore", "deploy", "instance"])
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "clients":
        from . import clients
        return clients.main(raw[1:])
    machine = "--json" in raw
    args, rest = parser.parse_known_args([x for x in raw if x != "--json"])
    cmd = args.command
    if cmd == "instance":
        from .instances import main as instance
        return instance(rest, machine)
    if cmd == "project":
        from .project import main as project
        return project(rest, machine)
    if cmd == "config" and rest[:1] == ["check"]:
        if len(rest) != 1:
            parser.error("expected config check [--json]")
        from .preflight import report
        return report(machine)
    if args.key_file is None:
        args.key_file = option("CECA_KEY_FILE")
    if args.workspace is None:
        args.workspace = option("CECA_WORKSPACE", "default")
    if cmd in ("doctor", "backup", "restore", "deploy"):
        from . import deployment
        return deployment.main(cmd, rest)
    if cmd in ("addons", "scaffold"):
        from . import modules
        return modules.main((["--json"] if machine else []) + (["scaffold"] if cmd == "scaffold" else []) + rest)
    if cmd == "clients":
        from . import clients
        return clients.main(raw[raw.index("clients")+1:])
    if cmd == "worker":
        from . import ops
        return ops.main(["worker", *rest])
    if not args.key_file:
        parser.error("set CECA_KEY_FILE or --key-file")
    if cmd in ("workflow", "jobs", "vectors", "metrics", "config", "secret", "eval"):
        from . import ops
        prefix = [] if cmd in ("workflow", "jobs") else [cmd]
        if not prefix and not rest:
            rest = ["list"]
        if not prefix and rest[0] not in {"list","show","start","retry","approve","reject","reconcile"}:
            parser.error("expected list, show, start, retry, approve, reject or reconcile")
        return ops.main(["--key-file", args.key_file, "--workspace", args.workspace, *prefix, *rest])
    if rest or machine:
        parser.error("interactive mode takes no extra arguments")
    try:
        import textual
    except ImportError:
        parser.error("install the tui extra with pip install '.[tui]'")
    from .main import create_app
    from .models.schemas import ServiceError
    from .tui import Console
    app = create_app()
    if not hasattr(app.state, "addons"):
        parser.error("requires generic profile")
    registry = app.state.addons
    try:
        ctx = registry.identity.authenticate("Bearer " + Path(args.key_file).read_text(encoding="utf8").strip())
        env = registry.env(ctx, args.workspace)
        console = Console(env, "chat.ask" if cmd == "chat" else "core.home")
        console.run()
    except ServiceError as exc:
        parser.error(exc.code)


if __name__ == "__main__":
    main()


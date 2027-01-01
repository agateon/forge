"""Centralized thin CLI assembly: explicit command registry and dispatch."""

from __future__ import annotations

import io
import sys
from contextlib import redirect_stdout
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Callable

from agateon_forge.cli.commands import (
    control,
    knowledge,
    lifecycle,
    runtime,
    settlement,
)
from agateon_forge.cli.contracts import (
    error_envelope,
    normalize_json_output,
    print_json,
)
from agateon_forge.cli.schemas import get_command_schema
from agateon_forge.domain.paths import extract_leading_repo_root
from agateon_forge.domain.version import __version__

CommandHandler = Callable[[list[str], str | None], int]


@dataclass(frozen=True)
class CommandSpec:
    name: str
    handler: CommandHandler
    description: str = ""
    group: str = "core"
    metadata: dict[str, Any] = field(default_factory=dict)


_COMMANDS: dict[str, CommandSpec] = {}
_BUILTINS_REGISTERED = False


def register_command(
    name: str,
    handler: CommandHandler,
    *,
    description: str = "",
    group: str = "core",
    metadata: dict[str, Any] | None = None,
    replace: bool = False,
) -> CommandSpec:
    """Explicitly register a top-level CLI command handler."""
    if not name:
        raise ValueError("Command name must be non-empty")
    if name in _COMMANDS and not replace:
        return _COMMANDS[name]
    spec = CommandSpec(
        name=name,
        handler=handler,
        description=description,
        group=group,
        metadata=dict(metadata or {}),
    )
    _COMMANDS[name] = spec
    return spec


def resolve_command(name: str) -> CommandSpec | None:
    return _COMMANDS.get(name)


def list_commands() -> tuple[CommandSpec, ...]:
    return tuple(_COMMANDS[key] for key in sorted(_COMMANDS))


def register_default_commands() -> None:
    global _BUILTINS_REGISTERED
    if _BUILTINS_REGISTERED:
        return
    _BUILTINS_REGISTERED = True
    register_command(
        "install",
        partial(lifecycle.handle_install, runtime_only=False),
        description="Initialize Forge project files (Thin-Repo default or Vendored).",
        group="lifecycle",
    )
    register_command(
        "init-runtime",
        partial(lifecycle.handle_install, runtime_only=True),
        description="Install bundled Forge runtime assets only (vendored, cross-platform, no Bash/WSL required).",
        group="lifecycle",
    )
    register_command(
        "vendor",
        lifecycle.handle_vendor,
        description="Vendor bundled runtime scripts into .agents/.",
        group="lifecycle",
    )
    register_command(
        "upgrade",
        lifecycle.handle_upgrade,
        description="Upgrade project metadata/CI refs or migrate to Thin-Repo.",
        group="lifecycle",
    )
    register_command(
        "doctor",
        lifecycle.handle_doctor,
        description="Inspect Forge installation health and compatibility.",
        group="lifecycle",
    )
    register_command(
        "bootstrap",
        settlement.handle_bootstrap,
        description="Idempotently initialize .agents/coordination.json and Goal state scaffolding.",
        group="lifecycle",
    )
    register_command(
        "skill",
        knowledge.handle_skill,
        description="Print bundled autodev-protocol SKILL.md.",
        group="knowledge",
    )
    register_command(
        "protocol",
        knowledge.handle_protocol,
        description="Print bundled protocol documentation topics.",
        group="knowledge",
    )
    register_command(
        "setup-host",
        knowledge.handle_setup_host,
        description="Install global user-level Forge skill files.",
        group="knowledge",
    )
    register_command(
        "run",
        control.handle_run,
        description="Run or initialize an active Goal.",
        group="control",
    )
    register_command(
        "status",
        control.handle_user_status,
        description="Inspect active Goal status and control state.",
        group="control",
    )
    register_command(
        "pause",
        partial(control.handle_pause_stop, mode="pause"),
        description="Pause the active Goal and fence leases.",
        group="control",
    )
    register_command(
        "stop",
        partial(control.handle_pause_stop, mode="stop"),
        description="Stop the active Goal and fence leases.",
        group="control",
    )
    register_command(
        "resume",
        control.handle_resume,
        description="Resume a paused or stopped Goal.",
        group="control",
    )
    register_command(
        "revise",
        control.handle_revise,
        description="Inject a user correction into the active Goal.",
        group="control",
    )
    register_command(
        "hygiene",
        runtime.run_hygiene,
        description="Run bundled hygiene checks.",
        group="runtime",
    )
    register_command(
        "loop",
        runtime.run_loop,
        description="Run the bundled autonomous loop.",
        group="runtime",
    )
    register_command(
        "connector",
        runtime.run_connector,
        description="Run a connector turn.",
        group="runtime",
    )
    register_command(
        "proto",
        runtime.run_proto,
        description="Delegate to the bundled protocol CLI.",
        group="runtime",
    )
    register_command(
        "settle",
        settlement.handle_settle,
        description="Explicit settlement command routing strictly through existing driver-settle.",
        group="runtime",
    )
    register_command(
        "review-packet",
        runtime.handle_review_packet,
        description="Build a targeted review package for one task (read-only).",
        group="runtime",
    )


def _invoke(command: str, spec: CommandSpec, args: list[str], leading_root: str | None) -> int:
    json_mode = "--json" in args
    if not json_mode:
        try:
            return int(spec.handler(args, leading_root))
        except SystemExit as exc:
            code = exc.code
            return int(code) if isinstance(code, int) else (0 if code is None else 1)
        except Exception as exc:  # pragma: no cover - defensive CLI boundary
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

    buf = io.StringIO()
    rc = 1
    try:
        with redirect_stdout(buf):
            rc = int(spec.handler(args, leading_root))
    except SystemExit as exc:
        code = exc.code
        rc = int(code) if isinstance(code, int) else (0 if code is None else 1)
    except Exception as exc:
        payload = error_envelope(command, str(exc), error_code="INTERNAL_ERROR")
        print_json(payload)
        return 1
    output = buf.getvalue()
    sys.stdout.write(normalize_json_output(command, output, rc))
    return rc


def main(argv: list[str] | None = None) -> int:
    """Invoke the unified Agateon Forge CLI."""
    register_default_commands()
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    if raw_argv and raw_argv[0] in ("--version", "-V"):
        print(f"agateon-forge {__version__}")
        return 0

    leading_root, rest = extract_leading_repo_root(raw_argv)

    if rest:
        cmd = rest[0]
        cmd_args = rest[1:]
        if cmd == "init" and cmd_args and cmd_args[0] == "runtime":
            cmd = "init-runtime"
            cmd_args = cmd_args[1:]
        spec = resolve_command(cmd)
        if spec is not None:
            if "--schema" in cmd_args and not (cmd == "proto" and len(cmd_args) > 1 and cmd_args[0] != "--schema"):
                print_json(
                    get_command_schema(
                        cmd,
                        description=spec.description,
                        group=spec.group,
                    )
                )
                return 0
            return _invoke(cmd, spec, cmd_args, leading_root)

    # Backward-compatible top-level passthrough to bundled proto.py
    return runtime.run_proto_passthrough(raw_argv, leading_root)

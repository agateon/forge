"""Runtime passthrough commands resolved through the runners executor registry."""

from __future__ import annotations

from agateon_forge.runners.registry import resolve_executor


def _run_registered(name: str, args: list[str], leading_root: str | None) -> int:
    spec = resolve_executor(name)
    if spec is None:
        raise RuntimeError(f"Executor not registered: {name}")
    return int(spec.handler(args, leading_root))


def run_hygiene(args: list[str], leading_root: str | None) -> int:
    return _run_registered("hygiene", args, leading_root)


def run_loop(args: list[str], leading_root: str | None) -> int:
    return _run_registered("loop", args, leading_root)


def run_connector(args: list[str], leading_root: str | None) -> int:
    return _run_registered("connector", args, leading_root)


def run_proto(args: list[str], leading_root: str | None) -> int:
    return _run_registered("proto", args, leading_root)


def run_proto_passthrough(argv: list[str], leading_root: str | None) -> int:
    return _run_registered("proto-passthrough", argv, leading_root)

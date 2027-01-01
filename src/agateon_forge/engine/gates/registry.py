"""Lightweight explicit governance gate registry (no discovery, no hidden globals)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .epoch import parse_progress_text, validate_progress_causality
from .migration import active_goals_migration_errors, gitattributes_lf_errors
from .verification import compute_verification_binding, validate_receipt_binding

GateHandler = Callable[["GateContext"], list[str]]


@dataclass(frozen=True)
class GateRule:
    name: str
    handler: GateHandler
    description: str = ""
    source: str = "builtin"


@dataclass
class GateContext:
    repo_root: Path
    goal_id: str = ""
    task_id: str = ""
    task_obj: dict[str, Any] | None = None
    verify_cmd: str = ""
    receipt: dict[str, Any] | None = None
    env_fingerprint: str = ""
    progress_entries: list[dict[str, Any]] | None = None
    report_from_index: int = 0
    ref: str = "HEAD"
    refs: dict[str, Any] = field(default_factory=dict)


_GATES: dict[str, GateRule] = {}
_BUILTINS_REGISTERED = False


def register_gate(
    name: str,
    handler: GateHandler,
    *,
    description: str = "",
    source: str = "builtin",
    replace: bool = False,
) -> GateRule:
    if not name:
        raise ValueError("Gate name must be non-empty")
    if name in _GATES and not replace:
        return _GATES[name]
    rule = GateRule(name=name, handler=handler, description=description, source=source)
    _GATES[name] = rule
    return rule


def resolve_gate(name: str) -> GateRule | None:
    return _GATES.get(name)


def list_gates() -> tuple[GateRule, ...]:
    return tuple(_GATES[key] for key in sorted(_GATES))


def _progress_entries_for_context(ctx: GateContext) -> list[dict[str, Any]]:
    if ctx.progress_entries is not None:
        return ctx.progress_entries
    candidates = []
    if ctx.goal_id:
        candidates.append(ctx.repo_root / ".agents" / "goals" / ctx.goal_id / "PROGRESS.jsonl")
    candidates.append(ctx.repo_root / ".agents" / "current" / "PROGRESS.jsonl")
    for path in candidates:
        if path.is_file():
            return parse_progress_text(path.read_text(encoding="utf-8"))
    return []


def _rule_causal_epoch(ctx: GateContext) -> list[str]:
    entries = _progress_entries_for_context(ctx)
    return validate_progress_causality(
        ctx.repo_root,
        entries,
        ref=ctx.ref,
        report_from_index=ctx.report_from_index,
        goal_id=ctx.goal_id,
    )


def _rule_verification_binding(ctx: GateContext) -> list[str]:
    errors: list[str] = []
    if ctx.receipt is not None and ctx.task_obj is not None:
        errors.extend(
            validate_receipt_binding(
                ctx.repo_root,
                ctx.receipt,
                goal_id=ctx.goal_id,
                task_id=ctx.task_id,
                task_obj=ctx.task_obj,
                verify_cmd=ctx.verify_cmd,
                env_fingerprint=ctx.env_fingerprint,
                candidate_ref=ctx.ref,
                ref=ctx.ref if ctx.ref and ctx.ref != "HEAD" else "",
            )
        )
    elif ctx.task_obj is not None and ctx.verify_cmd:
        binding = compute_verification_binding(
            ctx.repo_root,
            goal_id=ctx.goal_id,
            task_id=ctx.task_id,
            verify_cmd=ctx.verify_cmd,
            task_obj=ctx.task_obj,
            env_fingerprint=ctx.env_fingerprint,
        )
        for key in ("verify_cmd_digest", "verification_input_digest", "scope_digest", "claimed_goal_revision"):
            if binding.get(key) in (None, ""):
                errors.append(f"VERIFICATION_BINDING_INCOMPLETE: missing computed {key}")
    return errors


def _rule_migration_active_goals(ctx: GateContext) -> list[str]:
    return active_goals_migration_errors(ctx.repo_root)


def _rule_gitattributes_lf(ctx: GateContext) -> list[str]:
    return gitattributes_lf_errors(ctx.repo_root)


def register_builtin_gates() -> None:
    global _BUILTINS_REGISTERED
    if _BUILTINS_REGISTERED:
        return
    _BUILTINS_REGISTERED = True
    register_gate(
        "causal_epoch",
        _rule_causal_epoch,
        description="Legal-source causal epoch validation (pending commit, duplicate bootstrap, unsourced jump/stall).",
    )
    register_gate(
        "verification_binding",
        _rule_verification_binding,
        description="Complete W531 verification input-binding validation (verify cmd, input/scope digests, candidate, goal revision).",
    )
    register_gate(
        "migration_active_goals",
        _rule_migration_active_goals,
        description="Fail-closed active Goal detection before --to-thin migration.",
    )
    register_gate(
        "gitattributes_lf",
        _rule_gitattributes_lf,
        description="Verify .agents/.gitattributes contains the complete managed LF rule set.",
    )


def run_gates(
    ctx: GateContext,
    *,
    names: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    register_builtin_gates()
    selected = list(names) if names is not None else [name for name in sorted(_GATES)]
    results: dict[str, list[str]] = {}
    violations: list[str] = []
    executed: list[str] = []
    for name in selected:
        rule = resolve_gate(name)
        if rule is None:
            violations.append(f"GATE_UNKNOWN: {name}")
            results[name] = ["GATE_UNKNOWN"]
            continue
        executed.append(name)
        errs = list(rule.handler(ctx))
        results[name] = errs
        violations.extend(errs)
    return {
        "ok": not violations,
        "rules": executed,
        "results": results,
        "violations": violations,
    }


register_builtin_gates()

__all__ = [
    "GateContext",
    "GateRule",
    "list_gates",
    "register_builtin_gates",
    "register_gate",
    "resolve_gate",
    "run_gates",
]

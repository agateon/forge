#!/usr/bin/env python3
"""Tracked quality-target metrics for Agateon Forge release acceptance (V6B2-C5).

Computes the tracked optimization targets without enforcing them as mechanical
gates:

- Source single-file size distribution over the 300-600 line optimization band
  with the hard 2000-line redline.
- Independent-review median turnaround observed from the Goal PROGRESS ledger
  against the <= 35 second optimization target.

The 40 migrated ``forge_lib`` modules under ``src/agateon_forge/engine/forge_lib/``
are byte-identical to their ``runtime/scripts/forge_lib/`` mirrors. Counting them
only once in ``runtime_file_count`` avoids double-counting the same lines in both
distributions while keeping the committed baseline comparable; the hard 2000-line
redline still covers every source file.

Zero third-party dependencies (Python 3.11+ stdlib only).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[1]

FILE_SIZE_TARGET_MIN = 300
FILE_SIZE_TARGET_MAX = 600
HARD_REDLINE_LINES = 2000
REVIEW_LATENCY_TARGET_SECONDS = 35.0
BASELINE_REL_PATH = "docs/research/v0.6-beta2-quality-targets.json"
GOAL_PROGRESS_REL_PATH = ".agents/goals/V6B2/PROGRESS.jsonl"
MIGRATED_FORGE_LIB_REL = Path("engine") / "forge_lib"

SCHEMA: dict[str, Any] = {
    "schema_version": 1,
    "command": "quality-targets",
    "description": (
        "Compute and track V6B2-C5 optimization targets (300-600 line file band, "
        "<=35s median independent review) without mechanical enforcement."
    ),
    "modes": ["report", "write-baseline", "check-baseline"],
    "output_keys": ["ok", "mode", "baseline", "errors", "report", "error", "error_code"],
    "report_keys": {
        "targets": [
            "file_size_target_lines",
            "file_size_hard_redline_lines",
            "review_latency_target_seconds",
            "enforcement",
        ],
        "observed": [
            "src_file_count",
            "runtime_file_count",
            "file_size_distribution",
            "max_src_lines",
            "max_runtime_lines",
            "review_latency",
        ],
    },
}


def classify_line_counts(counts: Iterable[int]) -> dict[str, int]:
    """Classify source line counts into the tracked target band distribution."""
    values = [int(count) for count in counts]
    in_target_band = sum(1 for value in values if FILE_SIZE_TARGET_MIN <= value <= FILE_SIZE_TARGET_MAX)
    below_target = sum(1 for value in values if value < FILE_SIZE_TARGET_MIN)
    above_target = sum(1 for value in values if value > FILE_SIZE_TARGET_MAX)
    if in_target_band + below_target + above_target != len(values):
        raise ValueError("line-count distribution failed to partition inputs")
    return {
        "in_target_band": in_target_band,
        "below_target": below_target,
        "above_target": above_target,
        "total_files": len(values),
    }


def compute_review_latency(
    gaps: Iterable[float], *, target_seconds: float = REVIEW_LATENCY_TARGET_SECONDS
) -> dict[str, Any]:
    """Summarize observed review turnaround gaps against the tracked target."""
    samples = [max(0.0, float(gap)) for gap in gaps]
    target = float(target_seconds)
    if not samples:
        return {
            "samples": 0,
            "median_seconds": None,
            "target_seconds": target,
            "target_met": None,
        }
    observed_median = float(median(samples))
    return {
        "samples": len(samples),
        "median_seconds": observed_median,
        "target_seconds": target,
        "target_met": observed_median <= target,
    }


def review_latency_gaps(entries: Iterable[dict[str, Any]]) -> list[float]:
    """Extract per-task turnaround gaps from PROGRESS records up to review verdicts."""
    gaps: list[float] = []
    previous_ts: dict[str, datetime] = {}
    for entry in entries:
        task_id = str(entry.get("task_id") or "")
        raw_ts = str(entry.get("ts") or "").replace("Z", "+00:00")
        try:
            ts = datetime.fromisoformat(raw_ts)
        except ValueError:
            continue
        if entry.get("action") in {"review_pass", "review_reject"} and task_id in previous_ts:
            gaps.append(max(0.0, (ts - previous_ts[task_id]).total_seconds()))
        previous_ts[task_id] = ts
    return gaps


def _read_progress_entries(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            entries.append(parsed)
    return entries


def collect_report(repo_root: Path) -> dict[str, Any]:
    """Build the live quality-target tracking report for a repository root."""
    repo_root = Path(repo_root).resolve()
    src_root = repo_root / "src" / "agateon_forge"
    runtime_root = repo_root / "runtime" / "scripts"
    all_src_files = sorted(src_root.rglob("*.py")) if src_root.is_dir() else []
    migrated_root = src_root / MIGRATED_FORGE_LIB_REL
    src_files = [path for path in all_src_files if migrated_root not in path.parents]
    runtime_files = sorted(runtime_root.rglob("*.py")) if runtime_root.is_dir() else []
    src_counts = [len(path.read_text(encoding="utf-8").splitlines()) for path in src_files]
    runtime_counts = [len(path.read_text(encoding="utf-8").splitlines()) for path in runtime_files]
    latency = compute_review_latency(
        review_latency_gaps(_read_progress_entries(repo_root / GOAL_PROGRESS_REL_PATH))
    )
    return {
        "schema_version": 1,
        "goal_id": "V6B2",
        "subject": "v0.6.0-beta.2 tracked quality targets",
        "targets": {
            "file_size_target_lines": [FILE_SIZE_TARGET_MIN, FILE_SIZE_TARGET_MAX],
            "file_size_hard_redline_lines": HARD_REDLINE_LINES,
            "review_latency_target_seconds": REVIEW_LATENCY_TARGET_SECONDS,
            "enforcement": "optimization_target_not_mechanical_gate",
        },
        "observed": {
            "src_file_count": len(src_files),
            "runtime_file_count": len(runtime_files),
            "file_size_distribution": classify_line_counts(src_counts),
            "max_src_lines": max(src_counts, default=0),
            "max_runtime_lines": max(runtime_counts, default=0),
            "review_latency": latency,
        },
    }


def compare_with_baseline(report: dict[str, Any], baseline: dict[str, Any]) -> list[str]:
    """Detect drift between live tracked metrics and the recorded baseline."""
    errors: list[str] = []
    if baseline.get("schema_version") != 1:
        errors.append("baseline schema_version must be 1")
    if baseline.get("goal_id") != report.get("goal_id"):
        errors.append("baseline goal_id drift")
    if baseline.get("targets") != report.get("targets"):
        errors.append("quality-target thresholds drifted from recorded baseline")
    base_obs = baseline.get("observed")
    live_obs = report.get("observed")
    if not isinstance(base_obs, dict) or not isinstance(live_obs, dict):
        errors.append("baseline/report observed section missing")
        return errors
    for key in (
        "src_file_count",
        "runtime_file_count",
        "file_size_distribution",
        "max_src_lines",
        "max_runtime_lines",
    ):
        if base_obs.get(key) != live_obs.get(key):
            errors.append(
                f"recorded quality-target drift for {key}: "
                f"baseline={base_obs.get(key)!r} live={live_obs.get(key)!r}; "
                "recompute with scripts/quality_targets.py --write-baseline --json"
            )
    for key in ("max_src_lines", "max_runtime_lines"):
        live_value = live_obs.get(key)
        if not isinstance(live_value, int) or live_value > HARD_REDLINE_LINES:
            errors.append(f"{key} exceeds hard redline {HARD_REDLINE_LINES}: {live_value!r}")
    base_latency = base_obs.get("review_latency")
    live_latency = live_obs.get("review_latency")
    if not isinstance(base_latency, dict) or not isinstance(live_latency, dict):
        errors.append("review_latency tracking section missing")
        return errors
    target = float(REVIEW_LATENCY_TARGET_SECONDS)
    for label, latency in (("baseline", base_latency), ("live", live_latency)):
        samples = latency.get("samples")
        observed_median = latency.get("median_seconds")
        if not isinstance(samples, int) or samples < 0:
            errors.append(f"{label} review_latency samples invalid: {samples!r}")
            continue
        if latency.get("target_seconds") != target:
            errors.append(f"{label} review_latency target_seconds drifted from {target}s")
        if samples:
            if not isinstance(observed_median, (int, float)):
                errors.append(f"{label} review_latency median missing")
            elif latency.get("target_met") is not (observed_median <= target):
                errors.append(
                    f"{label} review_latency target_met not consistent with median <= {target}s"
                )
        else:
            if observed_median is not None or latency.get("target_met") is not None:
                errors.append(f"{label} empty review_latency must have null median and target_met")
    base_samples = base_latency.get("samples")
    live_samples = live_latency.get("samples")
    if isinstance(base_samples, int) and isinstance(live_samples, int):
        if live_samples < base_samples:
            errors.append(
                f"review_latency sample count regressed: baseline={base_samples} live={live_samples}"
            )
        elif live_samples == base_samples and base_latency.get("median_seconds") != live_latency.get(
            "median_seconds"
        ):
            errors.append("review_latency median drifted for an unchanged review sample set")
    return errors


def _emit(payload: dict[str, Any], *, json_mode: bool) -> None:
    if json_mode:
        print(json.dumps(payload, sort_keys=True))
        return
    if not payload.get("ok"):
        detail = payload.get("error") or "; ".join(payload.get("errors") or []) or "unknown failure"
        print(f"[quality-targets] FAIL: {detail}", file=sys.stderr)
        return
    report = payload.get("report")
    if isinstance(report, dict):
        observed = report["observed"]
        distribution = observed["file_size_distribution"]
        latency = observed["review_latency"]
        observed_median = latency["median_seconds"]
        median_text = "n/a" if observed_median is None else f"{observed_median:.1f}s"
        print(
            f"[quality-targets] src_files={observed['src_file_count']} "
            f"in_band={distribution['in_target_band']} below={distribution['below_target']} "
            f"above={distribution['above_target']} max_src={observed['max_src_lines']} "
            f"max_runtime={observed['max_runtime_lines']} review_samples={latency['samples']} "
            f"review_median={median_text} target_met={latency['target_met']}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Tracked quality-target metrics for Agateon Forge (V6B2-C5)"
    )
    parser.add_argument("--repo-root", default=str(REPO_ROOT))
    parser.add_argument("--json", action="store_true", dest="json_mode")
    parser.add_argument("--schema", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--write-baseline", action="store_true")
    modes.add_argument("--check-baseline", action="store_true")
    args = parser.parse_args(argv)
    if args.schema:
        print(json.dumps(SCHEMA, indent=2, sort_keys=True))
        return 0
    repo_root = Path(args.repo_root).resolve()
    baseline_path = repo_root / BASELINE_REL_PATH
    try:
        report = collect_report(repo_root)
        if args.write_baseline:
            baseline_path.parent.mkdir(parents=True, exist_ok=True)
            baseline_path.write_text(
                json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            _emit(
                {
                    "ok": True,
                    "mode": "write-baseline",
                    "baseline": BASELINE_REL_PATH,
                    "report": report,
                },
                json_mode=args.json_mode,
            )
            return 0
        if args.check_baseline:
            if not baseline_path.is_file():
                raise FileNotFoundError(f"quality-target baseline missing: {BASELINE_REL_PATH}")
            baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
            errors = compare_with_baseline(report, baseline)
            _emit(
                {
                    "ok": not errors,
                    "mode": "check-baseline",
                    "baseline": BASELINE_REL_PATH,
                    "errors": errors,
                    "report": report,
                },
                json_mode=args.json_mode,
            )
            return 0 if not errors else 1
        _emit({"ok": True, "mode": "report", "report": report}, json_mode=args.json_mode)
        return 0
    except Exception as exc:  # noqa: BLE001 - unified CLI error envelope
        _emit(
            {"ok": False, "error": str(exc), "error_code": "QUALITY_TARGETS_ERROR"},
            json_mode=args.json_mode,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

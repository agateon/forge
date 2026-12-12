#!/usr/bin/env python3
"""Minimal falsifiable prototype 2 for Forge v0.5 unified architecture.

Proves:
1. Multi-party capability ensemble admission: no single node satisfies all
   predicates, yet authorized ensemble with verified live probes + legal
   handoff edges is admitted; missing required observation capability (e.g.
   vision_eval) or missing legal handoff is rejected (no DOM fallback).
2. Trust-external offline release source identity (5-cell matrix):
   - Clean tree -> PASS
   - Tampered asset (same HEAD) -> REJECTED
   - Tampered asset + tampered self-asserted bundle-meta.json -> REJECTED
     when verified against out-of-band trusted manifest digest.
3. Progress-aware adaptive circuit breaker vs rigid fixed-round cap:
   - Genuine measurable progress across 4 rounds within resource budget -> CONVERGES.
   - Repeated same-cause failure signature across 2 rounds -> TRIPS IMMEDIATELY.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path


def admit_capability_ensemble(
    required_predicates: set[str],
    participants: list[dict],
    handoff_edges: set[tuple[str, str]],
) -> tuple[bool, dict]:
    """Check if an authorized multi-party ensemble jointly covers all predicates."""
    covered: dict[str, str] = {}
    for pred in sorted(required_predicates):
        for p in participants:
            if p.get("probe_status") == "VERIFIED" and pred in p.get("capabilities", set()):
                covered[pred] = p["id"]
                break
    missing = sorted(required_predicates - set(covered.keys()))
    if missing:
        return False, {"reason": "MISSING_CAPABILITY", "missing": missing, "covered": covered}

    # Verify legal handoff connectivity between distinct participants used
    used_nodes = sorted(set(covered.values()))
    if len(used_nodes) > 1:
        # Require every non-controller execution/observation node to have a handoff path to evaluator
        eval_node = covered.get("vision_eval") or covered.get("reasoning_fresh_context") or used_nodes[0]
        for node in used_nodes:
            if node == eval_node:
                continue
            if (node, eval_node) not in handoff_edges and (eval_node, node) not in handoff_edges:
                return False, {
                    "reason": "MISSING_LEGAL_HANDOFF",
                    "disconnected": [node, eval_node],
                    "covered": covered,
                }
    return True, {"reason": "ENSEMBLE_ADMITTED", "covered": covered}


def verify_offline_bundle(
    bundle_dir: Path,
    manifest_assets: list[str],
    out_of_band_manifest_sha256: str,
) -> tuple[bool, str]:
    """Verify offline bundle assets against an out-of-band trusted manifest digest."""
    meta_file = bundle_dir / "bundle-meta.json"
    if not meta_file.is_file():
        return False, "MISSING_BUNDLE_META"
    actual_meta_digest = hashlib.sha256(meta_file.read_bytes()).hexdigest()
    if actual_meta_digest != out_of_band_manifest_sha256:
        return False, "UNTRUSTED_OR_TAMPERED_MANIFEST"

    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    for rel in manifest_assets:
        p = bundle_dir / rel
        if not p.is_file():
            return False, f"MISSING_ASSET:{rel}"
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        if digest != meta["asset_sha256"].get(rel):
            return False, f"SOURCE_IDENTITY_REJECTED:{rel}"
    return True, "OFFLINE_SOURCE_VERIFIED"


def run_adaptive_breaker(attempts: list[dict], max_cost_units: int) -> dict:
    """Progress-aware circuit breaker: no arbitrary fixed round cap."""
    total_cost = 0
    prev_failure_sig: str | None = None
    prev_open_defects: int | None = None

    for idx, att in enumerate(attempts, start=1):
        total_cost += att["cost"]
        if total_cost > max_cost_units:
            return {"status": "TRIPPED", "reason": "RESOURCE_BUDGET_EXCEEDED", "round": idx, "cost": total_cost}
        if att["open_defects"] == 0:
            return {"status": "CONVERGED", "reason": "OBLIGATIONS_SATISFIED", "round": idx, "cost": total_cost}

        sig = att["failure_signature"]
        same_cause = prev_failure_sig is not None and sig == prev_failure_sig
        no_progress = prev_open_defects is not None and att["open_defects"] >= prev_open_defects
        if same_cause and no_progress:
            return {"status": "TRIPPED", "reason": "NO_PROGRESS_REPEAT_FAILURE", "round": idx, "cost": total_cost}
        prev_failure_sig = sig
        prev_open_defects = att["open_defects"]

    return {"status": "INCOMPLETE", "reason": "EXHAUSTED_INPUT", "round": len(attempts), "cost": total_cost}


def main() -> None:
    out: dict[str, object] = {}

    # 1. Multi-party capability ensemble admission
    reqs = {"reasoning_fresh_context", "vision_eval", "browser_playwright", "trusted_tx_write"}
    nodes = [
        {"id": "cloud-harness", "probe_status": "VERIFIED", "capabilities": {"reasoning_fresh_context", "vision_eval"}},
        {"id": "ci-runner", "probe_status": "VERIFIED", "capabilities": {"browser_playwright"}},
        {"id": "trusted-exec", "probe_status": "VERIFIED", "capabilities": {"trusted_tx_write"}},
    ]
    # Prove no single node covers all requirements
    no_single_node = all(not reqs.issubset(n["capabilities"]) for n in nodes)
    ok_ens, _ = admit_capability_ensemble(
        reqs, nodes, {("ci-runner", "cloud-harness"), ("cloud-harness", "trusted-exec")}
    )
    # Missing vision_eval (only DOM/playwright) -> MUST REJECT
    nodes_no_vision = [
        {"id": "text-harness", "probe_status": "VERIFIED", "capabilities": {"reasoning_fresh_context"}},
        {"id": "ci-runner", "probe_status": "VERIFIED", "capabilities": {"browser_playwright"}},
        {"id": "trusted-exec", "probe_status": "VERIFIED", "capabilities": {"trusted_tx_write"}},
    ]
    bad_vis, info_vis = admit_capability_ensemble(
        reqs, nodes_no_vision, {("ci-runner", "text-harness"), ("text-harness", "trusted-exec")}
    )
    # Missing legal handoff -> MUST REJECT
    bad_handoff, info_ho = admit_capability_ensemble(reqs, nodes, {("cloud-harness", "trusted-exec")})
    out["ensemble_multi_party_admitted"] = no_single_node and ok_ens
    out["ensemble_missing_vision_rejected"] = (not bad_vis) and info_vis["reason"] == "MISSING_CAPABILITY"
    out["ensemble_missing_handoff_rejected"] = (not bad_handoff) and info_ho["reason"] == "MISSING_LEGAL_HANDOFF"

    # 2. Trust-external offline release source identity
    with tempfile.TemporaryDirectory(prefix="forge-v05-proto2-") as td:
        bdir = Path(td)
        (bdir / "runtime").mkdir()
        asset_rel = "runtime/TEMPLATES.md"
        clean_bytes = b"# Clean Release Asset v0.4.8\n"
        (bdir / asset_rel).write_bytes(clean_bytes)
        clean_digest = hashlib.sha256(clean_bytes).hexdigest()
        meta_bytes = json.dumps({"version": "0.4.8", "asset_sha256": {asset_rel: clean_digest}}, sort_keys=True).encode("utf-8")
        (bdir / "bundle-meta.json").write_bytes(meta_bytes)
        trusted_oob_digest = hashlib.sha256(meta_bytes).hexdigest()

        c1_ok, _ = verify_offline_bundle(bdir, [asset_rel], trusted_oob_digest)
        # Tamper asset only
        (bdir / asset_rel).write_bytes(clean_bytes + b"<!-- tampered -->\n")
        c2_ok, c2_msg = verify_offline_bundle(bdir, [asset_rel], trusted_oob_digest)
        # Tamper BOTH asset AND self-asserted bundle-meta.json
        tampered_digest = hashlib.sha256((bdir / asset_rel).read_bytes()).hexdigest()
        (bdir / "bundle-meta.json").write_bytes(
            json.dumps({"version": "0.4.8", "asset_sha256": {asset_rel: tampered_digest}}, sort_keys=True).encode("utf-8")
        )
        c3_ok, c3_msg = verify_offline_bundle(bdir, [asset_rel], trusted_oob_digest)

        out["offline_clean_verified"] = c1_ok
        out["offline_tampered_asset_rejected"] = (not c2_ok) and c2_msg.startswith("SOURCE_IDENTITY_REJECTED")
        out["offline_tampered_asset_and_meta_rejected"] = (not c3_ok) and c3_msg == "UNTRUSTED_OR_TAMPERED_MANIFEST"

    # 3. Progress-aware adaptive circuit breaker
    progress_run = run_adaptive_breaker(
        [
            {"open_defects": 4, "failure_signature": "layout-overlap", "cost": 10},
            {"open_defects": 2, "failure_signature": "contrast-low", "cost": 10},
            {"open_defects": 1, "failure_signature": "focus-ring", "cost": 10},
            {"open_defects": 0, "failure_signature": "", "cost": 10},
        ],
        max_cost_units=100,
    )
    stuck_run = run_adaptive_breaker(
        [
            {"open_defects": 2, "failure_signature": "same-timeout", "cost": 10},
            {"open_defects": 2, "failure_signature": "same-timeout", "cost": 10},
            {"open_defects": 2, "failure_signature": "same-timeout", "cost": 10},
        ],
        max_cost_units=100,
    )
    out["adaptive_breaker_allows_4_round_progress"] = progress_run["status"] == "CONVERGED" and progress_run["round"] == 4
    out["adaptive_breaker_trips_repeat_failure_at_round_2"] = (
        stuck_run["status"] == "TRIPPED"
        and stuck_run["reason"] == "NO_PROGRESS_REPEAT_FAILURE"
        and stuck_run["round"] == 2
    )

    out["all_passed"] = all(v is True for v in out.values())
    print(json.dumps(out, indent=2))
    if not out["all_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

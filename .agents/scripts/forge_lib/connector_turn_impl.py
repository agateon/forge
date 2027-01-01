#!/usr/bin/env python3
"""Run the existing Forge FSM and turn gates on exact Connector staging commits.

Strict privilege boundary:
- Low-privilege `prepare`, `verify`, and `seal` run with read-only credentials.
  Only `seal` executes the claimed task's `verify_cmd` (via the trusted sibling
  `proto.py`), producing a candidate-bound sealed payload JSON.
- High-privilege `apply-cas` NEVER executes candidate code, candidate controller
  scripts, or `verify_cmd`. For `seal`, it verifies the sealed payload and its
  cryptographic/tree-digest receipt purely against Git objects, then atomically
  advances the integration branch via expected-head CAS.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

# Importing the FSM must not dirty an otherwise clean checkout.
sys.dont_write_bytecode = True
_TRUSTED_SCRIPT_DIR = str(Path(__file__).resolve().parents[1])
if _TRUSTED_SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _TRUSTED_SCRIPT_DIR)
import proto
from forge_lib import coordination, verify_signals

TRUSTED_SCRIPT_DIR = Path(__file__).resolve().parents[1]
TRUSTED_PROTO = TRUSTED_SCRIPT_DIR / "proto.py"
TRUSTED_HYGIENE = TRUSTED_SCRIPT_DIR / "hygiene_check.py"

REQUEST = ".agents/connector-request.json"
RESULT = ".agents/connector-result.json"
LOCK = ".agents/lock.json"
TASKS = ".agents/current/TASKS.yaml"
PROGRESS = ".agents/current/PROGRESS.jsonl"
HANDOFF = ".agents/current/HANDOFF.md"
RELEASE = ".agents/current/RELEASE.json"
AUTHORITATIVE_STATE = {LOCK, TASKS, PROGRESS, HANDOFF}


def resolve_goal_state_paths(root: Path, ref: str = "", goal_id: str | None = None) -> dict[str, str]:
    """Resolve active goal directory & state file paths across v0.5 unified and v0.4.8 legacy layouts."""
    if ref:
        has_coord = bool(git(root, "ls-tree", ref, "--", coordination.COORDINATION_REL))
        if has_coord:
            coord = json.loads(at(root, ref, coordination.COORDINATION_REL))
            active_goals = coord.get("active_goals") or {}
            gid = goal_id or (sorted(active_goals)[0] if isinstance(active_goals, dict) and active_goals else "")
            entry = active_goals.get(gid, {}) if isinstance(active_goals, dict) else {}
            goal_dir = str(entry.get("goal_dir") or f"{coordination.GOALS_DIR_REL}/{gid}").rstrip("/")
            return {
                "unified": "true",
                "goal_id": gid,
                "goal_dir": goal_dir,
                "lock_or_coord": coordination.COORDINATION_REL,
                "tasks": f"{goal_dir}/TASKS.yaml",
                "progress": f"{goal_dir}/PROGRESS.jsonl",
                "handoff": f"{goal_dir}/HANDOFF.md",
                "release": f"{goal_dir}/RELEASE.json",
            }
    elif coordination.is_unified_state(root):
        coord = coordination.load_coordination(root)
        active_goals = coord.get("active_goals") or {}
        gid = goal_id or (sorted(active_goals)[0] if isinstance(active_goals, dict) and active_goals else "")
        goal_dir = coordination.resolve_active_goal_rel(root, goal_id=gid).rstrip("/")
        return {
            "unified": "true",
            "goal_id": gid,
            "goal_dir": goal_dir,
            "lock_or_coord": coordination.COORDINATION_REL,
            "tasks": f"{goal_dir}/TASKS.yaml",
            "progress": f"{goal_dir}/PROGRESS.jsonl",
            "handoff": f"{goal_dir}/HANDOFF.md",
            "release": f"{goal_dir}/RELEASE.json",
        }
    return {
        "unified": "false",
        "goal_id": goal_id or "",
        "goal_dir": ".agents/current",
        "lock_or_coord": LOCK,
        "tasks": TASKS,
        "progress": PROGRESS,
        "handoff": HANDOFF,
        "release": RELEASE,
    }

def _lock_view_from_raw(raw_json: str, *, unified: bool) -> dict:
    data = json.loads(raw_json)
    if not unified:
        return data
    leases = data.get("leases") or {}
    active = next(
        (
            (uk, lv)
            for uk, lv in leases.items()
            if isinstance(lv, dict) and str(lv.get("state", "ACTIVE")).upper() == "ACTIVE"
        ),
        None,
    )
    if active:
        uk, lv = active
        return {
            "status": "locked",
            "owner": str(lv.get("owner", "")),
            "task_id": str(lv.get("task_id") or (uk.split("/", 1)[1] if "/" in uk else uk)),
            "fencing_token": int(data.get("fencing_token", 0) or 0),
            "base_sha": str(lv.get("base_sha", "")),
            "expire_at": str(lv.get("expires_at") or lv.get("expire_at") or ""),
        }
    active_goals = data.get("active_goals") or {}
    return {
        "status": "unlocked" if active_goals else "halted",
        "owner": "",
        "task_id": "",
        "fencing_token": int(data.get("fencing_token", 0) or 0),
        "base_sha": "",
        "expire_at": "",
    }

MARKER = "FORGE_CONNECTOR_RESULT="
PROTECTED = (".agents/scripts/", ".agents/skills/", ".agents/adapters/", ".github/workflows/")
PROTECTED_FILES = {REQUEST, ".agents/config.json", ".agents/PROTOCOL.md",
                   ".agents/RELEASE-ACCEPTANCE.md", ".agents/TEMPLATES.md"}


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True, encoding="utf-8", errors="replace").rstrip("\n")


def at(root: Path, sha: str, path: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(root), "show", f"{sha}:{path}"]
    ).decode("utf-8")


def changed(root: Path, base: str, target: str) -> set[str]:
    return set(filter(None, git(root, "diff", "--no-renames", "--name-only", "-z",
                                base, target, "--").split("\0")))


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def valid_commit(root: Path, candidate: str) -> None:
    require(bool(re.fullmatch(r"[0-9a-f]{40,64}", candidate)), "full candidate SHA required")
    resolved = git(root, "rev-parse", "--verify", f"{candidate}^{{commit}}")
    require(resolved == candidate, "candidate commit not found in local git object store")


def clean(root: Path, candidate: str) -> None:
    valid_commit(root, candidate)
    require(git(root, "rev-parse", "HEAD") == candidate, "wrong checkout candidate")
    require(not git(root, "status", "--porcelain", "--untracked-files=normal"),
            "candidate checkout is dirty")


def parent(root: Path, commit: str) -> str:
    fields = git(root, "rev-list", "--parents", "-n", "1", commit).split()
    require(len(fields) == 2, "staging and claim commits must have one parent")
    return fields[1]


def run(root: Path, *args: str) -> None:
    """Invoke the trusted sibling proto.py (NEVER candidate .agents/scripts/proto.py)."""
    subprocess.run(
        [sys.executable, str(TRUSTED_PROTO), "--repo-root", str(root), *args],
        cwd=root,
        check=True,
    )


def entries(raw: str) -> list[dict]:
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def last_author(raw: str, task_id: str) -> str | None:
    for event in reversed(entries(raw)):
        if event.get("task_id") == task_id and event.get("action") in {
            "implement", "review_fix"
        }:
            return event.get("node")
    return None


def file_entry(root: Path, path: str) -> dict:
    file = root / path
    require(file.is_file() and not file.is_symlink(), "invalid generated file")
    return {"path": path, "mode": "100644", "type": "blob",
            "content": file.read_bytes().decode("utf-8"),
            "blob_sha": git(root, "hash-object", "--no-filters", path)}


def prepare(root: Path, candidate: str, *, require_checkout: bool = True) -> dict:
    if require_checkout:
        clean(root, candidate)
    else:
        valid_commit(root, candidate)
    base = parent(root, candidate)
    require(changed(root, base, candidate) == {REQUEST}, "claim request must be the only change")
    require(git(root, "ls-tree", base, "--", REQUEST) == "", "request already exists in base")
    require(git(root, "ls-tree", candidate, "--", REQUEST).startswith("100644 blob "),
            "request must be a regular file")
    request = json.loads(at(root, candidate, REQUEST))
    require(isinstance(request, dict) and request.get("base_sha") == base, "request base mismatch")
    owner, caps = request.get("owner"), request.get("capabilities", [])
    require(isinstance(owner, str) and bool(re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", owner)),
            "invalid node identity")
    require(isinstance(caps, list) and all(isinstance(c, str) and
            re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", c) for c in caps), "invalid capabilities")
    cap_arg = ",".join(caps)
    config = json.loads(at(root, base, ".agents/config.json"))
    branch = config["integration_branch"]
    require(branch != config["default_branch"], "integration branch cannot be default branch")
    result = {"request_sha": candidate, "base_sha": base, "branch": branch, "owner": owner}
    with tempfile.TemporaryDirectory(prefix="forge-connector-") as directory:
        checkout = Path(directory) / "repo"
        subprocess.run(["git", "clone", "--shared", "--no-checkout", str(root), str(checkout)],
                       check=True, stdout=subprocess.DEVNULL)
        git(checkout, "check-ref-format", "--branch", branch)
        git(checkout, "checkout", "-B", branch, base)
        run(checkout, "check")
        py_exe = verify_signals.resolve_python_executable()
        plan = json.loads(subprocess.check_output(
            [py_exe, str(TRUSTED_PROTO), "--repo-root", str(checkout),
             "next", "--json", "--capabilities", cap_arg], cwd=checkout, text=True, encoding="utf-8", errors="replace"))
        result.update(plan=plan, decision=plan["decision"], changes=[])
        if plan["decision"] != "CLAIM":
            return result
        rc = subprocess.run([py_exe, str(TRUSTED_PROTO), "--repo-root", str(checkout),
                             "lock", "--owner", owner, "--capabilities", cap_arg], cwd=checkout).returncode
        require(rc in (0, 2), "FSM did not grant a claim")
        run(checkout, "check")
        sp = resolve_goal_state_paths(checkout)
        lock_rel, tasks_rel, progress_rel = sp["lock_or_coord"], sp["tasks"], sp["progress"]
        paths = set(filter(None, git(checkout, "diff", "--name-only", "-z", "HEAD", "--").split("\0")))
        require(lock_rel in paths and paths <= {lock_rel, tasks_rel}, "unexpected claim changes")
        lock = _lock_view_from_raw((checkout / lock_rel).read_text(), unified=(sp["unified"] == "true"))
        if rc == 0:
            task = next(t for t in proto.parse_tasks_yaml((checkout / tasks_rel).read_text())["tasks"]
                        if t["id"] == lock["task_id"])
            if task["status"] == "IN_REVIEW":
                author = last_author(at(root, base, progress_rel), task["id"])
                if not author or author == owner:
                    result["decision"] = "SKIP_INDEPENDENCE"
                    return result
        result.update(decision="CLAIM" if rc == 0 else "EXPIRED_RELEASE",
                      lock=lock, changes=[file_entry(checkout, p) for p in sorted(paths)])
        return result


def turn_context(
    root: Path,
    candidate: str,
    *,
    require_checkout: bool = True,
) -> tuple[str, dict, dict, dict | None]:
    if require_checkout:
        clean(root, candidate)
    else:
        valid_commit(root, candidate)
    held = parent(root, candidate)
    sp = resolve_goal_state_paths(root, ref=held)
    is_uni = sp["unified"] == "true"
    lock_rel, tasks_rel, progress_rel = sp["lock_or_coord"], sp["tasks"], sp["progress"]
    lock = _lock_view_from_raw(at(root, held, lock_rel), unified=is_uni)
    require(lock.get("status") == "locked" and lock.get("owner") and lock.get("task_id"),
            "candidate parent has no named lease")
    expiry = datetime.fromisoformat(lock["expire_at"].replace("Z", "+00:00"))
    require(datetime.now(timezone.utc) < expiry, "lease expired")
    base = lock.get("base_sha")
    require(base == parent(root, held), "lease base is not the claim parent")
    prior = _lock_view_from_raw(at(root, base, lock_rel), unified=is_uni)
    require(lock.get("fencing_token") == prior.get("fencing_token", 0) + 1 and
            changed(root, base, held) <= {lock_rel, tasks_rel}, "invalid claim transition")
    for ref_sha in (held, candidate):
        try:
            cfg = json.loads(at(root, ref_sha, ".agents/config.json"))
        except (subprocess.SubprocessError, ValueError):
            cfg = {}
        policy = cfg.get("project_policy") if isinstance(cfg, dict) else None
        if isinstance(policy, dict) and (policy.get("explicit_stop") or policy.get("authorization_revoked")):
            why = "explicit_stop" if policy.get("explicit_stop") else "authorization_revoked"
            require(False, f"STOP_REVOKED ({why}): connector turn cannot verify or seal after stop/revocation")
    paths = changed(root, held, candidate)
    require(lock_rel not in paths and LOCK not in paths, "work candidate must retain the claimed lock")
    require(not any(p in PROTECTED_FILES or p.startswith(PROTECTED) for p in paths),
            "connector turn cannot change its own gate, config or workflow")
    old_tasks = proto.parse_tasks_yaml(at(root, held, tasks_rel))["tasks"]
    task = next((t for t in old_tasks if t["id"] == lock["task_id"]), None)
    require(task is not None, "claimed task missing")

    old_progress = at(root, held, progress_rel)
    structured_delivery: dict | None = None
    if RESULT in paths:
        require(git(root, "ls-tree", held, "--", RESULT) == "",
                "connector-result.json already exists in held parent")
        require(git(root, "ls-tree", candidate, "--", RESULT).startswith("100644 blob "),
                "connector-result.json must be a regular file")
        tampered = sorted(
            p for p in paths if p in AUTHORITATIVE_STATE or coordination.is_authoritative_state_path(p)
        )
        require(
            not tampered,
            f"WORKER_STATE_TAMPERED: structured connector delivery cannot directly modify {', '.join(tampered)}",
        )
        raw_result = json.loads(at(root, candidate, RESULT))
        ok_val, val_errs, norm = proto.auto_exec.validate_worker_delivery(
            raw_result,
            expected_task_id=lock["task_id"],
            expected_owner=lock["owner"],
            expected_epoch=lock["fencing_token"],
            expected_base_sha=base,
            dirty_paths=paths,
        )
        require(ok_val, f"invalid connector-result.json: {'; '.join(val_errs)}")
        structured_delivery = norm
    else:
        new_progress = at(root, candidate, progress_rel)
        require(new_progress.startswith(old_progress), "progress must be append-only")
        events = entries(new_progress[len(old_progress):])
        require(any(e.get("node") == lock["owner"] and e.get("epoch") == lock["fencing_token"]
                    and e.get("task_id") == lock["task_id"] and e.get("verify_exit") == 0
                    for e in events), "missing current-turn progress record")

    if task["status"] == "IN_REVIEW":
        author = last_author(old_progress, task["id"])
        require(bool(author and author != lock["owner"]), "review requires a different implementing node")
    return held, lock, task, structured_delivery


def _verify_diff_for_candidate(
    root: Path,
    candidate: str,
    lock: dict,
    *,
    structured: bool,
) -> list[str]:
    errs = proto.verify_diff(
        root,
        base_ref=lock["base_sha"],
        target_ref=candidate,
        task_id=lock["task_id"],
        strict_scope=True,
        require_verify_proof=False,
    )
    if structured:
        # `.agents/connector-result.json` is an ephemeral structured delivery envelope
        # removed by the trusted controller during `seal` / `apply-cas`.
        errs = [e for e in errs if f"modified '{RESULT}' outside" not in e]
    return errs


def verify(root: Path, candidate: str) -> None:
    _, lock, _, structured = turn_context(root, candidate, require_checkout=True)
    run(root, "check")
    # Connector staging candidates do not execute verify_cmd on the unprivileged worker;
    # trusted CI runs verify_cmd and generates the candidate-bound receipt in `seal`.
    vdiff_errs = _verify_diff_for_candidate(root, candidate, lock, structured=structured is not None)
    if vdiff_errs:
        for err in vdiff_errs:
            print(f"  - {err}", file=sys.stderr)
        raise subprocess.CalledProcessError(1, [sys.executable, str(TRUSTED_PROTO), "verify-diff"])
    subprocess.run(
        [sys.executable, str(TRUSTED_HYGIENE), "--repo-root", str(root)],
        cwd=root,
        check=True,
    )
    clean(root, candidate)


def seal(root: Path, candidate: str, *, output_json: Path | None = None) -> dict:
    """Low-privilege sealing phase: executes verify_cmd and emits sealed payload + receipt."""
    held, lock, task, structured = turn_context(root, candidate, require_checkout=True)
    command = task.get("verify_cmd")
    require(isinstance(command, str) and bool(command.strip()), "task has no verify_cmd")
    sp = resolve_goal_state_paths(root, ref=candidate)
    lock_rel, tasks_rel, progress_rel = sp["lock_or_coord"], sp["tasks"], sp["progress"]
    handoff_rel, release_rel = sp["handoff"], sp["release"]
    cand_tasks = proto.parse_tasks_yaml(at(root, candidate, tasks_rel))["tasks"]
    cand_task = next((t for t in cand_tasks if t["id"] == lock["task_id"]), None)
    require(cand_task is not None and str(cand_task.get("verify_cmd") or "").strip() == command.strip(),
            "connector turn cannot alter claimed task verify_cmd")
    verify(root, candidate)

    receipt_rel = f"{sp['goal_dir']}/evidence/verify-{lock['task_id']}.json"
    receipt_path = root / receipt_rel
    receipt_sha256 = ""

    if structured is not None:
        # Driver-owned materialization from `.agents/connector-result.json` via trusted proto.py.
        run(
            root,
            "deliver-result",
            "--result-file",
            str(root / RESULT),
            "--owner",
            str(lock["owner"]),
            "--expected-epoch",
            str(lock["fencing_token"]),
            "--base-sha",
            str(lock["base_sha"]),
            "--no-unlock",
        )
        if receipt_path.is_file():
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            receipt["execution_source"] = "ci.trusted"
            receipt["head_sha"] = candidate
            receipt["receipt_sha256"] = proto.compute_verify_receipt_digest(receipt)
            receipt_sha256 = receipt["receipt_sha256"]
            receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        # Remove ephemeral delivery envelope before unlocking & check
        if (root / RESULT).exists():
            (root / RESULT).unlink()
        run(root, "unlock")
        run(root, "check")

        modified = set(filter(None, git(root, "diff", "--name-only", "HEAD", "--").splitlines()))
        untracked = set(filter(None, git(root, "ls-files", "--others", "--exclude-standard").splitlines()))
        changed_after = (modified | untracked) - {RESULT}
        allowed_after = {lock_rel, tasks_rel, progress_rel, handoff_rel, receipt_rel, release_rel}
        require(lock_rel in changed_after and changed_after <= allowed_after,
                f"structured seal changed unexpected files: {sorted(changed_after)}")
        changes = [file_entry(root, p) for p in sorted(changed_after)]
        changes.append({"path": RESULT, "action": "delete"})
    else:
        # Legacy mode: execute claimed task's exact verify_cmd via trusted proto.py run-verify.
        run(root, "run-verify", "--task-id", lock["task_id"])
        require(receipt_path.is_file(), "run-verify did not produce verification receipt")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        receipt["execution_source"] = "ci.trusted"
        receipt["head_sha"] = candidate
        receipt["receipt_sha256"] = proto.compute_verify_receipt_digest(receipt)
        receipt_sha256 = receipt["receipt_sha256"]
        receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        run(root, "unlock")
        run(root, "check")
        modified = set(filter(None, git(root, "diff", "--name-only", "HEAD", "--").splitlines()))
        untracked = set(filter(None, git(root, "ls-files", "--others", "--exclude-standard").splitlines()))
        changed_after = modified | untracked
        require(lock_rel in changed_after and receipt_rel in changed_after and changed_after <= {lock_rel, receipt_rel},
                f"unlock changed unexpected files: {sorted(changed_after)}")
        changes = [file_entry(root, lock_rel), file_entry(root, receipt_rel)]

    product_tree_digest = proto.compute_product_tree_digest(root, ref=candidate)
    payload = {
        "schema_version": 1,
        "candidate_sha": candidate,
        "held_sha": held,
        "owner": lock["owner"],
        "epoch": lock["fencing_token"],
        "expire_at": lock["expire_at"],
        "task_id": lock["task_id"],
        "product_tree_digest": product_tree_digest,
        "receipt_path": receipt_rel if receipt_path.is_file() else "",
        "receipt_sha256": receipt_sha256,
        "structured_delivery": structured is not None,
        "changes": changes,
    }
    if output_json is not None:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def _verify_sealed_payload(root: Path, candidate: str, payload: dict) -> tuple[str, dict, list[dict]]:
    """Independently verify a low-privilege sealed payload against Git objects.

    NEVER executes candidate code, candidate controller scripts, or verify_cmd.
    """
    require(isinstance(payload, dict), "sealed payload must be a JSON object")
    require(payload.get("candidate_sha") == candidate,
            f"sealed payload candidate_sha mismatch: {payload.get('candidate_sha')!r} != {candidate!r}")

    held, lock, task, structured = turn_context(root, candidate, require_checkout=False)
    require(payload.get("held_sha") == held,
            f"sealed payload held_sha mismatch: {payload.get('held_sha')!r} != {held!r}")
    require(payload.get("owner") == lock["owner"], "sealed payload owner mismatch")
    require(int(payload.get("epoch", -1)) == int(lock["fencing_token"]), "sealed payload epoch mismatch")
    if payload.get("task_id"):
        require(payload.get("task_id") == lock["task_id"], "sealed payload task_id mismatch")

    sp = resolve_goal_state_paths(root, ref=candidate)
    is_uni = sp["unified"] == "true"
    lock_rel, tasks_rel, progress_rel = sp["lock_or_coord"], sp["tasks"], sp["progress"]
    handoff_rel, release_rel = sp["handoff"], sp["release"]
    command = task.get("verify_cmd")
    require(isinstance(command, str) and bool(command.strip()), "task has no verify_cmd")
    cand_tasks = proto.parse_tasks_yaml(at(root, candidate, tasks_rel))["tasks"]
    cand_task = next((t for t in cand_tasks if t["id"] == lock["task_id"]), None)
    require(cand_task is not None and str(cand_task.get("verify_cmd") or "").strip() == command.strip(),
            "connector turn cannot alter claimed task verify_cmd")

    vdiff_errs = _verify_diff_for_candidate(root, candidate, lock, structured=structured is not None)
    require(not vdiff_errs, f"verify_diff failed in trusted writeback: {'; '.join(vdiff_errs)}")

    changes = payload.get("changes")
    require(isinstance(changes, list) and len(changes) > 0, "sealed payload missing changes")
    receipt_rel = f"{sp['goal_dir']}/evidence/verify-{lock['task_id']}.json"
    allowed_paths = (
        {lock_rel, tasks_rel, progress_rel, handoff_rel, receipt_rel, release_rel, RESULT}
        if structured is not None
        else {lock_rel, receipt_rel}
    )

    by_path: dict[str, dict] = {}
    for ch in changes:
        require(isinstance(ch, dict) and isinstance(ch.get("path"), str), "malformed change entry in sealed payload")
        p = ch["path"]
        require(p in allowed_paths, f"disallowed path in sealed payload changes: {p!r}")
        if ch.get("action") == "delete":
            require(p == RESULT, f"only {RESULT} may be deleted by sealed payload")
        else:
            require(isinstance(ch.get("content"), str), f"missing string content for change {p!r}")
        by_path[p] = ch

    require(lock_rel in by_path and by_path[lock_rel].get("action") != "delete", f"sealed payload missing unlocked {lock_rel}")
    new_lock = _lock_view_from_raw(by_path[lock_rel]["content"], unified=is_uni)
    require(new_lock.get("status") == "unlocked", f"sealed payload {lock_rel} must be unlocked")
    require(int(new_lock.get("fencing_token", -1)) == int(lock["fencing_token"]),
            "sealed payload lock fencing_token mismatch")

    requires_receipt = (
        structured is None
        or structured["delivery_type"] in {"implement", "accept"}
        or (structured["delivery_type"] == "review" and structured["verdict"] == "APPROVE")
    )
    if requires_receipt:
        require(receipt_rel in by_path and by_path[receipt_rel].get("action") != "delete",
                f"sealed payload missing verification receipt {receipt_rel}")
        receipt = json.loads(by_path[receipt_rel]["content"])
        require(isinstance(receipt, dict), "verification receipt must be a JSON object")
        require(receipt.get("exit_code") == 0, f"verification receipt has non-zero exit_code: {receipt.get('exit_code')!r}")
        require(receipt.get("execution_source") == "ci.trusted",
                f"verification receipt execution_source must be 'ci.trusted', got {receipt.get('execution_source')!r}")
        require(receipt.get("head_sha") == candidate,
                f"verification receipt head_sha mismatch: {receipt.get('head_sha')!r} != {candidate!r}")
        require(receipt.get("task_id") == lock["task_id"],
                f"verification receipt task_id mismatch: {receipt.get('task_id')!r} != {lock['task_id']!r}")
        expected_rec_sha = proto.compute_verify_receipt_digest(receipt)
        require(receipt.get("receipt_sha256") == expected_rec_sha,
                "verification receipt_sha256 digest mismatch (tampered receipt)")
        if payload.get("receipt_sha256"):
            require(payload.get("receipt_sha256") == expected_rec_sha,
                    "sealed payload receipt_sha256 does not match receipt content")
        actual_tree_digest = proto.compute_product_tree_digest(root, ref=candidate)
        require(receipt.get("product_tree_digest") == actual_tree_digest,
                "verification receipt product_tree_digest does not match candidate Git tree")
        if payload.get("product_tree_digest"):
            require(payload.get("product_tree_digest") == actual_tree_digest,
                    "sealed payload product_tree_digest does not match candidate Git tree")

    return held, lock, changes


def _ref_sha(root: Path, ref: str) -> str:
    p = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", ref], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.stdout.strip() if p.returncode == 0 else ""


def reconcile(
    root: Path,
    *,
    remote: str = "origin",
    branch: str = "",
    expected_epoch: int | None = None,
    candidate: str = "",
) -> dict:
    """Reconcile live remote integration branch state before retrying or confirming a transaction."""
    cfg_path = root / ".agents/config.json"
    if cfg_path.is_file():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    elif candidate:
        cfg = json.loads(at(root, candidate, ".agents/config.json"))
    else:
        raise ValueError("missing .agents/config.json")
    target_branch = branch or cfg["integration_branch"]
    require(target_branch != cfg["default_branch"], "integration branch cannot be default branch")
    subprocess.run(
        ["git", "-C", str(root), "fetch", "--no-tags", remote, f"refs/heads/{target_branch}"],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    remote_head = _ref_sha(root, "FETCH_HEAD")
    require(bool(remote_head), f"could not resolve {remote}/{target_branch}")
    sp_rem = resolve_goal_state_paths(root, ref=remote_head)
    lock = _lock_view_from_raw(at(root, remote_head, sp_rem["lock_or_coord"]), unified=(sp_rem["unified"] == "true"))
    remote_cfg = json.loads(at(root, remote_head, ".agents/config.json"))
    policy = remote_cfg.get("project_policy") or {}
    revoked = bool(policy.get("explicit_stop") or policy.get("authorization_revoked"))

    status = "PENDING"
    if revoked:
        status = "REVOKED"
    elif candidate and (
        remote_head == candidate
        or subprocess.run(
            ["git", "-C", str(root), "merge-base", "--is-ancestor", candidate, remote_head],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode == 0
    ):
        status = "APPLIED"
    elif expected_epoch is not None and int(lock.get("fencing_token", 0) or 0) > int(expected_epoch):
        status = "STALE_EPOCH"
    elif lock.get("status") == "locked":
        exp = str(lock.get("expire_at") or "")
        if exp:
            expiry = datetime.fromisoformat(exp.replace("Z", "+00:00"))
            if datetime.now(timezone.utc) >= expiry:
                status = "EXPIRED_LEASE"

    return {
        "status": status,
        "remote": remote,
        "branch": target_branch,
        "remote_head": remote_head,
        "lock_status": lock.get("status", ""),
        "fencing_token": int(lock.get("fencing_token", 0) or 0),
        "owner": lock.get("owner", ""),
        "task_id": lock.get("task_id", ""),
        "revoked": revoked,
    }


def propose(root: Path, candidate: str, *, owner: str, task_id: str) -> dict:
    """Evaluate a single-step unleased staging proposal (Forge v0.4.5 §5).

    An unleased proposal has zero authoritative write eligibility. It is only
    eligible for trusted-executor re-claim + verification if it does not touch
    lock.json or protected files, policy is not stopped/revoked, and base has
    no active non-expired lease held by another node.
    """
    clean(root, candidate)
    base = parent(root, candidate)
    paths = changed(root, base, candidate)
    if LOCK in paths or coordination.COORDINATION_REL in paths:
        return {"decision": "PROPOSAL_REJECTED", "reason": "LOCK_TAMPERED", "candidate_sha": candidate, "base_sha": base}
    if any(p in PROTECTED_FILES or p.startswith(PROTECTED) for p in paths):
        return {"decision": "PROPOSAL_REJECTED", "reason": "PROTECTED_FILE_TOUCHED", "candidate_sha": candidate, "base_sha": base}

    base_cfg = json.loads(at(root, base, ".agents/config.json"))
    policy = base_cfg.get("project_policy") or {}
    if policy.get("explicit_stop") or policy.get("authorization_revoked"):
        return {"decision": "PROPOSAL_REJECTED", "reason": "STOP_REVOKED", "candidate_sha": candidate, "base_sha": base}

    sp_base = resolve_goal_state_paths(root, ref=base)
    base_lock = _lock_view_from_raw(at(root, base, sp_base["lock_or_coord"]), unified=(sp_base["unified"] == "true"))
    if base_lock.get("status") == "locked":
        exp = str(base_lock.get("expire_at") or "")
        is_expired = True
        if exp:
            expiry = datetime.fromisoformat(exp.replace("Z", "+00:00"))
            is_expired = datetime.now(timezone.utc) >= expiry
        if not is_expired and base_lock.get("owner") != owner:
            return {
                "decision": "PROPOSAL_REJECTED",
                "reason": "ACTIVE_LEASE_CONFLICT",
                "active_owner": base_lock.get("owner"),
                "candidate_sha": candidate,
                "base_sha": base,
            }

    return {
        "decision": "PROPOSAL_ELIGIBLE",
        "requires_trusted_reclaim": True,
        "authoritative_write_granted": False,
        "candidate_sha": candidate,
        "base_sha": base,
        "owner": owner,
        "task_id": task_id,
        "changed_paths": sorted(paths),
    }


def apply_cas(
    root: Path,
    candidate: str,
    *,
    tx_action: str,
    remote: str = "origin",
    branch: str = "",
    push: bool = False,
    sealed_payload_path: Path | None = None,
    sealed_payload: dict | None = None,
) -> dict:
    """High-privilege trusted transaction executor.

    NEVER executes candidate code, candidate controller scripts, or verify_cmd.
    For `seal`, requires a verified `--sealed-payload` produced by the low-privilege
    `seal` job, validates it purely against Git objects, and atomically advances
    the remote integration branch via expected-head CAS + post-push readback.
    """
    require(tx_action in {"prepare", "seal"}, f"unsupported tx_action: {tx_action}")
    decision = ""
    if tx_action == "seal":
        valid_commit(root, candidate)
        cfg_pre = json.loads(at(root, candidate, ".agents/config.json"))
        pre_branch = branch or cfg_pre["integration_branch"]
        pre_rec = reconcile(root, remote=remote, branch=pre_branch, candidate=candidate)
        if pre_rec["revoked"]:
            raise ValueError("STOP_REVOKED: remote policy is stopped or revoked")
        if pre_rec["status"] == "APPLIED":
            return {
                "status": "ALREADY_APPLIED",
                "tx_action": tx_action,
                "remote": remote,
                "branch": pre_branch,
                "remote_head": pre_rec["remote_head"],
                "candidate_sha": candidate,
            }
        payload = sealed_payload
        if payload is None:
            require(
                sealed_payload_path is not None and sealed_payload_path.is_file(),
                "MISSING_SEALED_PAYLOAD: high-privilege apply-cas --tx-action seal requires "
                "--sealed-payload from the low-privilege seal job (never executes candidate verify_cmd)",
            )
            payload = json.loads(sealed_payload_path.read_text(encoding="utf-8"))
        held, lock, changes = _verify_sealed_payload(root, candidate, payload)
        target_branch = pre_branch
        expected_remote_head = held
        commit_parent = candidate
        commit_msg = f"chore: trusted-tx seal {lock.get('owner', '')} epoch {lock.get('fencing_token', '')}"
    else:
        # Pure trusted controller claim preparation (zero candidate code execution).
        tx = prepare(root, candidate, require_checkout=False)
        decision = tx.get("decision", "")
        target_branch = branch or tx["branch"]
        expected_remote_head = tx["base_sha"]
        commit_parent = tx["base_sha"]
        commit_msg = f"chore: trusted-tx prepare {tx.get('owner', '')} epoch {tx.get('lock', {}).get('fencing_token', '')}"
        changes = tx.get("changes") or []

    # Reconcile live remote first for idempotency & stale-head protection
    rec = reconcile(root, remote=remote, branch=target_branch, candidate=candidate if tx_action == "seal" else "")
    if rec["revoked"]:
        raise ValueError("STOP_REVOKED: remote policy is stopped or revoked")
    if rec["status"] == "APPLIED":
        return {
            "status": "ALREADY_APPLIED",
            "tx_action": tx_action,
            "remote": remote,
            "branch": target_branch,
            "remote_head": rec["remote_head"],
            "candidate_sha": candidate,
        }
    if rec["remote_head"] != expected_remote_head:
        raise ValueError(
            f"STALE_REMOTE_HEAD: remote {remote}/{target_branch} is at {rec['remote_head']}, expected {expected_remote_head}"
        )
    if not changes:
        return {
            "status": "NO_CHANGES",
            "tx_action": tx_action,
            "decision": decision,
            "remote": remote,
            "branch": target_branch,
            "remote_head": rec["remote_head"],
        }

    with tempfile.TemporaryDirectory(prefix="forge-trusted-tx-") as directory:
        checkout = Path(directory) / "repo"
        subprocess.run(["git", "clone", "--shared", "--no-checkout", str(root), str(checkout)],
                       check=True, stdout=subprocess.DEVNULL)
        remote_url = git(root, "remote", "get-url", remote)
        git(checkout, "remote", "set-url", "origin", remote_url)
        extra_headers = subprocess.run(
            ["git", "-C", str(root), "config", "--local", "--get-regexp", r"^http\..*\.extraheader$"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if extra_headers.returncode == 0 and extra_headers.stdout:
            for line in extra_headers.stdout.splitlines():
                if not line.strip():
                    continue
                parts = line.split(None, 1)
                if len(parts) == 2:
                    key, val = parts
                    set_res = subprocess.run(
                        ["git", "-C", str(checkout), "config", "--local", key, val],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                    )
                    require(set_res.returncode == 0, f"failed to propagate git config key {key}")
        git(checkout, "config", "user.name", "Forge Trusted Executor")
        git(checkout, "config", "user.email", "forge-trusted-executor@users.noreply.github.com")
        git(checkout, "checkout", "-B", target_branch, commit_parent)
        for ch in changes:
            fp = checkout / ch["path"]
            if ch.get("action") == "delete":
                if fp.exists() or fp.is_symlink():
                    fp.unlink()
                git(checkout, "rm", "-f", "--ignore-unmatch", ch["path"])
            else:
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(ch["content"], encoding="utf-8")
                git(checkout, "add", ch["path"])
        run(checkout, "check")
        git(checkout, "commit", "-m", commit_msg)
        new_sha = git(checkout, "rev-parse", "HEAD")
        pushed = False
        confirmed_head = ""
        if push:
            git(
                checkout,
                "push",
                f"--force-with-lease=refs/heads/{target_branch}:{expected_remote_head}",
                "origin",
                f"HEAD:refs/heads/{target_branch}",
            )
            pushed = True
            subprocess.run(
                ["git", "-C", str(checkout), "fetch", "--no-tags", "origin", f"refs/heads/{target_branch}"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            confirmed_head = _ref_sha(checkout, "FETCH_HEAD")
            require(confirmed_head == new_sha, f"post-push readback mismatch: {confirmed_head} != {new_sha}")

        return {
            "status": "APPLIED" if pushed else "READY_TO_PUSH",
            "tx_action": tx_action,
            "remote": remote,
            "branch": target_branch,
            "expected_remote_head": expected_remote_head,
            "new_sha": new_sha,
            "pushed": pushed,
            "confirmed_head": confirmed_head,
            "candidate_sha": candidate,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "verify", "seal", "apply-cas", "propose", "reconcile"])
    parser.add_argument("--candidate", default="")
    parser.add_argument("--tx-action", choices=["prepare", "seal"], default="seal")
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--branch", default="")
    parser.add_argument("--push", action="store_true")
    parser.add_argument("--owner", default="")
    parser.add_argument("--task-id", default="")
    parser.add_argument("--expected-epoch", type=int, default=None)
    parser.add_argument("--output-json", type=Path, default=None)
    parser.add_argument("--sealed-payload", type=Path, default=None)
    parser.add_argument("--repo-root", type=Path, default=None)
    args = parser.parse_args()
    if args.repo_root is None:
        script_root = Path(__file__).resolve().parents[3]
        root = (script_root if (script_root / ".git").exists() else Path.cwd()).resolve()
    else:
        root = args.repo_root.resolve()
    try:
        if args.action == "prepare":
            result = prepare(root, args.candidate)
        elif args.action == "verify":
            verify(root, args.candidate)
            result = {"candidate_sha": args.candidate, "verified": True}
        elif args.action == "seal":
            result = seal(root, args.candidate, output_json=args.output_json)
        elif args.action == "apply-cas":
            result = apply_cas(
                root,
                args.candidate,
                tx_action=args.tx_action,
                remote=args.remote,
                branch=args.branch,
                push=args.push,
                sealed_payload_path=args.sealed_payload,
            )
        elif args.action == "propose":
            result = propose(root, args.candidate, owner=args.owner, task_id=args.task_id)
        else:
            result = reconcile(
                root,
                remote=args.remote,
                branch=args.branch,
                expected_epoch=args.expected_epoch,
                candidate=args.candidate,
            )
        print(MARKER + json.dumps(result, ensure_ascii=True, separators=(",", ":")))
        return 0
    except (ValueError, KeyError, TypeError, OSError, StopIteration, subprocess.SubprocessError) as exc:
        print(f"[forge:connector] FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

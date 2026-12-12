#!/usr/bin/env python3
"""Run the existing Forge FSM and turn gates on exact Connector staging commits.

The runner has a real Git checkout. It never writes a remote ref or grants a
lease. The caller must publish the returned changes with non-force CAS.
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
import proto

REQUEST = ".agents/connector-request.json"
LOCK = ".agents/lock.json"
TASKS = ".agents/current/TASKS.yaml"
PROGRESS = ".agents/current/PROGRESS.jsonl"
MARKER = "FORGE_CONNECTOR_RESULT="
PROTECTED = (".agents/scripts/", ".agents/skills/", ".agents/adapters/", ".github/workflows/")
PROTECTED_FILES = {REQUEST, ".agents/config.json", ".agents/PROTOCOL.md",
                   ".agents/RELEASE-ACCEPTANCE.md", ".agents/TEMPLATES.md"}


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).rstrip("\n")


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


def clean(root: Path, candidate: str) -> None:
    require(bool(re.fullmatch(r"[0-9a-f]{40,64}", candidate)), "full candidate SHA required")
    require(git(root, "rev-parse", "HEAD") == candidate, "wrong checkout candidate")
    require(not git(root, "status", "--porcelain", "--untracked-files=normal"),
            "candidate checkout is dirty")


def parent(root: Path, commit: str) -> str:
    fields = git(root, "rev-list", "--parents", "-n", "1", commit).split()
    require(len(fields) == 2, "staging and claim commits must have one parent")
    return fields[1]


def run(root: Path, *args: str) -> None:
    subprocess.run([sys.executable, ".agents/scripts/proto.py", *args],
                   cwd=root, check=True)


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


def prepare(root: Path, candidate: str) -> dict:
    clean(root, candidate)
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
        plan = json.loads(subprocess.check_output(
            [sys.executable, ".agents/scripts/proto.py", "next", "--json",
             "--capabilities", cap_arg], cwd=checkout, text=True))
        result.update(plan=plan, decision=plan["decision"], changes=[])
        if plan["decision"] != "CLAIM":
            return result
        rc = subprocess.run([sys.executable, ".agents/scripts/proto.py", "lock",
                             "--owner", owner, "--capabilities", cap_arg], cwd=checkout).returncode
        require(rc in (0, 2), "FSM did not grant a claim")
        run(checkout, "check")
        paths = set(filter(None, git(checkout, "diff", "--name-only", "-z", "HEAD", "--").split("\0")))
        require(LOCK in paths and paths <= {LOCK, TASKS}, "unexpected claim changes")
        lock = json.loads((checkout / LOCK).read_text())
        if rc == 0:
            task = next(t for t in proto.parse_tasks_yaml((checkout / TASKS).read_text())["tasks"]
                        if t["id"] == lock["task_id"])
            if task["status"] == "IN_REVIEW":
                author = last_author(at(root, base, PROGRESS), task["id"])
                if not author or author == owner:
                    result["decision"] = "SKIP_INDEPENDENCE"
                    return result
        result.update(decision="CLAIM" if rc == 0 else "EXPIRED_RELEASE",
                      lock=lock, changes=[file_entry(checkout, p) for p in sorted(paths)])
        return result


def turn_context(root: Path, candidate: str) -> tuple[str, dict, dict]:
    clean(root, candidate)
    held = parent(root, candidate)
    lock = json.loads(at(root, held, LOCK))
    require(lock.get("status") == "locked" and lock.get("owner") and lock.get("task_id"),
            "candidate parent has no named lease")
    expiry = datetime.fromisoformat(lock["expire_at"].replace("Z", "+00:00"))
    require(datetime.now(timezone.utc) < expiry, "lease expired")
    base = lock.get("base_sha")
    require(base == parent(root, held), "lease base is not the claim parent")
    prior = json.loads(at(root, base, LOCK))
    require(lock.get("fencing_token") == prior.get("fencing_token", 0) + 1 and
            changed(root, base, held) <= {LOCK, TASKS}, "invalid claim transition")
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
    require(LOCK not in paths, "work candidate must retain the claimed lock")
    require(not any(p in PROTECTED_FILES or p.startswith(PROTECTED) for p in paths),
            "connector turn cannot change its own gate, config or workflow")
    old_tasks = proto.parse_tasks_yaml(at(root, held, TASKS))["tasks"]
    task = next((t for t in old_tasks if t["id"] == lock["task_id"]), None)
    require(task is not None, "claimed task missing")
    old_progress = at(root, held, PROGRESS)
    new_progress = at(root, candidate, PROGRESS)
    require(new_progress.startswith(old_progress), "progress must be append-only")
    events = entries(new_progress[len(old_progress):])
    require(any(e.get("node") == lock["owner"] and e.get("epoch") == lock["fencing_token"]
                and e.get("task_id") == lock["task_id"] and e.get("verify_exit") == 0
                for e in events), "missing current-turn progress record")
    if task["status"] == "IN_REVIEW":
        author = last_author(old_progress, task["id"])
        require(bool(author and author != lock["owner"]), "review requires a different implementing node")
    return held, lock, task


def verify(root: Path, candidate: str) -> None:
    _, lock, _ = turn_context(root, candidate)
    run(root, "check")
    # Connector staging candidates do not execute verify_cmd on the unprivileged worker;
    # trusted CI runs verify_cmd and generates the candidate-bound receipt in `seal`.
    vdiff_errs = proto.verify_diff(
        root,
        base_ref=lock["base_sha"],
        task_id=lock["task_id"],
        strict_scope=True,
        require_verify_proof=False,
    )
    if vdiff_errs:
        for err in vdiff_errs:
            print(f"  - {err}", file=sys.stderr)
        raise subprocess.CalledProcessError(1, [sys.executable, ".agents/scripts/proto.py", "verify-diff"])
    subprocess.run([sys.executable, ".agents/scripts/hygiene_check.py"], cwd=root, check=True)
    clean(root, candidate)


def seal(root: Path, candidate: str) -> dict:
    held, lock, task = turn_context(root, candidate)
    command = task.get("verify_cmd")
    require(isinstance(command, str) and bool(command.strip()), "task has no verify_cmd")
    cand_tasks = proto.parse_tasks_yaml(at(root, candidate, TASKS))["tasks"]
    cand_task = next((t for t in cand_tasks if t["id"] == lock["task_id"]), None)
    require(cand_task is not None and str(cand_task.get("verify_cmd") or "").strip() == command.strip(),
            "connector turn cannot alter claimed task verify_cmd")
    verify(root, candidate)
    # Execute claimed task's exact verify_cmd via proto.py run-verify to emit candidate-bound receipt.
    run(root, "run-verify", "--task-id", lock["task_id"])
    receipt_rel = f".agents/current/evidence/verify-{lock['task_id']}.json"
    receipt_path = root / receipt_rel
    require(receipt_path.is_file(), "run-verify did not produce verification receipt")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["execution_source"] = "ci.trusted"
    receipt["receipt_sha256"] = proto.compute_verify_receipt_digest(receipt)
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    run(root, "unlock")
    run(root, "check")
    modified = set(filter(None, git(root, "diff", "--name-only", "HEAD", "--").splitlines()))
    untracked = set(filter(None, git(root, "ls-files", "--others", "--exclude-standard").splitlines()))
    changed_after = modified | untracked
    require(LOCK in changed_after and receipt_rel in changed_after and changed_after <= {LOCK, receipt_rel},
            f"unlock changed unexpected files: {sorted(changed_after)}")
    return {"candidate_sha": candidate, "held_sha": held,
            "owner": lock["owner"], "epoch": lock["fencing_token"],
            "expire_at": lock["expire_at"],
            "changes": [file_entry(root, LOCK), file_entry(root, receipt_rel)]}




def _ref_sha(root: Path, ref: str) -> str:
    p = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", ref], capture_output=True, text=True)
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
    cfg = json.loads((root / ".agents/config.json").read_text(encoding="utf-8"))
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
    lock = json.loads(at(root, remote_head, LOCK))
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
    if LOCK in paths:
        return {"decision": "PROPOSAL_REJECTED", "reason": "LOCK_TAMPERED", "candidate_sha": candidate, "base_sha": base}
    if any(p in PROTECTED_FILES or p.startswith(PROTECTED) for p in paths):
        return {"decision": "PROPOSAL_REJECTED", "reason": "PROTECTED_FILE_TOUCHED", "candidate_sha": candidate, "base_sha": base}

    base_cfg = json.loads(at(root, base, ".agents/config.json"))
    policy = base_cfg.get("project_policy") or {}
    if policy.get("explicit_stop") or policy.get("authorization_revoked"):
        return {"decision": "PROPOSAL_REJECTED", "reason": "STOP_REVOKED", "candidate_sha": candidate, "base_sha": base}

    base_lock = json.loads(at(root, base, LOCK))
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
) -> dict:
    """Trusted transaction executor: verify/seal candidate and atomically advance remote ref via expected-head CAS."""
    require(tx_action in {"prepare", "seal"}, f"unsupported tx_action: {tx_action}")
    if tx_action == "seal":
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
    if tx_action == "prepare":
        tx = prepare(root, candidate)
        target_branch = branch or tx["branch"]
        expected_remote_head = tx["base_sha"]
        commit_parent = tx["base_sha"]
        commit_msg = f"chore: trusted-tx prepare {tx.get('owner', '')} epoch {tx.get('lock', {}).get('fencing_token', '')}"
        changes = tx.get("changes") or []
    else:
        tx = seal(root, candidate)
        cfg = json.loads(at(root, candidate, ".agents/config.json"))
        target_branch = branch or cfg["integration_branch"]
        expected_remote_head = tx["held_sha"]
        commit_parent = candidate
        commit_msg = f"chore: trusted-tx seal {tx.get('owner', '')} epoch {tx.get('epoch', '')}"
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
            "decision": tx.get("decision", ""),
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
        git(checkout, "config", "user.name", "Forge Trusted Executor")
        git(checkout, "config", "user.email", "forge-trusted-executor@users.noreply.github.com")
        git(checkout, "checkout", "-B", target_branch, commit_parent)
        for ch in changes:
            fp = checkout / ch["path"]
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(ch["content"], encoding="utf-8")
            git(checkout, "add", ch["path"])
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
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args()
    root = args.repo_root.resolve()
    try:
        if args.action == "prepare":
            result = prepare(root, args.candidate)
        elif args.action == "verify":
            verify(root, args.candidate)
            result = {"candidate_sha": args.candidate, "verified": True}
        elif args.action == "seal":
            result = seal(root, args.candidate)
        elif args.action == "apply-cas":
            result = apply_cas(
                root,
                args.candidate,
                tx_action=args.tx_action,
                remote=args.remote,
                branch=args.branch,
                push=args.push,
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

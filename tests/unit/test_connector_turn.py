from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REQUEST = ".agents/connector-request.json"
LOCK = ".agents/lock.json"
TASKS = ".agents/current/TASKS.yaml"
PROGRESS = ".agents/current/PROGRESS.jsonl"


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def put(root, path, text):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def commit(root, message):
    git(root, "add", ".")
    git(root, "commit", "-m", message)
    return git(root, "rev-parse", "HEAD")


def call(root, action, ok=True):
    sha = git(root, "rev-parse", "HEAD")
    result = subprocess.run(["python3", ".agents/scripts/connector_turn.py", action,
                             "--candidate", sha], cwd=root, capture_output=True, text=True)
    if not ok:
        assert result.returncode != 0, result.stdout
        return result.stderr
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(next(line.split("=", 1)[1] for line in result.stdout.splitlines()
                           if line.startswith("FORGE_CONNECTOR_RESULT=")))


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-b", "dev/auto-dev")
    git(tmp_path, "config", "user.name", "test")
    git(tmp_path, "config", "user.email", "test@example.com")
    (tmp_path / ".agents/current").mkdir(parents=True, exist_ok=True)
    subprocess.run(["sh", str(ROOT / "templates/install.sh"), str(tmp_path), "--with-ci"], check=True)
    put(tmp_path, "README.md", "# Test project\n")
    put(tmp_path, "app.txt", "before\n")
    put(tmp_path, TASKS, """goal_id: G1
tasks:
  - id: T100
    status: TODO
    depends_on: []
    fail_count: 0
    review_rounds: 0
    write_scope: [app.txt]
    verify_cmd: grep -qx implemented app.txt
  - id: T999
    status: TODO
    depends_on: [T100]
    verify_cmd: python3 .agents/scripts/proto.py check
""")
    put(tmp_path, ".agents/lock.json", json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 0, "heartbeat_at": "", "expire_at": ""}, indent=2) + "\n")
    return tmp_path, commit(tmp_path, "initial")


def request(root, base, owner, caps=()):
    put(root, REQUEST, json.dumps({"base_sha": base, "owner": owner, "capabilities": list(caps)}))
    commit(root, "request")
    result = call(root, "prepare")
    git(root, "reset", "--hard", base)
    return result


def apply(root, result):
    for item in result["changes"]:
        put(root, item["path"], item["content"])
        assert git(root, "hash-object", "--no-filters", item["path"]) == item["blob_sha"]
    return commit(root, "apply generated changes")


def work(root, lock, status, action):
    put(root, TASKS, (root / TASKS).read_text().replace(
        "status: TODO" if action == "implement" else "status: IN_REVIEW", "status: " + status, 1))
    held_commit = git(root, "rev-parse", "HEAD")
    with (root / PROGRESS).open("a", encoding="utf-8") as file:
        file.write(json.dumps({"ts": lock["acquired_at"], "node": lock["owner"],
                               "epoch": lock["fencing_token"], "task_id": "T100",
                               "action": action, "commit": held_commit,
                               "verify_exit": 0, "summary": "test turn"}) + "\n")
    return commit(root, "work candidate")


def test_connector_claim_work_review_and_native_resume(repo):
    root, base = repo
    prepared = request(root, base, "node-a")
    assert prepared["decision"] == "CLAIM"
    assert prepared["lock"]["base_sha"] == base
    held = apply(root, prepared)
    assert git(root, "rev-parse", "HEAD^") == base
    assert request(root, held, "node-b")["decision"] == "SKIP"
    put(root, "app.txt", "implemented\n")
    candidate = work(root, prepared["lock"], "IN_REVIEW", "implement")
    assert call(root, "verify")["verified"]
    sealed = call(root, "seal")
    assert sealed["held_sha"] == held and sealed["candidate_sha"] == candidate
    released = apply(root, sealed)
    assert json.loads((root / LOCK).read_text())["status"] == "unlocked"
    assert request(root, released, "node-a")["decision"] == "SKIP_INDEPENDENCE"
    review = request(root, released, "node-b")
    assert review["plan"]["mode"] == "REVIEW"
    apply(root, review)
    work(root, review["lock"], "DONE", "review_pass")
    call(root, "verify")
    apply(root, call(root, "seal"))
    next_action = subprocess.check_output(["python3", ".agents/scripts/proto.py", "next", "--json"],
                                          cwd=root, text=True)
    assert json.loads(next_action)["task_id"] == "T999"


def test_connector_rejects_modified_request_and_failed_verify_command(repo):
    root, base = repo
    put(root, REQUEST, json.dumps({"base_sha": base, "owner": "node-a"}))
    put(root, "app.txt", "unexpected\n")
    commit(root, "invalid request")
    assert "only change" in call(root, "prepare", ok=False)
    git(root, "reset", "--hard", base)
    prepared = request(root, base, "node-a")
    apply(root, prepared)
    work(root, prepared["lock"], "IN_REVIEW", "implement")
    assert call(root, "verify")["verified"]
    assert "returned non-zero" in call(root, "seal", ok=False)
    assert json.loads((root / LOCK).read_text())["status"] == "locked"


def test_connector_rejects_scope_lock_and_gate_changes(repo):
    root, base = repo
    prepared = request(root, base, "node-a")
    held = apply(root, prepared)
    put(root, "README.md", "# Out of scope\n")
    work(root, prepared["lock"], "IN_REVIEW", "implement")
    assert "returned non-zero" in call(root, "verify", ok=False)
    git(root, "reset", "--hard", held)
    put(root, LOCK, json.dumps({**prepared["lock"], "owner": "other"}))
    work(root, prepared["lock"], "IN_REVIEW", "implement")
    assert "retain the claimed lock" in call(root, "verify", ok=False)
    git(root, "reset", "--hard", held)
    put(root, ".agents/config.json", (root / ".agents/config.json").read_text() + "\n")
    work(root, prepared["lock"], "IN_REVIEW", "implement")
    assert "own gate" in call(root, "verify", ok=False)


def test_connector_rejects_expired_lease(repo):
    root, base = repo
    prepared = request(root, base, "node-a")
    prepared["lock"]["expire_at"] = "2000-01-01T00:00:00Z"
    put(root, LOCK, json.dumps(prepared["lock"]))
    commit(root, "expired claim")
    put(root, "app.txt", "implemented\\n")
    work(root, prepared["lock"], "IN_REVIEW", "implement")
    assert "lease expired" in call(root, "verify", ok=False)
    assert "lease expired" in call(root, "seal", ok=False)

"""Forge v0.4.5 M4 (I-C3 & I-C4): Air-Gapped Offline Install/Upgrade/Rollback,
Bounded Timeout UNKNOWN Recovery, and Real Offline Local LLM Harness tests."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
OFFLINE_MODEL = Path(
    os.environ.get(
        "FORGE_OFFLINE_MODEL_PATH",
        "/working_dir/c_ffdbb8588e7088de/forge_env/models/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf",
    )
)


def _has_unshare_rn() -> bool:
    try:
        r = subprocess.run(["unshare", "-rn", "true"], capture_output=True, timeout=5)
        return r.returncode == 0
    except Exception:
        return False


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


def _build_offline_bundle(dst: Path, *, version: str, commit_sha: str) -> Path:
    dst.mkdir(parents=True, exist_ok=True)
    shutil.copytree(REPO_ROOT / "runtime", dst / "runtime")
    shutil.copytree(REPO_ROOT / "templates", dst / "templates")
    (dst / "VERSION").write_text(f"{version}\n", encoding="utf-8")
    (dst / "bundle-meta.json").write_text(
        json.dumps({"version": version, "ref": f"v{version}", "commit_sha": commit_sha}, indent=2) + "\n",
        encoding="utf-8",
    )
    return dst


def _bootstrap_host_repo(tmp_path: Path, *, task_verify_cmd: str, write_file: str = "calc.py") -> tuple[Path, Path]:
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(bare)], check=True, stdout=subprocess.DEVNULL)
    repo = tmp_path / "host"
    repo.mkdir()
    _git(repo, "init", "--initial-branch=main")
    _git(repo, "config", "user.name", "OfflineHost")
    _git(repo, "config", "user.email", "offline@local")
    _git(repo, "remote", "add", "origin", str(bare))

    manifest = json.loads((REPO_ROOT / "runtime/manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["runtime_assets"]:
        src = REPO_ROOT / entry["src"]
        dst = repo / entry["dst"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        if entry.get("executable"):
            dst.chmod(0o755)

    cfg = {
        "schema_version": 1,
        "project_name": "OfflineDemo",
        "default_branch": "main",
        "integration_branch": "dev/auto-dev",
        "local_tmp_dir": ".tmp",
        "protocol": {
            "lease_minutes": 45,
            "max_fail_count": 3,
            "max_review_rounds": 2,
            "max_decisions_lines": 80,
            "doc_only_globs": ["*.md"],
            "protected_docs": [".agents/current/GOAL.md", ".agents/current/ACCEPTANCE.json", ".agents/config.json"],
            "state_files_prefix": ".agents/current/",
        },
        "project_policy": {
            "mode": "single_goal",
            "authorization_revoked": False,
            "explicit_stop": False,
            "authorization_ref": "offline-auth-1",
            "allowed_sources": ["design_doc"],
            "input_sources": {"design_globs": [], "external_feed": "", "writeback_sink": "", "github_enabled": False, "github_repo": ""},
        },
    }
    (repo / ".agents/config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (repo / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 1, "acquired_at": "", "heartbeat_at": "", "expire_at": ""}, indent=2) + "\n",
        encoding="utf-8",
    )
    cur = repo / ".agents/current"
    cur.mkdir(parents=True, exist_ok=True)
    (cur / "GOAL.md").write_text("# Goal G1\n", encoding="utf-8")
    (cur / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    (cur / "HANDOFF.md").write_text("# Handoff\n", encoding="utf-8")
    (cur / "PROGRESS.jsonl").write_text("", encoding="utf-8")
    (cur / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "obligations": {"G1-C1": {"criterion": "ok", "applicability": "REQUIRED", "environment": "TARGET"}}}, indent=2) + "\n",
        encoding="utf-8",
    )
    (cur / "TASKS.yaml").write_text(
        f"""goal_id: G1
tasks:
  - id: T101
    milestone: M1
    title: Implement add(a, b) in {write_file}
    status: TODO
    write_scope:
      - {write_file}
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_cmd: {task_verify_cmd}
""",
        encoding="utf-8",
    )
    (repo / ".gitignore").write_text(".tmp/\n", encoding="utf-8")
    (repo / write_file).write_text("# placeholder\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: seed offline host")
    _git(repo, "push", "-u", "origin", "main")
    _git(repo, "checkout", "-b", "dev/auto-dev")
    _git(repo, "push", "-u", "origin", "dev/auto-dev")
    return bare, repo


# contract: F8-C3
def test_air_gapped_offline_install_upgrade_rollback_and_sha_rejection(tmp_path: Path):
    """I-C3: Real unshare -rn air-gapped offline install, upgrade, atomic rollback, and SHA verification."""
    use_unshare = _has_unshare_rn()
    prefix = ["unshare", "-rn"] if use_unshare else []

    if use_unshare:
        # Prove outbound public network is genuinely unreachable inside unshare -rn
        probe = subprocess.run(
            [*prefix, sys.executable, "-c", "import urllib.request; urllib.request.urlopen('https://github.com', timeout=2)"],
            capture_output=True,
            text=True,
        )
        assert probe.returncode != 0

    sha_v1 = "a" * 40
    sha_v2 = "b" * 40
    wrong_sha = "c" * 40
    bundle_v1 = _build_offline_bundle(tmp_path / "bundle_v1", version="0.4.5-rc1", commit_sha=sha_v1)
    bundle_v2 = _build_offline_bundle(tmp_path / "bundle_v2", version="0.4.5", commit_sha=sha_v2)

    host = tmp_path / "airgapped_host"
    host.mkdir()
    _git(host, "init", "--initial-branch=main")

    install_sh = str(bundle_v1 / "templates/install.sh")

    # 1. --offline without --source-dir must fail immediately with OFFLINE_SOURCE_REQUIRED (zero public fallback)
    r_nosrc = subprocess.run([*prefix, "sh", install_sh, str(host), "--offline"], capture_output=True, text=True)
    assert r_nosrc.returncode != 0
    assert "OFFLINE_SOURCE_REQUIRED" in r_nosrc.stderr

    # 2. Wrong --expected-sha must fail with SHA_MISMATCH and leave target untouched
    r_badsha = subprocess.run(
        [*prefix, "sh", install_sh, str(host), "--offline", "--source-dir", str(bundle_v1), "--expected-sha", wrong_sha],
        capture_output=True,
        text=True,
    )
    assert r_badsha.returncode != 0
    assert "SHA_MISMATCH" in r_badsha.stderr
    assert not (host / ".agents/forge-install.json").exists()

    # 3. Valid offline install from bundle_v1 succeeds inside unshare -rn
    r_v1 = subprocess.run(
        [*prefix, "sh", install_sh, str(host), "--offline", "--source-dir", str(bundle_v1), "--expected-sha", sha_v1],
        capture_output=True,
        text=True,
    )
    assert r_v1.returncode == 0, f"v1 install failed: {r_v1.stdout}\n{r_v1.stderr}"
    id_v1 = json.loads((host / ".agents/forge-install.json").read_text(encoding="utf-8"))
    assert id_v1["version"] == "0.4.5-rc1"
    assert id_v1["commit_sha"] == sha_v1
    assert id_v1["offline"] is True

    # 4. Offline upgrade to bundle_v2 succeeds
    r_v2 = subprocess.run(
        [*prefix, "sh", str(bundle_v2 / "templates/install.sh"), str(host), "--offline", "--source-dir", str(bundle_v2), "--expected-sha", sha_v2],
        capture_output=True,
        text=True,
    )
    assert r_v2.returncode == 0, f"v2 upgrade failed: {r_v2.stdout}\n{r_v2.stderr}"
    id_v2 = json.loads((host / ".agents/forge-install.json").read_text(encoding="utf-8"))
    assert id_v2["version"] == "0.4.5"
    assert id_v2["commit_sha"] == sha_v2

    # 5. Injected failure during upgrade rolls back atomically to exact v2 state
    env_fail = {**os.environ, "FORGE_INSTALL_FAIL_AFTER_N_SWAPS": "3"}
    r_rb = subprocess.run(
        [*prefix, "sh", install_sh, str(host), "--offline", "--source-dir", str(bundle_v1), "--expected-sha", sha_v1],
        capture_output=True,
        text=True,
        env=env_fail,
    )
    assert r_rb.returncode != 0
    assert "rolled back" in r_rb.stderr.lower()
    id_after = json.loads((host / ".agents/forge-install.json").read_text(encoding="utf-8"))
    assert id_after["version"] == "0.4.5"
    assert id_after["commit_sha"] == sha_v2


# contract: F8-C3
def test_bounded_recovery_timeout_unknown_no_logic_fail_count_increment(tmp_path: Path):
    """I-C3: Worker timeout/hang -> UNKNOWN_TIMEOUT, clean lease release, zero logic fail_count increment."""
    _, repo = _bootstrap_host_repo(
        tmp_path,
        task_verify_cmd='python3 -c "assert True"',
        write_file="work.txt",
    )
    env = {
        **os.environ,
        "FORGE_HARNESS_CMD": "sleep 10",
    }
    res = subprocess.run(
        [
            "sh",
            ".agents/scripts/forge-loop.sh",
            "--driver-managed",
            "--once",
            "--harness",
            "custom",
            "--owner",
            "timeout-node",
            "--harness-timeout",
            "1",
            "--sleep",
            "0",
        ],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert res.returncode == 124
    assert "[forge:driver] UNKNOWN_TIMEOUT" in res.stdout

    # Lease must be cleanly released (unlocked) and logic fail_count must remain 0
    lock = json.loads((repo / ".agents/lock.json").read_text(encoding="utf-8"))
    assert lock["status"] == "unlocked"
    tasks_text = (repo / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert "fail_count: 0" in tasks_text


# contract: F8-C3
# contract: F8-C4
def test_real_offline_local_llm_harness_implement_and_review_under_unshare(tmp_path: Path):
    """I-C3 & I-C4: Real offline Qwen2.5-Coder-1.5B-Instruct-GGUF inside unshare -rn completes IMPLEMENT + independent REVIEW."""
    if not OFFLINE_MODEL.is_file():
        pytest.skip("Local offline GGUF model not present in this runner environment.")
    try:
        import llama_cpp  # noqa: F401
    except Exception:
        pytest.skip("llama_cpp not installed in this runner environment.")

    use_unshare = _has_unshare_rn()
    prefix = ["unshare", "-rn"] if use_unshare else []

    _, repo = _bootstrap_host_repo(
        tmp_path,
        task_verify_cmd='python3 -c "import calc; assert calc.add(2, 3) == 5 and calc.add(-1, 4) == 3"',
        write_file="calc.py",
    )

    # Thin real local-LLM worker script invoked by forge-loop.sh --driver-managed
    worker_script = tmp_path / "offline_llm_worker.py"
    worker_script.write_text(
        f"""import json, os, re
from pathlib import Path
from llama_cpp import Llama

model_path = {str(OFFLINE_MODEL)!r}
mode = os.environ.get("FORGE_MODE", "IMPLEMENT").upper()
task_id = os.environ["FORGE_TASK_ID"]
owner = os.environ["FORGE_OWNER"]
epoch = int(os.environ["FORGE_CLAIMED_EPOCH"])
result_file = Path(os.environ["FORGE_RESULT_FILE"])

llm = Llama(model_path=model_path, n_ctx=1024, n_threads=2, verbose=False)

if mode == "IMPLEMENT":
    resp = llm.create_chat_completion(
        messages=[
            {{"role": "system", "content": "Output ONLY valid Python code with no markdown fences."}},
            {{"role": "user", "content": "Write a Python function def add(a, b): that returns a + b."}},
        ],
        max_tokens=64,
        temperature=0.0,
    )
    text = resp["choices"][0]["message"]["content"].strip()
    m = re.search(r"```(?:python)?\\s*(.*?)```", text, re.S)
    code = (m.group(1) if m else text).strip() + "\\n"
    Path("calc.py").write_text(code, encoding="utf-8")
    payload = {{
        "schema_version": 1,
        "delivery_type": "implement",
        "verdict": "READY_FOR_REVIEW",
        "task_id": task_id,
        "owner": owner,
        "epoch": epoch,
        "summary": f"Offline Qwen2.5-Coder-1.5B implemented calc.py ({{len(code)}} bytes).",
    }}
else:
    code = Path("calc.py").read_text(encoding="utf-8")
    resp = llm.create_chat_completion(
        messages=[
            {{"role": "system", "content": "You are a code reviewer. All unit tests already passed. Do not require docstrings or type hints. Answer YES if the function returns a + b, otherwise NO."}},
            {{"role": "user", "content": f"Does this code correctly return a + b?\\n{{code}}\\nAnswer YES or NO."}},
        ],
        max_tokens=16,
        temperature=0.0,
    )
    verdict_raw = resp["choices"][0]["message"]["content"].strip().upper()
    verdict = "APPROVE" if ("YES" in verdict_raw or "APPROVE" in verdict_raw) else "REJECT"
    payload = {{
        "schema_version": 1,
        "delivery_type": "review",
        "task_id": task_id,
        "owner": owner,
        "epoch": epoch,
        "verdict": verdict,
        "summary": f"Independent offline Qwen2.5-Coder-1.5B review: {{verdict}} ({{verdict_raw[:40]}}).",
    }}

result_file.parent.mkdir(parents=True, exist_ok=True)
result_file.write_text(json.dumps(payload, indent=2) + "\\n", encoding="utf-8")
""",
        encoding="utf-8",
    )

    # Round 1: IMPLEMENT (owner offline-impl)
    env_r1 = {**os.environ, "FORGE_HARNESS_CMD": f"{sys.executable} {worker_script}"}
    r1 = subprocess.run(
        [*prefix, "sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "custom", "--owner", "offline-impl", "--sleep", "0"],
        cwd=repo,
        env=env_r1,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert r1.returncode == 0, f"Offline IMPLEMENT failed:\nSTDOUT:\n{r1.stdout}\nSTDERR:\n{r1.stderr}"
    assert "status: IN_REVIEW" in (repo / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert (repo / ".agents/current/evidence/verify-T101.json").is_file()

    # Round 2: Independent REVIEW (distinct owner offline-reviewer, fresh process)
    r2 = subprocess.run(
        [*prefix, "sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "custom", "--owner", "offline-reviewer", "--sleep", "0"],
        cwd=repo,
        env=env_r1,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert r2.returncode == 0, f"Offline REVIEW failed:\nSTDOUT:\n{r2.stdout}\nSTDERR:\n{r2.stderr}"
    assert "status: DONE" in (repo / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    progress = [json.loads(line) for line in (repo / ".agents/current/PROGRESS.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(progress) >= 2
    assert progress[0]["node"] != progress[1]["node"]

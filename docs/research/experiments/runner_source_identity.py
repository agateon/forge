"""Isolated research only: does release SHA verification bind installed source bytes?"""
import hashlib
import json
import os
import pathlib
import platform
import subprocess
import tempfile

ROOT = pathlib.Path.cwd()
BASELINE = "e5c44e34a1c134b7e803843da16aa299fea37198"

def run(*args, cwd=ROOT):
    p = subprocess.run(args, cwd=cwd, text=True, capture_output=True, timeout=45)
    return {"exit": p.returncode, "stdout": p.stdout[-1800:], "stderr": p.stderr[-1800:]}

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

report = {"scope": "isolated research, not release acceptance", "baseline": BASELINE,
          "runner": {"os": platform.platform(), "python": platform.python_version(),
                     "run_id": os.getenv("GITHUB_RUN_ID"), "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
                     "experiment_sha": os.getenv("GITHUB_SHA")}, "cases": {}}
try:
    with tempfile.TemporaryDirectory(prefix="forge-runner-probe-") as tmp:
        tmp = pathlib.Path(tmp)
        source = tmp / "source"
        assert run("git", "clone", "--quiet", "--no-checkout", str(ROOT), str(source))["exit"] == 0
        assert run("git", "checkout", "--quiet", "--detach", BASELINE, cwd=source)["exit"] == 0
        report["source_head"] = run("git", "rev-parse", "HEAD", cwd=source)["stdout"].strip()
        asset = source / "runtime/TEMPLATES.md"
        original = digest(asset)
        for label in ("clean", "changed_source_same_head"):
            target = tmp / label
            target.mkdir()
            assert run("git", "init", "-q", cwd=target)["exit"] == 0
            if label != "clean":
                asset.write_text(asset.read_text(encoding="utf-8") + "\n<!-- benign isolated experiment marker -->\n", encoding="utf-8")
            result = run("sh", str(source / "templates/install.sh"), str(target), "--offline", "--source-dir", str(source), "--expected-sha", BASELINE)
            installed = target / ".agents/TEMPLATES.md"
            report["cases"][label] = {"install_exit": result["exit"], "source_sha256": digest(asset),
                "original_sha256": original, "installed_sha256": digest(installed) if installed.is_file() else None,
                "source_git_status": run("git", "status", "--porcelain", cwd=source)["stdout"].strip(),
                "output": result}
        report["observation"] = ("DIRTY_SOURCE_ACCEPTED" if report["cases"]["changed_source_same_head"]["install_exit"] == 0
                                 else "DIRTY_SOURCE_REJECTED")
except Exception as exc:
    report["observation"] = "EXPERIMENT_BLOCKED"
    report["error"] = repr(exc)
finally:
    pathlib.Path("experiment-evidence.json").write_text(json.dumps(report, indent=2) + "\n")
    print("FORGE_EXPERIMENT_EVIDENCE=" + json.dumps(report))

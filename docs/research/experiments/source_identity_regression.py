"""Research-only regression discriminability: clean release vs modified source.
No production changes. Experimental mitigation is exact-byte checking of ONE
manifest asset against the trusted Git object, not a full installer fix.
"""
import hashlib
import json
import os
import pathlib
import subprocess
import tempfile

ROOT = pathlib.Path.cwd()
BASE = "e5c44e34a1c134b7e803843da16aa299fea37198"
ASSET = "runtime/TEMPLATES.md"
report = {"baseline": BASE, "experiment_sha": os.getenv("GITHUB_SHA"),
          "run_id": os.getenv("GITHUB_RUN_ID"), "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
          "scope": "single asset experimental identity control, not production fix", "cases": []}

def cmd(*args, cwd=ROOT):
    return subprocess.run(args, cwd=cwd, capture_output=True, timeout=45)

def sha(data):
    return hashlib.sha256(data).hexdigest()

try:
    expected = cmd("git", "show", BASE + ":" + ASSET)
    assert expected.returncode == 0
    report["expected_digest"] = sha(expected.stdout)
    with tempfile.TemporaryDirectory(prefix="forge-regression-") as tmp:
        tmp = pathlib.Path(tmp)
        src = tmp / "source"
        assert cmd("git", "clone", "--quiet", "--no-checkout", str(ROOT), str(src)).returncode == 0
        assert cmd("git", "checkout", "--quiet", "--detach", BASE, cwd=src).returncode == 0
        for variant in ("unchanged", "changed"):
            p = src / ASSET
            if variant == "changed":
                p.write_bytes(expected.stdout + b"\n<!-- isolated regression marker -->\n")
            for path in ("existing_installer", "experimental_byte_gate"):
                target = tmp / (variant + "-" + path)
                target.mkdir()
                assert cmd("git", "init", "-q", cwd=target).returncode == 0
                if path == "experimental_byte_gate" and sha(p.read_bytes()) != report["expected_digest"]:
                    status, code = "SOURCE_IDENTITY_REJECTED", None
                else:
                    result = cmd("sh", str(src / "templates/install.sh"), str(target), "--offline",
                                 "--source-dir", str(src), "--expected-sha", BASE)
                    status, code = "INSTALL_ATTEMPTED", result.returncode
                installed = target / ".agents/TEMPLATES.md"
                actual = sha(installed.read_bytes()) if installed.is_file() else None
                # Independent oracle: clean must install exact content; changed must not install.
                passes = (code == 0 and actual == report["expected_digest"]) if variant == "unchanged" else (actual is None and (code != 0 or status == "SOURCE_IDENTITY_REJECTED"))
                report["cases"].append({"source": variant, "path": path, "status": status,
                    "install_exit": code, "installed_digest": actual, "oracle_pass": passes})
    wanted = [True, True, False, True]
    report["discriminability_observed"] = [c["oracle_pass"] for c in report["cases"]] == wanted
except Exception as e:
    report["error"] = repr(e)
    report["discriminability_observed"] = False
finally:
    pathlib.Path("regression-evidence.json").write_text(json.dumps(report, indent=2) + "\n")
    print("FORGE_REGRESSION_EVIDENCE=" + json.dumps(report))
if not report["discriminability_observed"]:
    raise SystemExit(1)

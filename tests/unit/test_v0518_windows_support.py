# contract: V518-C1
"""Unit tests for Goal V518 native Windows support — V518-C1 (LF & UTF-8 hygiene)."""

from __future__ import annotations

import ast
import importlib.util
import pathlib
import subprocess
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
FORGE_LIB = RUNTIME_SCRIPTS / "forge_lib"

if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

from forge_lib import auto_exec, coordination_digest, guard_ops  # noqa: E402

REQUIRED_LF_PATTERNS = (
    "*.sh",
    "*.py",
    "*.yaml",
    "*.yml",
    "*.jsonl",
    ".gitattributes",
    ".gitignore",
)

SUBPROCESS_TEXT_FUNCS = {
    "subprocess.run",
    "subprocess.Popen",
    "subprocess.check_output",
    "subprocess.check_call",
    "subprocess.call",
}


def _git(cwd: pathlib.Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return proc.stdout


def test_v0518_c1_gitattributes_enforce_lf() -> None:
    """Both .gitattributes and templates/.gitattributes enforce eol=lf on required patterns."""
    for rel in (".gitattributes", "templates/.gitattributes"):
        path = REPO_ROOT / rel
        assert path.is_file(), f"missing {rel}"
        content = path.read_text(encoding="utf-8")
        assert "contract: V518-C1" in content
        assert "eol=lf" in content
        lines = [line.strip() for line in content.splitlines() if line.strip() and not line.strip().startswith("#")]
        for pattern in REQUIRED_LF_PATTERNS:
            matched = [line for line in lines if line.startswith(pattern + " ") and "eol=lf" in line]
            assert matched, f"{rel} missing eol=lf rule for {pattern}"


def test_v0518_c1_normalize_lf_helpers() -> None:
    """LF normalization converts CRLF/CR to LF while preserving binary payloads."""
    assert coordination_digest.normalize_lf_bytes(b"a\r\nb\rc\n") == b"a\nb\nc\n"
    assert coordination_digest.normalize_lf_text("a\r\nb\rc\n") == "a\nb\nc\n"
    # Binary payloads with NUL bytes or binary extensions must not be altered.
    raw_bin = b"\x89PNG\r\n\x1a\n\x00\r\n"
    assert coordination_digest.normalize_lf_bytes(raw_bin, path="img.png") == raw_bin
    assert coordination_digest.normalize_lf_bytes(b"abc\r\n\x00def", path="data.txt") == b"abc\r\n\x00def"
    assert coordination_digest.normalize_lf_bytes(b"abc\r\ndef", path="archive.zip") == b"abc\r\ndef"


def test_v0518_c1_product_tree_digest_crlf_lf_invariant(tmp_path: pathlib.Path) -> None:
    """compute_product_tree_digest produces identical hashes for LF commit and CRLF worktree."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test User")
    _git(tmp_path, "config", "core.autocrlf", "false")

    sample = tmp_path / "app.py"
    sample.write_bytes(b"print('hello')\nprint('world')\n")
    _git(tmp_path, "add", "app.py")
    _git(tmp_path, "commit", "-m", "initial")

    ref_digest = auto_exec.compute_product_tree_digest(tmp_path, ref="HEAD")
    lf_wt_digest = auto_exec.compute_product_tree_digest(tmp_path)
    assert ref_digest == lf_wt_digest

    # Rewrite the working-tree copy with CRLF endings (simulating Windows autocrlf checkout).
    sample.write_bytes(b"print('hello')\r\nprint('world')\r\n")
    crlf_wt_digest = auto_exec.compute_product_tree_digest(tmp_path)
    assert crlf_wt_digest == lf_wt_digest
    assert crlf_wt_digest == ref_digest


def test_v0518_c1_verification_input_digest_and_guard_digest_crlf_invariant(tmp_path: pathlib.Path) -> None:
    """coordination_digest and guard_ops produce identical digests across CRLF/LF worktrees."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test User")
    _git(tmp_path, "config", "core.autocrlf", "false")

    goal_dir = tmp_path / ".agents" / "goals" / "G1"
    goal_dir.mkdir(parents=True)
    (goal_dir / "GOAL.md").write_bytes(b"# Goal G1\n\nLine 2\n")
    (goal_dir / "ACCEPTANCE.json").write_bytes(b'{"schema_version": 1}\n')
    coord = tmp_path / ".agents" / "coordination.json"
    coord.write_bytes(b'{"schema_version": 2, "active_goals": {"G1": {"status": "ACTIVE"}}}\n')
    src = tmp_path / "src.py"
    src.write_bytes(b"x = 1\ny = 2\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")

    lf_vid = coordination_digest.compute_repo_verification_input_digest(tmp_path, goal_id="G1")
    # For guard_ops.compute_tree_digest in a Git repo, use an untracked file so git status stays '??'
    untracked = tmp_path / "notes.txt"
    untracked.write_bytes(b"line 1\nline 2\n")
    lf_guard = guard_ops.compute_tree_digest(tmp_path)
    untracked.write_bytes(b"line 1\r\nline 2\r\n")
    crlf_guard = guard_ops.compute_tree_digest(tmp_path)
    assert crlf_guard == lf_guard

    # Rewrite tracked text files with CRLF endings for verification_input_digest.
    (goal_dir / "GOAL.md").write_bytes(b"# Goal G1\r\n\r\nLine 2\r\n")
    (goal_dir / "ACCEPTANCE.json").write_bytes(b'{"schema_version": 1}\r\n')
    src.write_bytes(b"x = 1\r\ny = 2\r\n")
    crlf_vid = coordination_digest.compute_repo_verification_input_digest(tmp_path, goal_id="G1")
    assert crlf_vid["verification_input_digest"] == lf_vid["verification_input_digest"]

    # Non-Git fallback path in guard_ops.compute_tree_digest.
    nongit = tmp_path / "nongit"
    nongit.mkdir()
    (nongit / "a.py").write_bytes(b"a = 1\nb = 2\n")
    ng_lf = guard_ops.compute_tree_digest(nongit)
    (nongit / "a.py").write_bytes(b"a = 1\r\nb = 2\r\n")
    ng_crlf = guard_ops.compute_tree_digest(nongit)
    assert ng_crlf == ng_lf
    assert guard_ops._sha256_text("a\r\nb\n") == guard_ops._sha256_text("a\nb\n")


def test_v0518_c1_all_text_subprocess_calls_specify_utf8_encoding() -> None:
    """Every text-mode subprocess call in runtime/scripts/ and src/agateon_forge/ sets encoding='utf-8'."""
    violations: list[str] = []
    for root_name in ("runtime/scripts", "src/agateon_forge"):
        root = REPO_ROOT / root_name
        if not root.exists():
            continue
        for py_file in sorted(root.rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                if not (
                    isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "subprocess"
                ):
                    continue
                fname = f"subprocess.{node.func.attr}"
                if fname not in SUBPROCESS_TEXT_FUNCS:
                    continue
                kw = {k.arg: k.value for k in node.keywords if k.arg is not None}
                if "text" not in kw and "universal_newlines" not in kw:
                    continue
                if "encoding" not in kw:
                    violations.append(f"{py_file.relative_to(REPO_ROOT)}:{node.lineno} {fname} missing encoding=")
                else:
                    enc_src = ast.unparse(kw["encoding"])
                    if "utf-8" not in enc_src.lower():
                        violations.append(
                            f"{py_file.relative_to(REPO_ROOT)}:{node.lineno} {fname} non-utf8 encoding={enc_src}"
                        )
    assert not violations, "Text-mode subprocess calls missing encoding='utf-8':\n" + "\n".join(violations)


def test_v0518_c1_structural_invariants() -> None:
    """Preserve config_policy no-os.environ and auto_exec <= 2000 line invariants."""
    cp_path = FORGE_LIB / "config_policy.py"
    cp_tree = ast.parse(cp_path.read_text(encoding="utf-8"), filename=str(cp_path))
    env_hits = [
        node.lineno
        for node in ast.walk(cp_tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "os"
        and node.attr == "environ"
    ]
    assert not env_hits, f"config_policy.py reads os.environ at lines {env_hits}"

    ae_path = FORGE_LIB / "auto_exec.py"
    ae_lines = len(ae_path.read_text(encoding="utf-8").splitlines())
    assert ae_lines <= 2000, f"auto_exec.py exceeded 2000 lines: {ae_lines}"

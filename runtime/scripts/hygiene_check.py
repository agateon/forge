#!/usr/bin/env python3
"""AutoDev Protocol — Project-agnostic repository hygiene & contract gate.

Reads project-specific stale patterns, entrypoints, ignore globs, and language-agnostic
contract test globs/markers from `.agents/config.json` so the gate script contains zero
project- or language-specific hardcoding.

Checks:
1. Full-repo Markdown broken local relative links (excluding archive/, ignore_globs,
   fenced code blocks, and inline backtick code spans).
2. Stale/superseded claims configured in `.agents/config.json` (excluding archive/ and ignore_globs).
3. Language-agnostic Goal contract coverage (`G*-C*` clauses in `.agents/current/GOAL.md`
   mapped to contract markers in project tests), with optional non-over-blocking `--phase <P>`.
4. Orphan / unreferenced Markdown file detection (excluding self-references, archive/,
   and ignore_globs, surfaced for `T998`).
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
from forge_lib import coordination  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]

LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
DEFAULT_CLAUSE_ID_PATTERN = r"\b([A-Z][A-Z0-9]*\d+-C\d+)\b"
CLAUSE_ID_RE = re.compile(DEFAULT_CLAUSE_ID_PATTERN)
PHASE_TAG_RE = re.compile(r"\[(?:phase:)?(P\d+)\]", re.IGNORECASE)

DEFAULT_CONTRACT_MARKER_PATTERNS: list[str] = [
    r"""(?:@?pytest\.mark\.)?contract\(\s*["']([A-Z][A-Z0-9]*\d+-C\d+)["']\s*\)""",
    r"""(?:(?<![A-Za-z0-9_])@?contract\s*[:=]\s*|(?<![A-Za-z0-9_])@contract\s+)([A-Z][A-Z0-9]*\d+-C\d+)\b""",
]

DEFAULT_CONTRACT_TEST_GLOBS: list[str] = [
    "tests/**",
    "test/**",
    "spec/**",
    "__tests__/**",
    "**/*_test.*",
    "**/*.test.*",
    "**/*.spec.*",
    "**/test_*.*",
]

DEFAULT_ENTRYPOINTS: set[str] = {
    "README.md",
    "AGENTS.md",
    "CLAUDE.md",
    ".agents/PROTOCOL.md",
    ".agents/PLAYBOOK.md",
    ".agents/skills/autodev-protocol/SKILL.md",
}


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    i = 0
    n = len(pattern)
    out: list[str] = ["^"]
    while i < n:
        if pattern[i : i + 3] == "**/":
            out.append("(?:.*/)?")
            i += 3
        elif pattern[i : i + 2] == "**":
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    out.append("$")
    return re.compile("".join(out))


def _matches_any_glob(path_posix: str, globs: list[str]) -> bool:
    for g in globs:
        norm = re.sub(r"^(?:\./)+", "", g.strip())
        if not norm:
            continue
        if norm.endswith("/"):
            if path_posix.startswith(norm):
                return True
        elif path_posix == norm or _glob_to_regex(norm).match(path_posix):
            return True
    return False


def _load_hygiene_config(
    repo_root: Path,
) -> tuple[list[tuple[str, str]], set[str], list[str], list[re.Pattern[str]], list[str]]:
    cfg_path = repo_root / ".agents/config.json"
    if not cfg_path.is_file():
        return (
            [],
            set(DEFAULT_ENTRYPOINTS),
            list(DEFAULT_CONTRACT_TEST_GLOBS),
            [re.compile(p) for p in DEFAULT_CONTRACT_MARKER_PATTERNS],
            [],
        )
    cfg = json.loads(cfg_path.read_text(encoding="utf-8")).get("hygiene", {})
    stale = [(str(item[0]), str(item[1])) for item in cfg.get("stale_patterns", [])]
    entrypoints = set(cfg.get("standard_entrypoints", DEFAULT_ENTRYPOINTS))
    test_globs = list(cfg.get("contract_test_globs", DEFAULT_CONTRACT_TEST_GLOBS))
    raw_markers = list(cfg.get("contract_marker_patterns", DEFAULT_CONTRACT_MARKER_PATTERNS))
    marker_patterns = [re.compile(str(p)) for p in raw_markers]
    ignore_globs = [str(g) for g in cfg.get("ignore_globs", [])]
    return stale, entrypoints, test_globs, marker_patterns, ignore_globs


def _git_tracked_files(repo_root: Path) -> list[str]:
    proc = subprocess.run(
        ["git", "ls-files"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _strip_fenced_code(text: str) -> str:
    out: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            out.append(line)
    return "\n".join(out)


def _strip_inline_code(text: str) -> str:
    """Strip CommonMark inline backtick code spans (single or multi-backtick)."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] != "`":
            out.append(text[i])
            i += 1
            continue
        j = i
        while j < n and text[j] == "`":
            j += 1
        ticks = j - i
        k = j
        closed = False
        while k < n:
            if text[k] == "`":
                m = k
                while m < n and text[m] == "`":
                    m += 1
                if (m - k) == ticks:
                    i = m
                    closed = True
                    break
                k = m
            else:
                k += 1
        if not closed:
            out.append(text[i:j])
            i = j
    return "".join(out)


def _is_archived(rel_posix: str) -> bool:
    return rel_posix.startswith(("docs/archive/", ".agents/archive/"))


def _is_ignored(rel_posix: str, ignore_globs: list[str] | None) -> bool:
    return bool(ignore_globs) and _matches_any_glob(rel_posix, ignore_globs)


def _extract_link_target(raw_inside: str) -> str:
    s = raw_inside.strip()
    if s.startswith("<") and ">" in s:
        return s[1 : s.index(">")].strip()
    return s.split()[0] if s else ""


def check_broken_links(
    repo_root: Path,
    md_files: list[str],
    ignore_globs: list[str] | None = None,
) -> list[str]:
    errors: list[str] = []
    for rel in md_files:
        if _is_archived(rel) or _is_ignored(rel, ignore_globs):
            continue
        md_path = repo_root / rel
        if not md_path.is_file():
            continue
        cleaned = _strip_inline_code(_strip_fenced_code(md_path.read_text(encoding="utf-8")))
        for match in LINK_RE.finditer(cleaned):
            raw_target = _extract_link_target(match.group(1))
            if not raw_target or raw_target.startswith(("#", "http://", "https://", "mailto:")):
                continue
            target_no_anchor = raw_target.split("#", 1)[0]
            if not target_no_anchor:
                continue
            resolved = (md_path.parent / target_no_anchor).resolve()
            if not resolved.exists():
                errors.append(f"{rel}: broken link -> {raw_target}")
    return errors


def check_stale_claims(
    repo_root: Path,
    md_files: list[str],
    stale_patterns: list[tuple[str, str]],
    ignore_globs: list[str] | None = None,
) -> list[str]:
    errors: list[str] = []
    for rel in md_files:
        if (
            _is_archived(rel)
            or _is_ignored(rel, ignore_globs)
            or rel.startswith((".agents/current/", ".agents/goals/"))
        ):
            continue
        md_path = repo_root / rel
        if not md_path.is_file():
            continue
        text = md_path.read_text(encoding="utf-8")
        for needle, reason in stale_patterns:
            if needle in text:
                errors.append(f"{rel}: stale pattern {needle!r} ({reason})")
    return errors


def find_orphan_docs(
    repo_root: Path,
    all_files: list[str],
    md_files: list[str],
    entrypoints: set[str],
    ignore_globs: list[str] | None = None,
) -> list[str]:
    """Detect Markdown files not referenced by any OTHER non-archived repository file."""
    file_texts: dict[str, str] = {}
    for rel in all_files:
        if _is_archived(rel) or _is_ignored(rel, ignore_globs):
            continue
        p = repo_root / rel
        if p.is_file() and p.suffix in {
            ".md",
            ".py",
            ".yaml",
            ".yml",
            ".toml",
            ".sh",
            ".json",
            ".ts",
            ".tsx",
            ".js",
            ".jsx",
            ".go",
            ".rs",
        }:
            file_texts[rel] = p.read_text(encoding="utf-8", errors="ignore")

    orphans: list[str] = []
    for rel in md_files:
        if (
            _is_archived(rel)
            or _is_ignored(rel, ignore_globs)
            or rel in entrypoints
            or rel.startswith((".agents/current/", ".agents/goals/"))
        ):
            continue
        name = Path(rel).name
        referenced = False
        for other_rel, text in file_texts.items():
            if other_rel == rel:
                continue
            if rel in text or (name != "README.md" and name in text):
                referenced = True
                break
        if not referenced:
            orphans.append(rel)
    return orphans


def _extract_goal_clauses(
    goal_text: str,
    phase: str | None = None,
    clause_id_re: re.Pattern[str] = CLAUSE_ID_RE,
) -> tuple[list[str], bool]:
    """Extract Goal contract clauses.

    Returns (clauses, used_unphased_fallback). When `--phase` is supplied against
    a simple single-phase GOAL.md that contains no `[P*]` tags at all, falls back
    to all `G*-C*` clauses instead of causing unnecessary phase-tag blocking.
    """
    all_clauses = sorted(set(clause_id_re.findall(goal_text)))
    if not phase:
        return all_clauses, False

    has_any_phase_tag = bool(PHASE_TAG_RE.search(goal_text))
    if not has_any_phase_tag:
        return all_clauses, True

    target = phase.upper()
    if not target.startswith("P"):
        target = f"P{target}"

    matched: set[str] = set()
    for line in goal_text.splitlines():
        clauses_in_line = clause_id_re.findall(line)
        if not clauses_in_line:
            continue
        tags = {t.upper() for t in PHASE_TAG_RE.findall(line)}
        if target in tags:
            matched.update(clauses_in_line)
    return sorted(matched), False


def check_goal_contracts(
    repo_root: Path,
    all_files: list[str],
    *,
    phase: str | None = None,
    test_globs: list[str] | None = None,
    marker_patterns: list[re.Pattern[str]] | None = None,
    clause_id_re: re.Pattern[str] = CLAUSE_ID_RE,
) -> tuple[list[str], list[str], bool]:
    coord_path = repo_root / ".agents" / "coordination.json"
    if coord_path.is_file():
        try:
            coord_data = json.loads(coord_path.read_text(encoding="utf-8"))
            ag = coord_data.get("active_goals") if isinstance(coord_data, dict) else None
            if isinstance(ag, dict) and ag:
                has_active = any(
                    isinstance(meta, dict) and str(meta.get("status") or "").upper() == "ACTIVE"
                    for meta in ag.values()
                )
                if not has_active:
                    return [], [], False
        except (OSError, ValueError):
            pass
    goal_path = coordination.resolve_active_goal_dir(repo_root) / "GOAL.md"
    if not goal_path.is_file():
        return [], [], False
    goal_clauses, unphased_fallback = _extract_goal_clauses(
        goal_path.read_text(encoding="utf-8"), phase=phase, clause_id_re=clause_id_re
    )
    if not goal_clauses:
        return [], [], unphased_fallback

    globs = test_globs if test_globs is not None else DEFAULT_CONTRACT_TEST_GLOBS
    patterns = (
        marker_patterns
        if marker_patterns is not None
        else [re.compile(p) for p in DEFAULT_CONTRACT_MARKER_PATTERNS]
    )

    mapped: set[str] = set()
    for rel in all_files:
        if _is_archived(rel) or rel.startswith(".agents/") or rel.endswith(".md"):
            continue
        if not _matches_any_glob(rel, globs):
            continue
        p = repo_root / rel
        if p.is_file():
            text = p.read_text(encoding="utf-8", errors="ignore")
            for pat in patterns:
                mapped.update(pat.findall(text))

    unmapped = [cid for cid in goal_clauses if cid not in mapped]
    return goal_clauses, unmapped, unphased_fallback


DEFAULT_MAX_EVIDENCE_FILE_KB = 512


def check_tracked_tmp_files(all_files: list[str], local_tmp_dir: str = ".tmp") -> list[str]:
    """Deterministic check: scratch files under local_tmp_dir must never be tracked in Git."""
    prefix = re.sub(r"^(?:\./)+", "", local_tmp_dir.strip()).rstrip("/")
    if not prefix:
        return []
    slash_prefix = prefix + "/"
    return [f for f in all_files if f == prefix or f.startswith(slash_prefix)]


def check_oversized_evidence(
    repo_root: Path, all_files: list[str], max_kb: int = DEFAULT_MAX_EVIDENCE_FILE_KB
) -> list[tuple[str, int]]:
    """Advisory (non-blocking) check for large files under .agents/current/evidence/."""
    if max_kb <= 0:
        return []
    limit_bytes = max_kb * 1024
    oversized: list[tuple[str, int]] = []
    for rel in all_files:
        active_ev_prefix = coordination.resolve_active_goal_rel(repo_root).rstrip("/") + "/evidence/"
        if not (rel.startswith(".agents/current/evidence/") or rel.startswith(active_ev_prefix)):
            continue
        fp = repo_root / rel
        if fp.is_file():
            size = fp.stat().st_size
            if size > limit_bytes:
                oversized.append((rel, (size + 1023) // 1024))
    return oversized


DEFAULT_PLATFORM_SCAN_ROOTS: tuple[str, ...] = ("runtime/scripts", "src")
PLATFORM_IGNORE_MARKER = "platform-check-ignore"
UNIX_ONLY_TOOLS: frozenset[str] = frozenset({"bc", "seq", "timeout"})
SUBPROCESS_CALL_FUNCS: frozenset[str] = frozenset({"run", "Popen", "check_output", "check_call", "call"})

_R1_PATH_RE = re.compile(r"(?<![A-Za-z0-9_.$-])/(?:usr|bin)/[A-Za-z0-9_./-]*")
_R3_SYMLINK_TEST_RE = re.compile(r"(?:\[\s+|\[\[\s+|\btest\s+)(?:!\s*)?-L\s+")
_R4_TMP_PATH_RE = re.compile(r"(?<![A-Za-z0-9_.$-])/tmp(?:/[^\s\"'`)]*)?")  # platform-check-ignore
_SHEBANG_PREFIX_RE = re.compile(r"^#!\s*/(?:usr|bin)/")
_R5_SHELL_CMD_RE = re.compile(r"^\s*(bc|seq|timeout)(?:\s|$)")


def _line_has_platform_ignore(lines: list[str], lineno: int) -> bool:
    if 1 <= lineno <= len(lines):
        return PLATFORM_IGNORE_MARKER in lines[lineno - 1]
    return False


def _is_posix_guard_expr(node: ast.AST) -> bool:
    """Return True when an `if` test explicitly guards for a POSIX (non-Windows) branch."""
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
        left, op, right = node.left, node.ops[0], node.comparators[0]
        if (
            isinstance(left, ast.Attribute)
            and isinstance(left.value, ast.Name)
            and left.value.id == "os"
            and left.attr == "name"
            and isinstance(right, ast.Constant)
            and isinstance(right.value, str)
        ):
            if isinstance(op, ast.NotEq) and right.value == "nt":
                return True
            if isinstance(op, ast.Eq) and right.value == "posix":
                return True
        if (
            isinstance(left, ast.Attribute)
            and isinstance(left.value, ast.Name)
            and left.value.id == "sys"
            and left.attr == "platform"
            and isinstance(right, ast.Constant)
            and isinstance(right.value, str)
        ):
            if isinstance(op, ast.NotEq) and right.value == "win32":
                return True
        if (
            isinstance(left, ast.Call)
            and isinstance(left.func, ast.Attribute)
            and left.func.attr == "startswith"
            and isinstance(left.func.value, ast.Attribute)
            and isinstance(left.func.value.value, ast.Name)
            and left.func.value.value.id == "sys"
            and left.func.value.attr == "platform"
        ):
            return False
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        operand = node.operand
        if isinstance(operand, ast.Call) and isinstance(operand.func, ast.Name):
            if operand.func.id in {"_is_windows", "is_windows"}:
                return True
        if isinstance(operand, ast.Call) and isinstance(operand.func, ast.Attribute):
            if operand.func.attr == "startswith":
                src = ast.unparse(operand)
                if "sys.platform" in src and "win" in src:
                    return True
    return False


def _is_windows_guard_expr(node: ast.AST) -> bool:
    """Return True when an `if` test explicitly checks for Windows (so its `else:` is POSIX)."""
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
        left, op, right = node.left, node.ops[0], node.comparators[0]
        if (
            isinstance(left, ast.Attribute)
            and isinstance(left.value, ast.Name)
            and left.value.id == "os"
            and left.attr == "name"
            and isinstance(right, ast.Constant)
            and isinstance(right.value, str)
        ):
            if isinstance(op, ast.Eq) and right.value == "nt":
                return True
            if isinstance(op, ast.NotEq) and right.value == "posix":
                return True
        if (
            isinstance(left, ast.Attribute)
            and isinstance(left.value, ast.Name)
            and left.value.id == "sys"
            and left.attr == "platform"
            and isinstance(right, ast.Constant)
            and isinstance(right.value, str)
            and isinstance(op, ast.Eq)
            and right.value == "win32"
        ):
            return True
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name) and node.func.id in {"_is_windows", "is_windows"}:
            return True
        if isinstance(node.func, ast.Attribute) and node.func.attr == "startswith":
            src = ast.unparse(node)
            if "sys.platform" in src and "win" in src:
                return True
    return False


def _collect_posix_guarded_lines(tree: ast.AST) -> set[int]:
    guarded: set[int] = set()

    def _mark_nodes(stmts: list[ast.stmt]) -> None:
        for stmt in stmts:
            for node in ast.walk(stmt):
                lineno = getattr(node, "lineno", None)
                if lineno is not None:
                    guarded.add(lineno)

    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            if _is_posix_guard_expr(node.test):
                _mark_nodes(node.body)
            elif _is_windows_guard_expr(node.test) and node.orelse:
                _mark_nodes(node.orelse)
    return guarded


def _collect_docstring_node_ids(tree: ast.AST) -> set[int]:
    doc_ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                doc_ids.add(id(node.body[0].value))
    return doc_ids


def _is_truthy_kwarg(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return bool(node.value)
    return True


def _scan_python_platform_assumptions(
    rel_posix: str,
    text: str,
) -> list[dict[str, object]]:
    findings: list[dict[str, object]] = []
    try:
        tree = ast.parse(text, filename=rel_posix)
    except SyntaxError:
        return findings

    lines = text.splitlines()
    doc_ids = _collect_docstring_node_ids(tree)
    posix_guarded = _collect_posix_guarded_lines(tree)
    seen: set[tuple[str, int, str]] = set()

    def _add(rule: str, lineno: int, message: str) -> None:
        key = (rule, lineno, message)
        if key not in seen:
            seen.add(key)
            findings.append({"rule": rule, "file": rel_posix, "line": lineno, "message": message})

    for node in ast.walk(tree):
        lineno = getattr(node, "lineno", 0)
        if lineno and _line_has_platform_ignore(lines, lineno):
            continue

        # Inspect string constants for R1, R3, R4 (excluding docstrings and POSIX-guarded blocks).
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in doc_ids:
            if lineno in posix_guarded:
                continue
            val = node.value
            if _R1_PATH_RE.search(val):
                # Allow legitimate POSIX script shebangs (e.g., "#!/bin/sh" or "#!/usr/bin/env ...").
                cleaned_val = "\n".join(
                    ln for ln in val.splitlines() if not _SHEBANG_PREFIX_RE.match(ln.lstrip())
                )
                match_r1 = _R1_PATH_RE.search(cleaned_val)
                if match_r1:
                    _add(
                        "R1",
                        lineno,
                        f"hardcoded POSIX system path {match_r1.group(0)!r} (use shutil.which / sys.executable / Path or guard for POSIX)",
                    )
            match_r3 = _R3_SYMLINK_TEST_RE.search(val)
            if match_r3:
                _add(
                    "R3",
                    lineno,
                    f"POSIX-only -L symlink assertion {match_r3.group(0).strip()!r} (Windows copy fallback may not be a symlink)",
                )
            match_r4 = _R4_TMP_PATH_RE.search(val)
            if match_r4:
                _add(
                    "R4",
                    lineno,
                    f"hardcoded /tmp path {match_r4.group(0)!r} (use tempfile.gettempdir() or tempfile.TemporaryDirectory())",  # platform-check-ignore
                )

        # Inspect subprocess calls for R2, R5, R6.
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "subprocess"
            and node.func.attr in SUBPROCESS_CALL_FUNCS
        ):
            continue

        fname = f"subprocess.{node.func.attr}"
        kw = {k.arg: k.value for k in node.keywords if k.arg is not None}

        # R6 always applies cross-platform (not skipped for POSIX guards).
        uses_text_mode = (
            ("text" in kw and _is_truthy_kwarg(kw["text"]))
            or ("universal_newlines" in kw and _is_truthy_kwarg(kw["universal_newlines"]))
        )
        if uses_text_mode and "encoding" not in kw:
            _add(
                "R6",
                lineno,
                f"{fname} uses text mode without explicit encoding='utf-8'",
            )

        if lineno in posix_guarded:
            continue

        argv_node = node.args[0] if node.args else kw.get("args")
        if isinstance(argv_node, (ast.List, ast.Tuple)) and argv_node.elts:
            first = argv_node.elts[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                exe = first.value.strip()
                if exe == "python3":
                    _add(
                        "R2",
                        lineno,
                        f"bare 'python3' in {fname} argv (use sys.executable or resolve_python_executable())",
                    )
                elif exe in UNIX_ONLY_TOOLS:
                    _add(
                        "R5",
                        lineno,
                        f"bare Unix-only tool {exe!r} in {fname} argv (use cross-platform Python stdlib alternative)",
                    )
        elif isinstance(argv_node, ast.Constant) and isinstance(argv_node.value, str):
            cmd_str = argv_node.value.strip()
            if cmd_str == "python3" or cmd_str.startswith("python3 "):
                _add(
                    "R2",
                    lineno,
                    f"bare 'python3' in {fname} command string (use sys.executable or resolve_python_executable())",
                )
            m_r5 = _R5_SHELL_CMD_RE.match(cmd_str)
            if m_r5:
                _add(
                    "R5",
                    lineno,
                    f"bare Unix-only tool {m_r5.group(1)!r} in {fname} command string (use cross-platform Python stdlib alternative)",
                )

    return findings


def _scan_shell_platform_assumptions(
    rel_posix: str,
    text: str,
) -> list[dict[str, object]]:
    findings: list[dict[str, object]] = []
    for lineno, raw_line in enumerate(text.splitlines(), 1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        if PLATFORM_IGNORE_MARKER in raw_line:
            continue
        # Ignore comment lines and legitimate POSIX shebangs.
        if stripped.startswith("#"):
            continue
        # Strip inline comment for matching.
        code_part = re.sub(r"\s+#.*$", "", raw_line)
        m_r1 = _R1_PATH_RE.search(code_part)
        if m_r1:
            findings.append(
                {
                    "rule": "R1",
                    "file": rel_posix,
                    "line": lineno,
                    "message": f"hardcoded POSIX system path {m_r1.group(0)!r} (use command lookup or portable path)",
                }
            )
        m_r3 = _R3_SYMLINK_TEST_RE.search(code_part)
        if m_r3:
            findings.append(
                {
                    "rule": "R3",
                    "file": rel_posix,
                    "line": lineno,
                    "message": f"POSIX-only -L symlink assertion {m_r3.group(0).strip()!r} (Windows copy fallback may not be a symlink)",
                }
            )
    return findings


def scan_platform_assumptions(
    repo_root: Path,
    *,
    scan_roots: tuple[str, ...] = DEFAULT_PLATFORM_SCAN_ROOTS,
    files: list[str] | None = None,
) -> list[dict[str, object]]:
    """Run stdlib-only R1-R6 platform-assumption checks across runtime scripts and package code.

    Rules:
      R1: Hardcoded /usr/ or /bin/ system PATH assumptions (excluding POSIX shebangs & guarded code).
      R2: Bare 'python3' in Python subprocess argv/command invocations.
      R3: POSIX-only `-L` symlink assertions in scripts/checks.
      R4: Hardcoded /tmp/ paths in Python runtime code.
      R5: Bare Unix-only tools (bc, seq, timeout) in Python runtime subprocesses.
      R6: subprocess.run/Popen/check_output/check_call/call with text mode missing explicit encoding=.
    """
    candidates: list[Path] = []
    if files is not None:
        for rel in files:
            p = repo_root / rel
            if p.is_file() and p.suffix in {".py", ".sh"}:
                candidates.append(p)
    else:
        for root_rel in scan_roots:
            root_dir = repo_root / root_rel
            if not root_dir.is_dir():
                continue
            for p in sorted(root_dir.rglob("*")):
                if "__pycache__" in p.parts:
                    continue
                if p.is_file() and p.suffix in {".py", ".sh"}:
                    candidates.append(p)

    findings: list[dict[str, object]] = []
    for path in candidates:
        rel_posix = path.relative_to(repo_root).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        if path.suffix == ".py":
            findings.extend(_scan_python_platform_assumptions(rel_posix, text))
        elif path.suffix == ".sh":
            findings.extend(_scan_shell_platform_assumptions(rel_posix, text))

    findings.sort(key=lambda item: (str(item["file"]), int(item["line"]), str(item["rule"])))
    return findings


def format_platform_finding(finding: dict[str, object]) -> str:
    return f"[{finding['rule']}] {finding['file']}:{finding['line']}: {finding['message']}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AutoDev repository hygiene gate")
    parser.add_argument(
        "--repo-root",
        default=str(REPO_ROOT),
        help="Repository root directory",
    )
    parser.add_argument(
        "--strict-contracts",
        action="store_true",
        help="Fail if any G*-C* clause in .agents/current/GOAL.md lacks a mapped contract test.",
    )
    parser.add_argument(
        "--phase",
        default=None,
        help="Optional phase filter (e.g. P1, P2) for multi-phase Goal contract checks.",
    )
    args = parser.parse_args(argv)
    repo_root = Path(args.repo_root).resolve()

    stale_patterns, entrypoints, test_globs, marker_patterns, ignore_globs = _load_hygiene_config(
        repo_root
    )
    all_files = _git_tracked_files(repo_root)
    md_files = [f for f in all_files if f.endswith(".md")]

    raw_cfg: dict = {}
    if (repo_root / ".agents/config.json").is_file():
        raw_cfg = json.loads((repo_root / ".agents/config.json").read_text(encoding="utf-8"))
    local_tmp_dir = str(raw_cfg.get("local_tmp_dir") or ".tmp")
    max_evidence_kb = int(raw_cfg.get("hygiene", {}).get("max_evidence_file_kb", DEFAULT_MAX_EVIDENCE_FILE_KB))

    tracked_tmp = check_tracked_tmp_files(all_files, local_tmp_dir=local_tmp_dir)
    broken_links = check_broken_links(repo_root, md_files, ignore_globs=ignore_globs)
    stale_claims = check_stale_claims(
        repo_root, md_files, stale_patterns, ignore_globs=ignore_globs
    )
    platform_findings = scan_platform_assumptions(repo_root)
    orphans = find_orphan_docs(
        repo_root, all_files, md_files, entrypoints, ignore_globs=ignore_globs
    )
    oversized_evidence = check_oversized_evidence(repo_root, all_files, max_kb=max_evidence_kb)
    cfg_path = repo_root / ".agents/config.json"
    clause_re = CLAUSE_ID_RE
    if cfg_path.is_file():
        raw_clause_pat = json.loads(cfg_path.read_text(encoding="utf-8")).get("hygiene", {}).get("clause_id_pattern")
        if raw_clause_pat:
            clause_re = re.compile(str(raw_clause_pat))
    goal_clauses, unmapped_clauses, unphased_fallback = check_goal_contracts(
        repo_root,
        all_files,
        phase=args.phase,
        test_globs=test_globs,
        marker_patterns=marker_patterns,
        clause_id_re=clause_re,
    )

    failed = False
    if tracked_tmp:
        failed = True
        print(f"[hygiene] FAIL: Scratch files tracked in Git under {local_tmp_dir!r} (remove from index and keep untracked):")
        for item in tracked_tmp:
            print(f"  - {item}")

    if broken_links:
        failed = True
        print("[hygiene] FAIL: Broken Markdown links (fix the link, or exclude synthetic fixture paths via hygiene.ignore_globs in .agents/config.json):")
        for item in broken_links:
            print(f"  - {item}")

    if stale_claims:
        failed = True
        print("[hygiene] FAIL: Stale/superseded architecture claims:")
        for item in stale_claims:
            print(f"  - {item}")

    if platform_findings:
        failed = True
        print("[hygiene] FAIL: Platform-assumption check violations (R1-R6):")
        for finding in platform_findings:
            print(f"  - {format_platform_finding(finding)}")

    if goal_clauses:
        if unphased_fallback and args.phase:
            print(
                f"[hygiene] INFO: GOAL.md has no [P*] phase tags; checking all {len(goal_clauses)} clauses "
                f"instead of blocking on --phase {args.phase!r}."
            )
            scope_label = ""
        else:
            scope_label = f" (phase {args.phase.upper()})" if args.phase else ""
        print(
            f"[hygiene] Goal contract clauses{scope_label}: "
            f"{len(goal_clauses) - len(unmapped_clauses)}/{len(goal_clauses)} "
            f"mapped to contract tests"
        )
        if unmapped_clauses:
            prefix = "FAIL" if args.strict_contracts else "INFO"
            print(f"[hygiene] {prefix}: Unmapped Goal clauses: {', '.join(unmapped_clauses)}")
            if args.strict_contracts:
                failed = True
    elif args.phase and args.strict_contracts:
        failed = True
        print(f"[hygiene] FAIL: No Goal clauses found matching --phase {args.phase!r}.")

    if orphans:
        print("[hygiene] INFO: Unreferenced/orphan Markdown files (review in T998: link from a tracked doc, add valid standalone entrypoints to hygiene.standard_entrypoints, exclude fixtures via hygiene.ignore_globs in .agents/config.json, or remove obsolete scratch):")
        for item in orphans:
            print(f"  - {item}")

    if oversized_evidence:
        print(f"[hygiene] WARN: Evidence files exceeding {max_evidence_kb} KB soft cap (review/summarize in T998/T999, or adjust hygiene.max_evidence_file_kb in .agents/config.json):")
        for item, kb in oversized_evidence:
            print(f"  - {item} ({kb} KB)")

    if failed:
        return 1

    print(
        f"[hygiene] OK ({len(md_files)} Markdown files checked, 0 broken links, 0 stale claims, 0 platform assumptions)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

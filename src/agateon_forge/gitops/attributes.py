"""Project-local ``.agents/.gitattributes`` LF enforcement."""

from __future__ import annotations

import fnmatch
from pathlib import Path

from agateon_forge.domain.entrypoints import AGENTS_GITATTRIBUTES_CONTENT


def _normalize_rule(line: str) -> str:
    return " ".join(line.strip().split())


def _parse_rule_lines(content: str) -> list[tuple[str, list[str]]]:
    parsed: list[tuple[str, list[str]]] = []
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        tokens = line.split()
        if not tokens:
            continue
        pattern = tokens[0]
        attrs = [tok for tok in tokens[1:] if tok]
        if attrs:
            parsed.append((pattern, attrs))
    return parsed


def _pattern_matches(pattern: str, path: str) -> bool:
    pat = pattern.replace("\\", "/").strip()
    while pat.startswith("./"):
        pat = pat[2:]
    pat = pat.lstrip("/")
    if not pat:
        return False
    if "/" in pat:
        return fnmatch.fnmatchcase(path, pat)
    return fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pat)


def _effective_attrs(parsed: list[tuple[str, list[str]]], path: str) -> tuple[object, str]:
    text_attr: object = None
    eol_attr: str = ""
    for pattern, attrs in parsed:
        if not _pattern_matches(pattern, path):
            continue
        for tok in attrs:
            if tok == "binary":
                text_attr = False
                eol_attr = ""
            elif tok == "-text":
                text_attr = False
            elif tok == "!text":
                text_attr = None
            elif tok == "text":
                text_attr = True
            elif tok.startswith("text="):
                text_attr = tok.split("=", 1)[1]
            elif tok == "-eol" or tok == "!eol":
                eol_attr = ""
            elif tok.startswith("eol="):
                eol_attr = tok.split("=", 1)[1].lower()
    return text_attr, eol_attr


def _representative_path(pattern: str) -> str:
    pat = pattern.replace("\\", "/").strip().lstrip("/")
    base = pat.rsplit("/", 1)[-1]
    if base == "*":
        return "sample"
    if base.startswith("*."):
        return "sample" + base[1:]
    if "*" in base or "?" in base or "[" in base:
        return base.replace("*", "sample").replace("?", "x")
    if pat == base and "." in base:
        return base
    return f"{base}.sample"


def required_lf_rules() -> list[str]:
    """Return the complete managed set of LF enforcement rules."""
    rules: list[str] = []
    for raw in AGENTS_GITATTRIBUTES_CONTENT.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "eol=lf" in line:
            rules.append(_normalize_rule(line))
    return rules


def missing_lf_rules(content: str) -> list[str]:
    """Return managed LF rules absent from existing .gitattributes content."""
    present: set[str] = set()
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        present.add(_normalize_rule(line))
    return [rule for rule in required_lf_rules() if rule not in present]


def overridden_lf_rules(content: str) -> list[str]:
    """Return present managed LF rules whose effective Git attributes are later disabled/overridden."""
    present: set[str] = set()
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        present.add(_normalize_rule(line))
    parsed = _parse_rule_lines(content)
    overridden: list[str] = []
    for rule in required_lf_rules():
        if rule not in present:
            continue
        tokens = rule.split()
        pattern = tokens[0]
        text_attr, eol_attr = _effective_attrs(parsed, _representative_path(pattern))
        if text_attr is False or eol_attr != "lf":
            overridden.append(rule)
    return overridden


def lf_rules_complete(content: str) -> bool:
    return not missing_lf_rules(content) and not overridden_lf_rules(content)


def ensure_agents_gitattributes(target_dir: Path, *, dry_run: bool = False) -> bool:
    """Ensure project-local .agents/.gitattributes enforces the complete managed LF rule set."""
    ga_path = target_dir / ".agents" / ".gitattributes"
    if ga_path.is_file():
        existing = ga_path.read_text(encoding="utf-8", errors="replace")
        if lf_rules_complete(existing):
            return False
        if not dry_run:
            prefix = existing
            if prefix and not prefix.endswith("\n"):
                prefix += "\n"
            addition = "\n".join(required_lf_rules()) + "\n"
            ga_path.write_bytes((prefix + addition).encode("utf-8"))
        return True
    if not dry_run:
        ga_path.parent.mkdir(parents=True, exist_ok=True)
        ga_path.write_bytes(AGENTS_GITATTRIBUTES_CONTENT.encode("utf-8"))
    return True


__all__ = [
    "ensure_agents_gitattributes",
    "lf_rules_complete",
    "missing_lf_rules",
    "overridden_lf_rules",
    "required_lf_rules",
]

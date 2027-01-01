"""Bundled documentation and host skill installation command adapters."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from agateon_forge.cli.contracts import ForgeArgumentParser, error_envelope, print_json
from agateon_forge.domain.entrypoints import PROTOCOL_TOPICS
from agateon_forge.domain.version import __version__
from agateon_forge.store.runtime_bundle import get_runtime_dir


def handle_skill(args: list[str], leading_repo_root: str | None = None) -> int:
    parser = ForgeArgumentParser(
        prog="forge skill",
        description="Print the bundled Forge autodev-protocol SKILL.md (or its file path).",
        json_mode="--json" in args,
        command="skill",
    )
    parser.add_argument("--path", action="store_true", help="Print only the bundled SKILL.md path.")
    parser.add_argument("--json", action="store_true", help="Emit JSON metadata and content.")
    ns = parser.parse_args(args)
    skill_path = get_runtime_dir() / "skills" / "autodev-protocol" / "SKILL.md"
    if not skill_path.is_file():
        msg = f"Bundled SKILL.md not found at {skill_path}"
        if ns.json:
            print_json(error_envelope("skill", msg, error_code="SKILL_NOT_FOUND"))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2
    if ns.path:
        print(str(skill_path))
        return 0
    content = skill_path.read_text(encoding="utf-8")
    if ns.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "version": __version__,
                    "path": str(skill_path),
                    "bytes": len(content.encode("utf-8")),
                    "content": content,
                },
                indent=2,
            )
        )
        return 0
    sys.stdout.write(content)
    if not content.endswith("\n"):
        sys.stdout.write("\n")
    return 0


def handle_protocol(args: list[str], leading_repo_root: str | None = None) -> int:
    parser = ForgeArgumentParser(
        prog="forge protocol",
        description="Print bundled Forge protocol documentation (PROTOCOL.md, RELEASE-ACCEPTANCE.md, templates, adapters).",
        json_mode="--json" in args,
        command="protocol",
    )
    parser.add_argument(
        "--topic",
        default="protocol",
        help="Documentation topic (default: protocol; use --list to see all topics).",
    )
    parser.add_argument("--list", action="store_true", help="List available protocol documentation topics.")
    parser.add_argument("--path", action="store_true", help="Print only the bundled document path.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    ns = parser.parse_args(args)

    if ns.list:
        topics = sorted(PROTOCOL_TOPICS.keys())
        if ns.json:
            print(json.dumps({"ok": True, "version": __version__, "topics": topics}, indent=2))
        else:
            for t in topics:
                print(t)
        return 0

    topic = str(ns.topic or "protocol").strip().lower()
    rel = PROTOCOL_TOPICS.get(topic)
    if rel is None:
        msg = f"Unknown protocol topic {topic!r}. Available: {', '.join(sorted(PROTOCOL_TOPICS))}"
        if ns.json:
            print_json(error_envelope("protocol", msg, error_code="UNKNOWN_PROTOCOL_TOPIC"))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    doc_path = get_runtime_dir() / rel
    if not doc_path.is_file():
        msg = f"Bundled protocol doc not found at {doc_path}"
        if ns.json:
            print_json(error_envelope("protocol", msg, error_code="PROTOCOL_DOC_NOT_FOUND"))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2
    if ns.path:
        print(str(doc_path))
        return 0
    content = doc_path.read_text(encoding="utf-8")
    if ns.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "version": __version__,
                    "topic": topic,
                    "path": str(doc_path),
                    "content": content,
                },
                indent=2,
            )
        )
        return 0
    sys.stdout.write(content)
    if not content.endswith("\n"):
        sys.stdout.write("\n")
    return 0


def handle_setup_host(args: list[str], leading_repo_root: str | None = None) -> int:
    parser = ForgeArgumentParser(
        prog="forge setup-host",
        description="Install global user-level Forge skill files (~/.claude/skills, ~/.codex/skills) for Thin-Repo auto-discovery.",
        json_mode="--json" in args,
        command="setup-host",
    )
    parser.add_argument(
        "--home",
        default="",
        help="Override user home directory (defaults to Path.home()).",
    )
    parser.add_argument(
        "--agent",
        choices=("all", "claude", "codex"),
        default="all",
        help="Target agent home skill directory (default: all).",
    )
    parser.add_argument("--json", action="store_true", help="Emit a JSON receipt.")
    ns = parser.parse_args(args)

    home_dir = Path(ns.home).resolve() if ns.home else Path.home().resolve()
    skill_src = get_runtime_dir() / "skills" / "autodev-protocol" / "SKILL.md"
    if not skill_src.is_file():
        msg = f"Bundled SKILL.md not found at {skill_src}"
        if ns.json:
            print_json(error_envelope("setup-host", msg, error_code="SKILL_NOT_FOUND"))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    data = skill_src.read_bytes()
    targets: list[Path] = []
    if ns.agent in ("all", "claude"):
        targets.append(home_dir / ".claude" / "skills" / "autodev-protocol" / "SKILL.md")
    if ns.agent in ("all", "codex"):
        targets.append(home_dir / ".codex" / "skills" / "autodev-protocol" / "SKILL.md")

    written: list[str] = []
    for dst in targets:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        written.append(str(dst))

    receipt = {
        "ok": True,
        "version": __version__,
        "home": str(home_dir),
        "installed_skills": written,
    }
    if ns.json:
        print(json.dumps(receipt, indent=2))
    else:
        print(f"[forge setup-host] installed global Forge skill (v{__version__}):")
        for p in written:
            print(f"  - {p}")
    return 0

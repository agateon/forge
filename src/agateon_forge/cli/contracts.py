"""Unified CLI envelopes, argument errors, and machine-readable command schemas."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

ERROR_KEY_HINTS: dict[str, str] = {
    "ok": "Boolean success indicator present on every JSON response.",
    "error": "Human-readable error message for failed commands.",
    "error_code": "Stable machine-readable failure code for programmatic handling.",
    "errors": "List of validation or settlement error messages.",
    "hint": "Corrective hint, usually pointing at the command's --schema contract.",
    "command": "Invoked CLI command name.",
    "schema_version": "Version of the command schema contract.",
}

DEFAULT_ERROR_KEYS = ("error", "error_code", "errors", "hint")


def schema_hint(command: str) -> str:
    return f"Run `forge {command} --schema --json` to inspect options, output keys, and error keys."


def error_envelope(
    command: str,
    message: str,
    *,
    error_code: str = "ERROR",
    hint: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": False,
        "command": command,
        "error": message,
        "error_code": error_code,
        "errors": [message],
        "hint": hint or schema_hint(command),
        "error_keys": dict(ERROR_KEY_HINTS),
    }
    if extra:
        payload.update(extra)
    return payload


def print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


class ForgeArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that emits unified JSON errors whenever --json is requested."""

    def __init__(self, *args: Any, json_mode: bool = False, command: str = "", **kwargs: Any) -> None:
        self._json_mode = bool(json_mode)
        self._command = command or str(kwargs.get("prog") or "")
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> None:
        if self._json_mode:
            print_json(
                error_envelope(
                    self._command or "forge",
                    message,
                    error_code="ARGUMENT_ERROR",
                    hint=f"Check `{self._command or 'forge'} --schema --json` for valid options and arguments.",
                )
            )
            raise SystemExit(2)
        super().error(message)


def build_command_schema(
    name: str,
    *,
    description: str = "",
    group: str = "",
    options: list[dict[str, Any]] | None = None,
    output_keys: list[str] | None = None,
    examples: list[dict[str, Any]] | None = None,
    error_keys: dict[str, str] | None = None,
) -> dict[str, Any]:
    keys = dict(ERROR_KEY_HINTS)
    if error_keys:
        keys.update(error_keys)
    return {
        "schema_version": 1,
        "ok": True,
        "command": name,
        "group": group,
        "description": description,
        "options": list(options or []),
        "output_keys": list(output_keys or ["ok"]),
        "error_keys": keys,
        "examples": list(examples or []),
    }


def _try_parse_json(text: str) -> tuple[dict[str, Any] | None, str]:
    stripped = text.strip()
    if not stripped:
        return None, text
    try:
        parsed = json.loads(stripped)
    except (ValueError, TypeError):
        parsed = None
        for idx, char in enumerate(text):
            if char not in "{[":
                continue
            if char == "{" and idx > 0 and text[idx - 1] not in "\n\r\t ":
                continue
            try:
                parsed = json.loads(text[idx:])
            except (ValueError, TypeError):
                continue
            return (parsed if isinstance(parsed, dict) else {"result": parsed}), text[:idx]
        return None, text
    if isinstance(parsed, dict):
        return parsed, ""
    return {"result": parsed}, ""


def normalize_json_output(command: str, output: str, rc: int) -> str:
    payload, prefix = _try_parse_json(output)
    if payload is None:
        payload = {
            "ok": rc == 0,
            "command": command,
            "output": output.rstrip("\n"),
        }
        if rc != 0:
            payload["error"] = output.strip() or f"{command} failed with exit code {rc}"
            payload["error_code"] = "COMMAND_FAILED"
            payload["errors"] = [payload["error"]]
            payload["hint"] = schema_hint(command)
            payload["error_keys"] = dict(ERROR_KEY_HINTS)
    else:
        if "ok" not in payload:
            payload["ok"] = rc == 0
        if payload.get("ok") is False and rc == 0:
            payload["ok"] = False
        if payload.get("ok") is False:
            if "error" not in payload:
                errs = payload.get("errors")
                reason = payload.get("reason") or payload.get("message")
                if isinstance(errs, list) and errs:
                    reason = str(errs[0])
                payload["error"] = str(reason or f"{command} failed")
            if "error_code" not in payload:
                code = payload.get("code")
                payload["error_code"] = str(code or "COMMAND_FAILED")
            if "hint" not in payload:
                payload["hint"] = schema_hint(command)
            if "errors" not in payload:
                payload["errors"] = [payload["error"]]
            if "error_keys" not in payload:
                payload["error_keys"] = dict(ERROR_KEY_HINTS)
    rendered = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if prefix.strip():
        print(prefix.rstrip("\n"), file=sys.stderr)
    return rendered


__all__ = [
    "DEFAULT_ERROR_KEYS",
    "ERROR_KEY_HINTS",
    "ForgeArgumentParser",
    "build_command_schema",
    "error_envelope",
    "normalize_json_output",
    "print_json",
    "schema_hint",
]

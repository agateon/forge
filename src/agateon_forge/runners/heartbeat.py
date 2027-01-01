"""Silent lightweight stage heartbeat hook with no persistent background process.

The hook is a synchronous checkpoint primitive: long-running executor stages call
``checkpoint()`` from their existing poll/event loop and the hook emits a
heartbeat at most once per 15-second interval. It never spawns a daemon,
background thread, or subprocess, and it writes nothing to stdout/stderr.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

HEARTBEAT_INTERVAL_SECONDS = 15.0


@dataclass(frozen=True)
class HeartbeatEvent:
    stage: str
    sequence: int
    elapsed_seconds: float
    interval_seconds: float
    silent: bool = True


BeatCallback = Callable[[HeartbeatEvent], None]


def _write_heartbeat_file(path: Path, event: HeartbeatEvent) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "stage": event.stage,
            "sequence": event.sequence,
            "elapsed_seconds": round(event.elapsed_seconds, 3),
            "interval_seconds": event.interval_seconds,
            "silent": True,
            "pid": __import__("os").getpid(),
        }
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(payload, separators=(",", ":")) + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


class StageHeartbeatHook:
    """Synchronous 15-second stage heartbeat hook (no background process)."""

    def __init__(
        self,
        *,
        interval_seconds: float = HEARTBEAT_INTERVAL_SECONDS,
        clock: Callable[[], float] | None = None,
        on_beat: BeatCallback | None = None,
        heartbeat_file: Path | None = None,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("Heartbeat interval must be positive")
        self.interval_seconds = float(interval_seconds)
        self._clock = clock or time.monotonic
        self._on_beat = on_beat
        self._heartbeat_file = heartbeat_file
        self._stage: str = ""
        self._stage_started_at: float = 0.0
        self._next_due_at: float = 0.0
        self._sequence: int = 0
        self._active: bool = False

    @property
    def sequence(self) -> int:
        return self._sequence

    @property
    def active(self) -> bool:
        return self._active

    def start_stage(self, stage: str) -> None:
        now = float(self._clock())
        self._stage = str(stage or "stage")
        self._stage_started_at = now
        self._next_due_at = now + self.interval_seconds
        self._sequence = 0
        self._active = True

    def checkpoint(self, stage: str | None = None) -> bool:
        """Emit a silent beat once the 15-second interval elapses; returns True on beat."""
        if not self._active:
            self.start_stage(stage or "stage")
        now = float(self._clock())
        if now < self._next_due_at:
            return False
        self._sequence += 1
        event = HeartbeatEvent(
            stage=stage or self._stage,
            sequence=self._sequence,
            elapsed_seconds=max(0.0, now - self._stage_started_at),
            interval_seconds=self.interval_seconds,
        )
        # Advance from the beat instant; skipped intervals never burst.
        self._next_due_at = now + self.interval_seconds
        if self._on_beat is not None:
            self._on_beat(event)
        if self._heartbeat_file is not None:
            _write_heartbeat_file(self._heartbeat_file, event)
        return True

    def finish_stage(self) -> dict[str, object]:
        snapshot = {
            "stage": self._stage,
            "beats": self._sequence,
            "active": False,
            "interval_seconds": self.interval_seconds,
            "silent": True,
        }
        self._active = False
        return snapshot

    def snapshot(self) -> dict[str, object]:
        return {
            "stage": self._stage,
            "beats": self._sequence,
            "active": self._active,
            "interval_seconds": self.interval_seconds,
            "silent": True,
        }


__all__ = [
    "HEARTBEAT_INTERVAL_SECONDS",
    "HeartbeatEvent",
    "StageHeartbeatHook",
]

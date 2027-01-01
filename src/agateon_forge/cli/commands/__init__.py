"""CLI command adapters: argument parsing and output formatting only."""

from __future__ import annotations

from .control import (
    handle_pause_stop,
    handle_resume,
    handle_revise,
    handle_run,
    handle_user_status,
)
from .knowledge import handle_protocol, handle_setup_host, handle_skill
from .lifecycle import handle_doctor, handle_install, handle_upgrade, handle_vendor
from .settlement import handle_bootstrap, handle_settle
from .runtime import (
    run_connector,
    run_hygiene,
    run_loop,
    run_proto,
    run_proto_passthrough,
)

__all__ = [
    "handle_bootstrap",
    "handle_doctor",
    "handle_install",
    "handle_pause_stop",
    "handle_protocol",
    "handle_resume",
    "handle_settle",
    "handle_revise",
    "handle_run",
    "handle_setup_host",
    "handle_skill",
    "handle_upgrade",
    "handle_user_status",
    "handle_vendor",
    "run_connector",
    "run_hygiene",
    "run_loop",
    "run_proto",
    "run_proto_passthrough",
]

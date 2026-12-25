"""Standalone local reference host for AI-oriented A2A v0.4.

The host closes the loop the shipped library, template and MCP bridge leave
open: a received Experience Packet is stored in a local SQLite quarantine and
answered ``status: isolated``; a local command can then absorb it into a
scope, run a deterministic local verification hook, and roll the change back
in one step if the check fails or a human asks for it.

Modules
-------

``reference_host.receiver``
    HTTP receive path. Reuses ``ai_oriented_a2a.transport.make_server`` and
    the library's content-policy, negotiation-guard and validation helpers.
    Receiving never absorbs.

``reference_host.store``
    SQLite state (``<state_dir>/host.db``, WAL) with an append-only audit log.

``reference_host.checks``
    Deterministic local verification hook over a fixed fixture. Local
    verification only: not evidence of a real-task benefit.

``reference_host.gate``
    Explicit ``absorb`` and ``rollback``, plus the Absorption Result builder.

``reference_host.__main__``
    The ``python -m reference_host`` command line interface.

This host is not adoption evidence. See ``reference_host/README.md``.
"""

from __future__ import annotations

from .checks import RecoveryPolicy, baseline_policy, default_check, timeout_recovery_check
from .gate import GateError, absorb, build_absorption_result, rollback
from .receiver import ReferenceReceiver, build_server, serve
from .store import HostStore, StoreError

__all__ = [
    "GateError",
    "HostStore",
    "RecoveryPolicy",
    "ReferenceReceiver",
    "StoreError",
    "absorb",
    "baseline_policy",
    "build_absorption_result",
    "build_server",
    "default_check",
    "rollback",
    "serve",
    "timeout_recovery_check",
]

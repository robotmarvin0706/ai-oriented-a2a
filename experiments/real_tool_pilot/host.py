"""The deterministic rule host of the stage 3 real-tool pilot.

The host is the existing deterministic rule host of the earlier experiments,
extended for the real SQLite tool: it holds a retry ``Policy``, a store of
received packets and the host accounting-token convention.  No hosted model is
called (pre-registration O8).

Two things are frozen here and recorded in ``IMPLEMENTATION_CHOICES.md`` and
in the manifest:

- the starting policy is constructed explicitly as
  ``Policy(backoff=False, base_backoff_ms=0, max_attempts=1, drop_stale_partials=False)``
  (pre-registration 4.2).  The earlier host's default helper is *not* used:
  it returns 200 ms / 3 attempts, which is not the registered starting
  policy;
- the host accounting-token convention is ``approx_tokens`` of
  ``experiments.timeout_recovery.host`` (UTF-8 bytes / 4) applied to the exact
  messages charged to the host: the task state, the packet context the host
  carries, the policy check and the gate.  ``provider_tokens`` is 0 and
  ``spend_cny`` is 0 because no hosted-model call is made.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from experiments.timeout_recovery.host import Policy, approx_tokens, stable_int

#: The explicitly constructed starting policy of both arms (pre-registration 4.2).
STARTING_POLICY = Policy(
    backoff=False,
    base_backoff_ms=0,
    max_attempts=1,
    drop_stale_partials=False,
)

#: The frozen policy dictionaries of both arms, recorded in the manifest.
STARTING_POLICY_DICT: Dict[str, Any] = {
    "backoff": False,
    "base_backoff_ms": 0,
    "max_attempts": 1,
    "drop_stale_partials": False,
}

#: The accounting convention recorded in the manifest.
ACCOUNTING_CONVENTION = "approx_tokens = UTF-8 bytes / 4 (experiments.timeout_recovery.host.approx_tokens)"

#: No hosted-model call is made, so provider tokens and paid spend are zero.
PROVIDER_TOKENS = 0
SPEND_CNY = 0

#: The messages charged to the host accounting tokens (pre-registration 7.2).
ACCOUNTED_MESSAGES = (
    "task_state",
    "packet_context",
    "policy_check",
    "gate",
)


def starting_policy() -> Policy:
    """A fresh copy of the explicitly constructed starting policy."""
    return deepcopy(STARTING_POLICY)


def policy_dict(policy: Policy) -> Dict[str, Any]:
    """The four frozen retry-policy fields of a policy object."""
    return {
        "backoff": bool(policy.backoff),
        "base_backoff_ms": int(policy.base_backoff_ms),
        "max_attempts": None if policy.max_attempts is None else int(policy.max_attempts),
        "drop_stale_partials": bool(policy.drop_stale_partials),
    }


def policy_label(policy: Policy) -> str:
    """Short human-readable label of a policy (used in notes and reports)."""
    backoff = f"exp{int(policy.base_backoff_ms)}ms" if policy.backoff else "none"
    attempts = "unbounded" if policy.max_attempts is None else str(int(policy.max_attempts))
    return (
        f"backoff={backoff},max_attempts={attempts},"
        f"drop_stale={bool(policy.drop_stale_partials)}"
    )


@dataclass
class StoredPacket:
    """One packet the receiver holds, with the time it was received."""

    packet_id: str
    packet: Dict[str, Any]
    sha256: str
    received_seq: int
    received_at_ms: float
    expired: bool = False
    removed: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return {
            "packet_id": self.packet_id,
            "sha256": self.sha256,
            "received_seq": self.received_seq,
            "received_at_ms": round(self.received_at_ms, 3),
            "expired": self.expired,
            "removed": self.removed,
        }


@dataclass
class HostAccounting:
    """Host accounting tokens of one task, by accounted message."""

    task_state: int = 0
    packet_context: int = 0
    policy_check: int = 0
    gate: int = 0
    provider_tokens: int = 0
    spend_cny: float = 0.0

    @property
    def total(self) -> int:
        return self.task_state + self.packet_context + self.policy_check + self.gate

    def as_dict(self) -> Dict[str, Any]:
        return {
            "task_state": self.task_state,
            "packet_context": self.packet_context,
            "policy_check": self.policy_check,
            "gate": self.gate,
            "total": self.total,
            "provider_tokens": self.provider_tokens,
            "spend_cny": self.spend_cny,
        }


@dataclass
class PilotHost:
    """The deterministic rule host of one arm of the pilot.

    ``policy`` is what the tool loop uses.  ``packets`` is the store of
    received packets; the newest received packet is the active one.  The host
    never negotiates: there is no negotiation message, no ``negotiation_id``,
    no guard round and no judge (pre-registration O9).
    """

    arm: str
    policy: Policy = field(default_factory=starting_policy)
    packets: List[StoredPacket] = field(default_factory=list)
    active_packet_id: Optional[str] = None
    _seq: int = 0

    # -- packet store ------------------------------------------------------

    def store_packet(self, packet: Dict[str, Any], sha256: str, now_ms: float) -> StoredPacket:
        """Store a received packet; the newest received packet becomes active."""
        self._seq += 1
        stored = StoredPacket(
            packet_id=str(packet.get("id")),
            packet=deepcopy(packet),
            sha256=sha256,
            received_seq=self._seq,
            received_at_ms=now_ms,
        )
        self.packets.append(stored)
        self.active_packet_id = stored.packet_id
        return stored

    def active_packet(self) -> Optional[StoredPacket]:
        """The newest received packet that has not been removed."""
        for stored in reversed(self.packets):
            if not stored.removed:
                return stored
        return None

    def stored_packets(self) -> List[StoredPacket]:
        """All stored packets that have not been removed."""
        return [p for p in self.packets if not p.removed]

    # -- accounting --------------------------------------------------------

    def task_state_message(self, task: Dict[str, Any]) -> Dict[str, Any]:
        """The task state the host carries for one task."""
        return {
            "tool": "sqlite_write_lock",
            "task_id": task.get("task_id"),
            "seed": task.get("seed"),
            "index": task.get("index"),
            "hold_ms": task.get("hold_ms"),
            "deadline_ms": task.get("deadline_ms"),
            "row": {"id": task.get("row_id"), "payload": task.get("row_payload")},
        }

    def packet_context_message(self) -> Optional[Dict[str, Any]]:
        """The packet context the host carries: the active packet's policy."""
        stored = self.active_packet()
        if stored is None:
            return None
        content = stored.packet.get("content")
        policy = content.get("recovery_policy") if isinstance(content, dict) else None
        return {
            "packet_id": stored.packet_id,
            "recovery_policy": policy,
        }

    def policy_check_message(self, policy: Policy) -> Dict[str, Any]:
        """The policy check the host runs before the task."""
        return {"policy": policy_dict(policy), "label": policy_label(policy)}

    def account_task(self, task: Dict[str, Any], policy: Policy, gate_tokens: int = 0) -> HostAccounting:
        """Host accounting tokens of one task under the frozen convention."""
        acc = HostAccounting()
        acc.task_state = approx_tokens(self.task_state_message(task))
        context = self.packet_context_message()
        acc.packet_context = approx_tokens(context) if context is not None else 0
        acc.policy_check = approx_tokens(self.policy_check_message(policy))
        acc.gate = int(gate_tokens)
        acc.provider_tokens = PROVIDER_TOKENS
        acc.spend_cny = float(SPEND_CNY)
        return acc


def bootstrap_seed(phase: str, contrast: str) -> int:
    """The frozen bootstrap RNG seed of one phase and contrast.

    ``stable_int("rtp-bootstrap", phase, contrast)``: the same resample draws
    are used for every arm and every contrast of a phase (pre-registration 7).
    """
    return stable_int("rtp-bootstrap", phase, contrast)


__all__ = [
    "ACCOUNTED_MESSAGES",
    "ACCOUNTING_CONVENTION",
    "HostAccounting",
    "PROVIDER_TOKENS",
    "PilotHost",
    "SPEND_CNY",
    "STARTING_POLICY",
    "STARTING_POLICY_DICT",
    "StoredPacket",
    "bootstrap_seed",
    "policy_dict",
    "policy_label",
    "starting_policy",
]

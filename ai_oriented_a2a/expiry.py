"""The machine-checkable ``expiry`` predicate ``tool-version/0`` (SPEC §2).

Non-normative, host-side helpers (no wire format, no new fields, no method
layer): the object grammar is declared in
``schema/experience-packet.schema.json`` and restated in SPEC §2, and this
module mirrors the receiver semantics used by ``experiments/expiry/sim.py``
(``docs/PREREG_EXPIRY.md`` §6.1) so a host and the experiment agree bit for
bit. Standard library only.

The only evaluable object is::

    {"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": "v1"}

``expiry_evaluable(expiry) -> bool``
    ``True`` only for that shape: ``expiry`` is a JSON object, ``convention``
    is exactly ``tool-version/0``, ``tool`` is exactly ``web_search`` (the one
    tool whose version this convention knows how to observe) and
    ``tool_version_neq`` is a string, the empty string included. Anything else
    -- a non-object, another convention, a missing or non-string field, a
    different tool -- is not evaluable.

``expiry_expired(expiry, observed_tool_version) -> bool | None``
    ``True`` when the packet is expired for a receiver that currently observes
    ``observed_tool_version`` for the tool, ``False`` when it is still valid,
    and ``None`` when the object is not evaluable. ``None`` means the predicate
    never fires; it is not an error, and a receiver MUST NOT reject a packet
    because of it (SPEC §2): such a packet is treated as never expiring.
"""

from __future__ import annotations

from typing import Any, Optional

#: The only ``expiry.convention`` value this receiver can evaluate.
EXPIRY_CONVENTION = "tool-version/0"

#: The only tool whose observed version string this convention names.
EXPIRY_TOOL = "web_search"


def expiry_evaluable(expiry: Any) -> bool:
    """Is the ``tool-version/0`` predicate evaluable at all? (never raises)"""
    if not isinstance(expiry, dict):
        return False
    if expiry.get("convention") != EXPIRY_CONVENTION:
        return False
    if expiry.get("tool") != EXPIRY_TOOL:
        return False
    return isinstance(expiry.get("tool_version_neq"), str)


def expiry_expired(expiry: Any, observed_tool_version: str) -> Optional[bool]:
    """``True`` expired, ``False`` valid, ``None`` not evaluable (never fires)."""
    if not expiry_evaluable(expiry):
        return None
    return observed_tool_version != expiry["tool_version_neq"]

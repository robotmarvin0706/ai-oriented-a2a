"""Host-local cost-guardrail experiment (implementation of docs/PREREG_COST_GUARD.md).

Non-normative. This package adds a post-install cost watch on top of the
existing harm-stress simulation. It does not modify the committed
``experiments/harm_stress/`` modules or any existing result file.
"""

from __future__ import annotations

__all__ = ["sim"]

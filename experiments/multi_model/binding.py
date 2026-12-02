"""Bind one pinned model into the unchanged experiment-4 modules.

``docs/PREREG_MULTI_MODEL.md`` §4.3 and §9.3 reuse the experiment-4 runner
(``experiments/llm_host/``) rather than fork it, so that its published
artifacts, its request bytes and its replay stay byte-identical. The
experiment-4 modules read their model constants at call time, from module
globals, so a model can be bound by assigning those globals for the duration of
one call and restoring them afterwards. That is all ``bind_model`` does:

- ``experiments.llm_host.stream``: ``LLM_MODEL_ID`` and ``HOST_MODEL_NAME``
  (the honest, mismatched and forged claims, and the eligibility check);
- ``experiments.llm_host.model``: ``MODEL_ID`` and ``HOST_MODEL_NAME`` (the
  request body, the key/model check and the response check) and
  ``RecordedModel.name`` (the name recorded beside the calls);
- ``experiments.llm_host.run``: ``MODEL_ID`` (the preflight check);
- ``experiments.llm_host.analysis``: ``stable_int``, wrapped so that the
  bootstrap seed of model ``M`` is ``stable_int("llmhost-bootstrap", M,
  contrast)`` (§12) instead of experiment 4's seed.

The binding is process-local, non-reentrant and restored on exit, also when the
block raises: opening a nested binding raises ``RuntimeError`` instead of
silently interleaving two models. The model ids themselves are validated by
``experiments.multi_model.config.check_model``.

Non-normative: this module is not part of ``SPEC.md`` or of the wire protocol.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Any, Iterator, List, Optional, Tuple

from experiments.llm_host import analysis as host_analysis
from experiments.llm_host import model as host_model
from experiments.llm_host import run as host_run
from experiments.llm_host import stream as host_stream
from experiments.timeout_recovery import host as rule_host

from .config import check_model, host_model_name

__all__ = ["bind_model", "current_model"]

#: One binding per process: the wrapped attributes are module globals.
BIND_LOCK = threading.Lock()

#: The model bound by the innermost active ``bind_model``, or ``None``.
_CURRENT: List[Optional[str]] = [None]

BOOTSTRAP_PART = "llmhost-bootstrap"


def current_model() -> Optional[str]:
    """The model currently bound in this process, or ``None`` (``PREREG_MULTI_MODEL.md`` §4.3)."""
    return _CURRENT[0]


def _patched_attributes(model_id: str) -> List[Tuple[Any, str, Any]]:
    """``(holder, attribute, value)`` triples the binding assigns (§4.3, §12)."""
    name = host_model_name(model_id)
    return [
        (host_stream, "LLM_MODEL_ID", model_id),
        (host_stream, "HOST_MODEL_NAME", name),
        (host_model, "MODEL_ID", model_id),
        (host_model, "HOST_MODEL_NAME", name),
        (host_model.RecordedModel, "name", name),
        (host_run, "MODEL_ID", model_id),
    ]


def _bootstrap_stable_int(original: Any, model_id: str) -> Any:
    """``stable_int`` of the analysis module, reseeded per model (§12).

    A ``("llmhost-bootstrap", contrast)`` call becomes
    ``("llmhost-bootstrap", model_id, contrast)``; every other call is delegated
    unchanged, so experiment 4's other seeds are untouched.
    """

    def bound_stable_int(*parts: Any, **kwargs: Any) -> int:
        if parts and parts[0] == BOOTSTRAP_PART:
            return original(BOOTSTRAP_PART, model_id, *parts[1:], **kwargs)
        return original(*parts, **kwargs)

    return bound_stable_int


@contextmanager
def bind_model(model_id: str) -> Iterator[str]:
    """Bind ``model_id`` for the duration of the ``with`` block, then restore.

    Yields the model id. Every patched attribute is restored in ``finally``, so
    an exception inside the block leaves the experiment-4 modules exactly as
    they were. A nested (or concurrent) call raises ``RuntimeError``.
    """
    bound = check_model(model_id)
    if not BIND_LOCK.acquire(blocking=False):
        raise RuntimeError(
            "bind_model is not reentrant: a binding is already active in this process"
        )
    patched = _patched_attributes(bound)
    saved: List[Tuple[Any, str, Any]] = [
        (holder, attribute, getattr(holder, attribute)) for holder, attribute, _ in patched
    ]
    original_stable_int = rule_host.stable_int
    try:
        for holder, attribute, value in patched:
            setattr(holder, attribute, value)
        host_analysis.stable_int = _bootstrap_stable_int(original_stable_int, bound)
        _CURRENT[0] = bound
        yield bound
    finally:
        _CURRENT[0] = None
        host_analysis.stable_int = original_stable_int
        for holder, attribute, value in saved:
            setattr(holder, attribute, value)
        BIND_LOCK.release()

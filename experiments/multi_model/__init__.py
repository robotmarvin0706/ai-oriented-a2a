"""Experiment 5 runner: three pinned models, one shared ledger.

Implements ``docs/PREREG_MULTI_MODEL.md`` (pull request #98, merge commit
``e51d3b29eb8a5c7b822d2f527f4126b0593383c0``). Non-normative: nothing here is
part of ``SPEC.md`` or of the wire protocol.

The runner reuses ``experiments/llm_host/`` (experiment 4) unchanged: its
modules, its request bytes, its streams and its analysis stay byte-identical,
and the experiment-4 published artifacts and replay are not touched. This
package only pins the three model ids of the prereg, binds them into the
experiment-4 modules for the duration of a call (``binding``) and prices a call
with the frozen table of §13 (``config``).

This package makes no model call unless its command line is run by the
maintainer with the keys in the environment.
"""

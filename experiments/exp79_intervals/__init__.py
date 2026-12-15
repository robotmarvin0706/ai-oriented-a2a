"""B2 interval analysis for experiments 7, 8 and 9.

The package re-reads the committed main-run JSON files of the three
experiments, recomputes every pre-registered endpoint with a paired,
seed-stratified bootstrap interval over runs, and re-applies the
pre-registered decision tables with an explicit span rule.

Public entry points:

* :func:`experiments.exp79_intervals.analysis.build_report` - the full report
  as a plain dictionary (JSON-serialisable).
* :func:`experiments.exp79_intervals.analysis.render_markdown` - the Markdown
  rendering of that report.
* ``python3 -m experiments.exp79_intervals`` - writes ``intervals.json`` and
  ``INTERVALS.md`` next to this file.
"""

from __future__ import annotations

__all__ = ["analysis"]

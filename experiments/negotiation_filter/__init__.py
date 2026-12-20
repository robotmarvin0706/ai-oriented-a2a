"""Stage 2 negotiation-filter comparison (implementation package).

The frozen rules are in ``docs/PREREG_NEGOTIATION_FILTER.md`` at merge commit
``3f356b19eb9a485b14cecd10fa0b01672462e3e6``.  This package is non-normative:
it adds no wire behaviour and changes no earlier experiment module or result.

Implementation layout:

- ``cases``: deterministic cases, opaque ids and the frozen label ledger;
- ``prompts``: frozen prompts, request bytes and reply parsers;
- ``client``: the two-model client, transport rules and shared cost ledger;
- ``recording``: per-run call cache and per-arm imputed cost;
- ``sim``: D, G and J arms and the round-limit probe chains;
- ``analysis``: endpoints, bootstrap, validity checks and decision table;
- ``run`` / ``report``: runner and runner-generated report.
"""

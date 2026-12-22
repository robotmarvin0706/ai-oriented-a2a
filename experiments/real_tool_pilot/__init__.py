"""Stage 3 real-tool pilot (implementation package).

The frozen rules are in ``docs/PREREG_REAL_TOOL_PILOT.md`` (sha256
``ae3ce93400ec0db28665504d3edb335984e5af5ccbe76d087d3610b8e77d55c2``) at
baseline ``2e0efb5e09a8b0b0fc2f3423a6fc20c402510338``.  This package is
non-normative: it adds no wire behaviour, no schema field, no guard, no
repair, no selector and no negotiation arm, and it changes no earlier
experiment module or result.

Implementation layout:

- ``tool``: the real SQLite write-lock tool, the contender process, the
  attempt loop, the deadline, the observer and the success/harm rules;
- ``packets``: the frozen v1 and v2 Experience Packets, their canonical bytes
  and sha256 values, and the policy mapping;
- ``peers``: the two loopback HTTP peers, the delivery record and the pilot
  gate;
- ``host``: the deterministic rule host, the explicitly constructed starting
  policy and the host accounting-token convention;
- ``expiry_stream``: the expiry-cleanup control stream, the real schema
  migration and the C and E arms;
- ``analysis``: endpoints, the paired seed-stratified bootstrap, the V0/V1/V2
  validity checks and the section 9 decision labels;
- ``run`` / ``report``: the runner, the cost caps, the record files and the
  runner-generated report.

Run ``python3 -m experiments.real_tool_pilot.run --help``.
"""

__all__ = ["analysis", "expiry_stream", "host", "packets", "peers", "report", "run", "tool"]

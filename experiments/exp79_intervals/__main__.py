"""Entry point: ``python3 -m experiments.exp79_intervals``.

Writes ``intervals.json`` and ``INTERVALS.md`` next to this file. The output is
deterministic: the same committed inputs always produce the same bytes.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from experiments.exp79_intervals import analysis


def main() -> int:
    """Generate the two output files and print their digests."""
    json_path, md_path = analysis.write_outputs()
    for path in (json_path, md_path):
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        print(f"{path.name} sha256={digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

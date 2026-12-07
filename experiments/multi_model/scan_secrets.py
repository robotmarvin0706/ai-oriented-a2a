"""Offline secret scanner of the experiment 5 published files (§6 of the brief).

The scan is a plain substring/regex check over text: no network, no model call and
no file written. It flags the markers that must never reach a published report,
summary, trace or README:

- the provider host fragments ``aliyuncs`` and ``dashscope``, the header words
  ``Bearer`` and ``Authorization``, an API key body ``sk-``, ``api_key`` and the
  variable name ``A2A_LH_LLM_KEY``;
- a local user path ``/Users/`` and the machine label ``fannoMacBook``;
- optionally the base host of ``A2A_LH_LLM_URL``: the variable is read **only** to
  extract its host for this scan, and the value is never printed, logged or
  returned. Without the variable the scan simply skips that one check.

Nothing is ever printed from this module except the file names and the marker
labels of a hit; a printed hit is a blocking finding.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

__all__ = [
    "ENV_URL",
    "MARKERS",
    "blocked_hits",
    "env_host",
    "main",
    "scan_paths",
    "scan_text",
]

#: Read **only** to extract a host for the scan; its value is never printed.
ENV_URL = "A2A_LH_LLM_URL"

#: Marker label, pattern, and whether the pattern is a regular expression.
MARKERS: Tuple[Tuple[str, str, bool], ...] = (
    ("provider-host", "aliyuncs", False),
    ("provider-host-alt", "dashscope", False),
    ("bearer-header", r"bearer\s", True),
    ("authorization-header", r"authorization\s*:", True),
    ("api-key-body", r"(?<![A-Za-z0-9])sk-[A-Za-z0-9]", True),
    ("api-key-field", "api_key", False),
    ("api-key-variable", "a2a_lh_llm_key", False),
    ("local-user-path", "/users/", False),
    ("machine-label", "fannomacbook", False),
)

#: File suffixes the directory scan reads; source files are never scanned.
SUFFIXES = (".md", ".json", ".jsonl", ".txt")


def env_host(environ: Optional[Dict[str, str]] = None) -> Optional[str]:
    """The host of ``A2A_LH_LLM_URL``, or ``None``; the URL is not returned.

    The environment is read here, in the scanner only: the report generator never
    reads it. A value that cannot be parsed yields ``None`` rather than an error.
    """
    import os

    source = os.environ if environ is None else environ
    raw = source.get(ENV_URL)
    if not raw:
        return None
    try:
        host = urlsplit(raw).hostname
    except ValueError:
        return None
    return host or None


def blocked_hits(text: str, host: Optional[str] = None) -> List[str]:
    """The marker labels found in ``text``, in a fixed order and without duplicates."""
    hits: List[str] = []
    lowered = text.lower()
    for label, pattern, is_regex in MARKERS:
        if is_regex:
            found = bool(re.search(pattern, text, flags=re.IGNORECASE))
        else:
            found = pattern in lowered
        if found:
            hits.append(label)
    if host and host.lower() in lowered:
        hits.append("endpoint-host")
    return hits


def scan_text(text: str, host: Optional[str] = None) -> List[str]:
    """Alias of :func:`blocked_hits`, for readability in tests."""
    return blocked_hits(text, host=host)


def scan_paths(paths: Iterable[Any], host: Optional[str] = None,
               suffixes: Sequence[str] = SUFFIXES) -> List[Tuple[str, str]]:
    """``[(relative file name, marker label)]`` of every hit under ``paths``.

    A directory is walked in sorted order and only files with one of ``suffixes``
    are read, so the scan of the same tree always reports the same list.
    """
    findings: List[Tuple[str, str]] = []
    for entry in paths:
        path = Path(entry)
        if path.is_dir():
            candidates = sorted(child for child in path.rglob("*")
                                if child.is_file() and child.suffix in suffixes)
        else:
            candidates = [path]
        for candidate in candidates:
            try:
                text = candidate.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for label in blocked_hits(text, host=host):
                findings.append((candidate.name, label))
    return findings


def build_parser() -> argparse.ArgumentParser:
    """The parser of ``python3 -m experiments.multi_model.scan_secrets``."""
    parser = argparse.ArgumentParser(
        prog="python3 -m experiments.multi_model.scan_secrets",
        description="Offline scan of the published experiment 5 files for secrets, "
                    "provider hosts, local paths and machine labels.",
    )
    parser.add_argument("paths", nargs="+", type=Path,
                        help="files or directories to scan")
    parser.add_argument("--no-env", action="store_true",
                        help="do not read the endpoint host from the environment")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Exit 0 when the tree is clean, 1 when a marker was found, 2 on a usage error.

    Only file names and marker labels are printed: the endpoint URL and its host
    are never echoed.
    """
    args = build_parser().parse_args(argv)
    host = None if args.no_env else env_host()
    findings = scan_paths(args.paths, host=host)
    for name, label in findings:
        print(name + ": " + label, file=sys.stderr)
    print(str(len(findings)) + " finding(s)", file=sys.stdout)
    return 1 if findings else 0


if __name__ == "__main__":  # pragma: no cover - CLI
    raise SystemExit(main())

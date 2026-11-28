"""Tests for the one-command MCP packet-exchange demo (examples/mcp_packet_exchange/).

Skipped unless the optional ``mcp`` extra is installed (Python >= 3.10) at
``mcp>=2`` (pyproject: ``mcp>=2,<3``), same skip pattern as ``test_bridge.py``:
a missing or older ``mcp`` is a module skip with the reason, never a collection
error. Loopback only; the demo binds to 127.0.0.1 on free ports.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from mcp_a2a import MCP_REQUIREMENT, mcp_unavailable_reason  # noqa: E402

_reason = mcp_unavailable_reason()
if _reason is not None:
    pytest.skip(f"{_reason}; install with: pip install 'ai-oriented-a2a[mcp]' ({MCP_REQUIREMENT})", allow_module_level=True)
pytest.importorskip("jsonschema")

DEMO = REPO / "examples" / "mcp_packet_exchange" / "demo.py"
PACKET_ID = "pkt-experience-7f3a"
KEY_HINTS = ("key.pem", "sign_key", "signing.key", "a2a_sign_key.file")


def _run_demo() -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "A2A_SIGN_KEY"}
    env.pop("A2A_PEER_URL", None)
    env.pop("A2A_ALLOWED_PEERS", None)
    return subprocess.run(
        [sys.executable, str(DEMO)],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_one_command_demo_end_to_end():
    proc = _run_demo()
    out = proc.stdout
    assert proc.returncode == 0, f"stdout:\n{out}\nstderr:\n{proc.stderr}"
    assert "send_packet" in out
    assert PACKET_ID in out
    assert "Absorption Result" in out
    assert any(status in out for status in ("isolated", "absorbed", "rejected"))
    assert "report_absorption" in out
    assert ("result_ack" in out) or ("ack" in out)
    combined = out + proc.stderr
    assert "not for production" in combined
    assert "ephemeral" in combined
    # the key material itself must never be printed
    assert "A2A_SIGN_KEY=" not in combined
    assert len(proc.stdout.splitlines()) < 100


def test_demo_does_not_write_a_key_file():
    proc = _run_demo()
    assert proc.returncode == 0
    status = subprocess.run(
        ["git", "status", "--porcelain", "-uall"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=30,
    )
    if status.returncode != 0:  # no git in some sandboxes
        pytest.skip("git status unavailable")
    for line in status.stdout.splitlines():
        path = line.split(maxsplit=1)[-1].strip().strip('"').lower()
        assert not any(hint in path for hint in KEY_HINTS), line
        assert not path.endswith((".pem", ".key")), line

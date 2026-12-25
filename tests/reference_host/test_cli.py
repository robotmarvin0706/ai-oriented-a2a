"""Command line interface: JSON on stdout, loopback only, local-only absorb."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import DEMO_PACKET, FIXTURES, REGRESSION_PACKET, REPO

from reference_host.__main__ import build_parser, main


def _run(args, **kwargs):
    """Run ``python -m reference_host`` and return (exit code, stdout, stderr)."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-m", "reference_host"] + list(args),
        cwd=str(REPO),
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        **kwargs,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _json(stdout: str):
    return json.loads(stdout)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for_port(port: int, proc: subprocess.Popen, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("host exited with code %s" % (proc.returncode,))
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError("host did not listen on port %d" % (port,))


@pytest.fixture()
def running_host(tmp_path: Path):
    """A host subprocess on 127.0.0.1 with its own state directory."""
    state_dir = tmp_path / "state"
    port = _free_port()
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "reference_host",
            "serve",
            "--port",
            str(port),
            "--state-dir",
            str(state_dir),
        ],
        cwd=str(REPO),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
    )
    try:
        _wait_for_port(port, proc)
        yield {"url": "http://127.0.0.1:%d" % (port,), "state_dir": state_dir, "proc": proc}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def test_parser_accepts_the_conformance_flags():
    parser = build_parser()
    args = parser.parse_args(
        [
            "serve",
            "--port",
            "18010",
            "--state-dir",
            "/tmp/x",
            "--sign-key",
            "secret",
            "--replay-window",
            "600",
            "--core-constraint",
            "no parameter_delta",
            "--core-constraint",
            "web_search allowed",
            "--max-rounds",
            "5",
        ]
    )
    assert args.port == 18010
    assert args.state_dir == "/tmp/x"
    assert args.sign_key == "secret"
    assert args.replay_window == 600.0
    assert args.core_constraint == ["no parameter_delta", "web_search allowed"]
    assert args.max_rounds == 5


def test_parser_requires_a_subcommand():
    assert main([]) == 2


def test_parser_has_every_documented_subcommand():
    parser = build_parser()
    for name in (
        "serve",
        "demo-send",
        "list",
        "show",
        "absorb",
        "rollback",
        "status",
        "audit",
    ):
        assert name in parser._subparsers._group_actions[0].choices


# ---------------------------------------------------------------------------
# End-to-end loop
# ---------------------------------------------------------------------------


def test_end_to_end_loop(running_host, tmp_path):
    state_dir = str(running_host["state_dir"])

    code, out, err = _run(["demo-send", "--url", running_host["url"]])
    assert code == 0, err
    reply = _json(out)
    assert reply["status"] == "isolated"
    assert reply["reason"].strip()
    packet_id = reply["packet_ref"]

    code, out, err = _run(["list", "--state-dir", state_dir])
    assert code == 0, err
    listing = _json(out)
    assert listing["count"] == 1
    assert listing["packets"][0]["packet_id"] == packet_id
    assert listing["packets"][0]["state"] == "quarantined"

    code, out, err = _run(["show", packet_id, "--state-dir", state_dir])
    assert code == 0, err
    shown = _json(out)
    assert shown["packet"]["packet_id"] == packet_id
    assert shown["deltas"] == []
    assert [e["event"] for e in shown["audit"]] == ["quarantined"]

    code, out, err = _run(
        ["absorb", packet_id, "--scope", "timeout_handling", "--state-dir", state_dir]
    )
    assert code == 0, err
    absorbed = _json(out)
    assert absorbed["status"] == "absorbed"
    delta_id = absorbed["delta_id"]

    code, out, err = _run(["status", "--state-dir", state_dir])
    assert code == 0, err
    status = _json(out)
    assert status["deltas"]["active"][0]["delta_id"] == delta_id
    assert status["packets"]["by_state"] == {"absorbed": 1}

    code, out, err = _run(
        ["rollback", delta_id, "--reason", "manual check", "--state-dir", state_dir]
    )
    assert code == 0, err
    rolled = _json(out)
    assert rolled["status"] == "rolled_back"
    assert rolled["restored_verified"] is True

    code, out, err = _run(["audit", "--state-dir", state_dir])
    assert code == 0, err
    events = [e["event"] for e in _json(out)["events"]]
    assert events == ["quarantined", "applied_pending_check", "absorbed", "rolled_back"]


def test_demo_send_accepts_a_packet_path(running_host):
    code, out, err = _run(
        [
            "demo-send",
            "--url",
            running_host["url"],
            "--packet",
            str(REGRESSION_PACKET),
        ]
    )
    assert code == 0, err
    assert _json(out)["status"] == "isolated"


def test_absorb_of_an_unknown_packet_exits_non_zero(tmp_path):
    code, out, err = _run(
        ["absorb", "pkt-nope", "--scope", "s", "--state-dir", str(tmp_path / "state")]
    )
    assert code == 1
    assert out == ""
    assert "no quarantined packet" in err


def test_absorb_of_a_failing_packet_exits_non_zero(running_host):
    state_dir = str(running_host["state_dir"])
    _run(["demo-send", "--url", running_host["url"]])
    code, out, err = _run(
        [
            "absorb",
            "pkt-refhost-timeout-recovery-001",
            "--scope",
            "timeout_handling",
            "--state-dir",
            state_dir,
        ]
    )
    assert code == 0, err

    code, out, err = _run(
        [
            "demo-send",
            "--url",
            running_host["url"],
            "--packet",
            str(REGRESSION_PACKET),
        ]
    )
    assert code == 0, err
    code, out, err = _run(
        [
            "absorb",
            "pkt-refhost-regression-001",
            "--scope",
            "timeout_handling",
            "--state-dir",
            state_dir,
        ]
    )
    assert code == 1
    result = _json(out)
    assert result["status"] == "rejected"
    assert result["restored_verified"] is True


def test_rollback_of_an_unknown_delta_exits_non_zero(tmp_path):
    code, out, err = _run(
        [
            "rollback",
            "delta-nope",
            "--reason",
            "manual check",
            "--state-dir",
            str(tmp_path / "state"),
        ]
    )
    assert code == 1
    assert "unknown delta_id" in err


def test_rollback_without_a_reason_is_refused(tmp_path):
    code, out, err = _run(
        ["rollback", "delta-1", "--reason", "  ", "--state-dir", str(tmp_path / "state")]
    )
    assert code == 1
    assert "non-empty reason" in err


def test_show_of_an_unknown_packet_exits_non_zero(tmp_path):
    code, out, err = _run(["show", "pkt-nope", "--state-dir", str(tmp_path / "state")])
    assert code == 1
    assert "no packet with id" in err


def test_list_on_an_empty_state_dir(tmp_path):
    code, out, err = _run(["list", "--state-dir", str(tmp_path / "state")])
    assert code == 0, err
    assert _json(out)["count"] == 0


def test_status_on_an_empty_state_dir(tmp_path):
    code, out, err = _run(["status", "--state-dir", str(tmp_path / "state")])
    assert code == 0, err
    status = _json(out)
    assert status["packets"]["total"] == 0
    assert status["deltas"]["total"] == 0
    assert status["audit_events"] == 0


def test_audit_on_an_empty_state_dir(tmp_path):
    code, out, err = _run(["audit", "--state-dir", str(tmp_path / "state")])
    assert code == 0, err
    assert _json(out)["events"] == []


def test_every_subcommand_prints_json(running_host, tmp_path):
    state_dir = str(running_host["state_dir"])
    _run(["demo-send", "--url", running_host["url"]])
    for args in (
        ["list", "--state-dir", state_dir],
        ["show", "pkt-refhost-timeout-recovery-001", "--state-dir", state_dir],
        ["status", "--state-dir", state_dir],
        ["audit", "--state-dir", state_dir],
    ):
        code, out, err = _run(args)
        assert code == 0, err
        json.loads(out)


# ---------------------------------------------------------------------------
# Persistence across a restart
# ---------------------------------------------------------------------------


def test_state_survives_a_host_restart(tmp_path):
    state_dir = tmp_path / "state"
    port = _free_port()
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")

    def start():
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "reference_host",
                "serve",
                "--port",
                str(port),
                "--state-dir",
                str(state_dir),
            ],
            cwd=str(REPO),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        _wait_for_port(port, proc)
        return proc

    proc = start()
    try:
        code, out, err = _run(["demo-send", "--url", "http://127.0.0.1:%d" % (port,)])
        assert code == 0, err
        packet_id = _json(out)["packet_ref"]
        code, out, err = _run(
            ["absorb", packet_id, "--scope", "timeout_handling", "--state-dir", str(state_dir)]
        )
        assert code == 0, err
        delta_id = _json(out)["delta_id"]
    finally:
        proc.terminate()
        proc.wait(timeout=10)

    # A fresh process reads the same state back from disk.
    code, out, err = _run(["status", "--state-dir", str(state_dir)])
    assert code == 0, err
    status = _json(out)
    assert status["deltas"]["active"][0]["delta_id"] == delta_id
    assert status["packets"]["by_state"] == {"absorbed": 1}
    assert status["policies"][0]["scope"] == "timeout_handling"

    code, out, err = _run(["audit", "--state-dir", str(state_dir)])
    assert code == 0, err
    assert [e["event"] for e in _json(out)["events"]] == [
        "quarantined",
        "applied_pending_check",
        "absorbed",
    ]

    # The restarted host still answers, and the packet is still there.
    proc = start()
    try:
        code, out, err = _run(["list", "--state-dir", str(state_dir)])
        assert code == 0, err
        assert _json(out)["packets"][0]["packet_id"] == packet_id
        code, out, err = _run(
            ["rollback", delta_id, "--reason", "after restart", "--state-dir", str(state_dir)]
        )
        assert code == 0, err
        assert _json(out)["status"] == "rolled_back"
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_serve_binds_loopback_only(running_host):
    """The host listens on 127.0.0.1, not on every interface."""
    port = int(running_host["url"].rsplit(":", 1)[1])
    # The loopback port is taken by the host, so a second bind fails.
    with socket.socket() as sock:
        with pytest.raises(OSError):
            sock.bind(("127.0.0.1", port))
    # The host answers on loopback.
    with socket.create_connection(("127.0.0.1", port), timeout=5):
        pass


def test_build_server_binds_loopback_only(tmp_path):
    from reference_host.receiver import build_server
    from reference_host.store import HostStore

    store = HostStore(tmp_path / "state")
    server = build_server(store, port=0)
    try:
        assert server.server_address[0] == "127.0.0.1"
    finally:
        server.server_close()
        store.close()


def test_demo_packet_fixture_is_schema_valid():
    jsonschema = pytest.importorskip("jsonschema")
    referencing = pytest.importorskip("referencing")
    schema_dir = REPO / "schema"
    resources = []
    for path in schema_dir.glob("*.schema.json"):
        contents = json.loads(path.read_text(encoding="utf-8"))
        resource = referencing.Resource.from_contents(contents)
        resources.append((path.name, resource))
        if contents.get("$id"):
            resources.append((contents["$id"], resource))
    registry = referencing.Registry().with_resources(resources)
    validator = jsonschema.Draft202012Validator(
        json.loads((schema_dir / "experience-packet.schema.json").read_text(encoding="utf-8")),
        registry=registry,
    )
    for path in sorted(FIXTURES.glob("demo_packet_*.json")):
        validator.validate(json.loads(path.read_text(encoding="utf-8")))
    assert DEMO_PACKET.exists()

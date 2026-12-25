"""Shared fixtures for the reference host tests.

Everything here is loopback only: the HTTP tests start the host on
``127.0.0.1`` with an ephemeral port and talk to it with
``ai_oriented_a2a.transport.send_message``.
"""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from reference_host.checks import RecoveryPolicy  # noqa: E402
from reference_host.receiver import build_server  # noqa: E402
from reference_host.store import HostStore  # noqa: E402

FIXTURES = REPO / "reference_host" / "fixtures"
SCHEMA_DIR = REPO / "schema"

DEMO_PACKET = FIXTURES / "demo_packet_timeout_recovery.json"
REGRESSION_PACKET = FIXTURES / "demo_packet_regression.json"
NO_PARAMS_PACKET = FIXTURES / "demo_packet_no_params.json"


def load_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def demo_packet(**overrides: Any) -> Dict[str, Any]:
    packet = load_json(DEMO_PACKET)
    packet.update(overrides)
    return packet


def regression_packet(**overrides: Any) -> Dict[str, Any]:
    packet = load_json(REGRESSION_PACKET)
    packet.update(overrides)
    return packet


def no_params_packet(**overrides: Any) -> Dict[str, Any]:
    packet = load_json(NO_PARAMS_PACKET)
    packet.update(overrides)
    return packet


@pytest.fixture()
def store(tmp_path: Path) -> Iterator[HostStore]:
    host_store = HostStore(tmp_path / "state")
    try:
        yield host_store
    finally:
        host_store.close()


@pytest.fixture()
def host_factory(tmp_path: Path):
    """Start host receivers on 127.0.0.1, each with its own state directory."""
    started: List[Dict[str, Any]] = []

    def _start(
        name: str = "state",
        *,
        core_constraints: Optional[List[str]] = None,
        max_rounds: int = 3,
        sign_key: Optional[str] = None,
        replay_window: Optional[float] = None,
    ) -> Dict[str, Any]:
        state_dir = tmp_path / name
        host_store = HostStore(state_dir)
        server = build_server(
            host_store,
            port=0,
            sign_key=sign_key,
            replay_window=replay_window,
            core_constraints=core_constraints,
            max_rounds=max_rounds,
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        entry = {
            "url": "http://127.0.0.1:%d" % (server.server_address[1],),
            "store": host_store,
            "state_dir": state_dir,
            "server": server,
            "thread": thread,
        }
        started.append(entry)
        return entry

    try:
        yield _start
    finally:
        for entry in reversed(started):
            entry["server"].shutdown()
            entry["server"].server_close()
            entry["thread"].join(timeout=10)
            entry["store"].close()


@pytest.fixture()
def host(host_factory) -> Dict[str, Any]:
    """A running host receiver on 127.0.0.1 with its own state directory."""
    return host_factory("state")


@pytest.fixture()
def post(host: Dict[str, Any]):
    """POST a message to the running host and return the JSON reply."""
    from ai_oriented_a2a.transport import send_message

    def _post(msg: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
        return send_message(host["url"], msg, **kwargs)

    return _post


@pytest.fixture()
def result_validator():
    """Draft 2020-12 validator for schema/absorption-result.schema.json."""
    jsonschema = pytest.importorskip("jsonschema")
    referencing = pytest.importorskip("referencing")
    resources = []
    for path in SCHEMA_DIR.glob("*.schema.json"):
        contents = json.loads(path.read_text(encoding="utf-8"))
        resource = referencing.Resource.from_contents(contents)
        resources.append((path.name, resource))
        if contents.get("$id"):
            resources.append((contents["$id"], resource))
    registry = referencing.Registry().with_resources(resources)
    schema = json.loads(
        (SCHEMA_DIR / "absorption-result.schema.json").read_text(encoding="utf-8")
    )
    return jsonschema.Draft202012Validator(schema, registry=registry)


def audit_events(store: HostStore, packet_id: Optional[str] = None) -> List[str]:
    return [e["event"] for e in store.audit_log(packet_id)]


def good_policy() -> RecoveryPolicy:
    return RecoveryPolicy(
        backoff=True, base_backoff_ms=400, max_attempts=4, drop_stale_partials=True
    )

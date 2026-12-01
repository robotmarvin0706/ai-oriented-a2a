"""Server timeouts and handler-thread cap, in both implementations.

Covers the server-side limits of ``ai_oriented_a2a.transport`` and of the
``second_impl`` receiver: an idle read timeout between successful reads, a
wall-clock deadline for the total request duration (so a client that keeps
trickling bytes is still cut off), and a real cap on running handler threads
with drop-when-full behaviour, plus the defaults and the API compatibility of
the additions.

Every server binds ``127.0.0.1`` only, and the timeout tests use short timeouts
so nothing waits for a multi-second hang.
"""

from __future__ import annotations

import inspect
import json
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ai_oriented_a2a import transport  # noqa: E402
from ai_oriented_a2a.transport import make_server, send_message  # noqa: E402
from second_impl import a2a_core as core  # noqa: E402
from second_impl import minimal_client as mc  # noqa: E402

EXAMPLES = REPO / "examples"
READ_TIMEOUT = 0.5
REQUEST_TIMEOUT = 0.8  # wall-clock deadline; clearly shorter than TRICKLE_READ_TIMEOUT
TRICKLE_READ_TIMEOUT = 5.0  # idle limit much larger than REQUEST_TIMEOUT
TRICKLE_INTERVAL = 0.15  # one byte at a time, well inside TRICKLE_READ_TIMEOUT
KEY = "test-key"
SLACK = 5.0  # a cut connection must be closed well before this


def _absorb(msg):
    return {
        "packet_ref": msg.get("id", "unknown"),
        "status": "absorbed",
        "effect_summary": {"note": "stored as hint"},
    }


def _packet():
    return json.loads((EXAMPLES / "experience-packet.json").read_text())


def _start_ref(on_message=_absorb, **kwargs):
    """Start a reference transport server in a daemon thread; return it."""
    server = make_server(on_message, **kwargs)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _stop(server):
    server.shutdown()
    server.server_close()


def _wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _http_post_bytes(path, body):
    return (
        b"POST " + path.encode() + b" HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\n"
        b"Content-Type: application/json\r\n"
        b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
    )


def _slow_body(port, path, declared, partial=b"", wait=SLACK):
    """Send a body shorter than ``Content-Length`` and wait to be cut off.

    Returns ``(elapsed, cut)`` where ``cut`` is True when the server closed or
    reset the connection instead of answering, and False when it stayed open
    for the whole ``wait``.
    """
    sock = socket.create_connection(("127.0.0.1", port), timeout=wait)
    try:
        head = (
            "POST %s HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
            "Content-Length: %d\r\n\r\n" % (path, declared)
        ).encode()
        sock.sendall(head)
        if partial:
            sock.sendall(partial)
        started = time.monotonic()
        try:
            data = sock.recv(4096)
        except (ConnectionResetError, BrokenPipeError):
            data = b""
        except socket.timeout:
            return time.monotonic() - started, False
        return time.monotonic() - started, data == b""
    finally:
        sock.close()


def _trickle_body(port, path, declared, interval=TRICKLE_INTERVAL):
    """Send complete headers, then trickle one body byte at a time.

    Every byte arrives well inside any reasonable ``read_timeout``, so only a
    wall-clock request deadline can cut this client off. Returns
    ``(elapsed, cut)`` where ``cut`` is True when the server closed or reset the
    connection instead of answering, and False when the connection stayed open
    for the whole ``SLACK`` window.
    """
    sock = socket.create_connection(("127.0.0.1", port), timeout=SLACK)
    try:
        head = (
            "POST %s HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
            "Content-Length: %d\r\n\r\n" % (path, declared)
        ).encode()
        sock.sendall(head)
        sock.settimeout(interval)
        started = time.monotonic()
        while time.monotonic() - started < SLACK:
            try:
                sock.send(b"{")
            except (ConnectionResetError, BrokenPipeError):
                return time.monotonic() - started, True
            except socket.timeout:
                continue
            try:
                data = sock.recv(4096)
            except (ConnectionResetError, BrokenPipeError):
                return time.monotonic() - started, True
            except socket.timeout:
                continue
            return time.monotonic() - started, data == b""
        return time.monotonic() - started, False
    finally:
        sock.close()


def _drop_probe(port, path, body, wait=SLACK):
    """Send a whole request and report whether the server answered anything."""
    sock = socket.create_connection(("127.0.0.1", port), timeout=wait)
    try:
        try:
            sock.sendall(_http_post_bytes(path, body))
        except (ConnectionResetError, BrokenPipeError):
            return False
        try:
            data = sock.recv(4096)
        except (ConnectionResetError, BrokenPipeError):
            return False
        except socket.timeout:
            return True  # no answer at all within the wait: not a completed exchange
        return bool(data)
    finally:
        sock.close()


# ---------------------------------------------------------------------------
# 1. Read timeout cuts a slow body
# ---------------------------------------------------------------------------


def test_reference_read_timeout_cuts_slow_body():
    server = _start_ref(read_timeout=READ_TIMEOUT)
    try:
        port = server.server_address[1]
        partial = b'{"id": "pkt-1", "content": '
        elapsed, cut = _slow_body(port, transport.ENDPOINT, declared=400, partial=partial)
        assert cut, "the server kept a connection whose body arrived too slowly"
        assert READ_TIMEOUT * 0.5 <= elapsed < SLACK
        # Still healthy: a later well-formed request is answered normally.
        reply = send_message(f"http://127.0.0.1:{port}", _packet())
        assert reply["status"] == "absorbed"
    finally:
        _stop(server)


def test_reference_read_timeout_with_no_body_at_all():
    server = _start_ref(read_timeout=READ_TIMEOUT)
    try:
        port = server.server_address[1]
        elapsed, cut = _slow_body(port, transport.ENDPOINT, declared=200)
        assert cut
        assert elapsed < SLACK
        assert send_message(f"http://127.0.0.1:{port}", _packet())["status"] == "absorbed"
    finally:
        _stop(server)


def test_second_impl_read_timeout_cuts_slow_body():
    server, url = mc.start_in_thread(read_timeout=READ_TIMEOUT, schema=False)
    try:
        port = server.server_address[1]
        partial = b'{"id": "pkt-1", "content": '
        elapsed, cut = _slow_body(port, mc.ENDPOINT, declared=400, partial=partial)
        assert cut, "the receiver kept a connection whose body arrived too slowly"
        assert READ_TIMEOUT * 0.5 <= elapsed < SLACK
        status, body, _ = mc.post(url, _packet())
        assert status == 200
        assert body["status"] != "absorbed"
    finally:
        _stop(server)


# ---------------------------------------------------------------------------
# 2. Wall-clock request deadline cuts a trickling body
# ---------------------------------------------------------------------------


def test_reference_request_timeout_cuts_trickling_body():
    server = _start_ref(read_timeout=TRICKLE_READ_TIMEOUT, request_timeout=REQUEST_TIMEOUT)
    try:
        port = server.server_address[1]
        elapsed, cut = _trickle_body(port, transport.ENDPOINT, declared=100)
        assert cut, "the server kept a client that trickled one body byte at a time"
        # Only a wall-clock deadline can fire here: the client never pauses
        # longer than TRICKLE_INTERVAL, far below the idle read timeout.
        assert REQUEST_TIMEOUT * 0.5 <= elapsed < min(
            TRICKLE_READ_TIMEOUT * 0.5, REQUEST_TIMEOUT + 1.5
        )
        # A fast, complete request on the same server still succeeds.
        assert send_message(f"http://127.0.0.1:{port}", _packet())["status"] == "absorbed"
    finally:
        _stop(server)


def test_second_impl_request_timeout_cuts_trickling_body():
    server, url = mc.start_in_thread(
        read_timeout=TRICKLE_READ_TIMEOUT, request_timeout=REQUEST_TIMEOUT, schema=False
    )
    try:
        port = server.server_address[1]
        elapsed, cut = _trickle_body(port, mc.ENDPOINT, declared=100)
        assert cut, "the receiver kept a client that trickled one body byte at a time"
        assert REQUEST_TIMEOUT * 0.5 <= elapsed < min(
            TRICKLE_READ_TIMEOUT * 0.5, REQUEST_TIMEOUT + 1.5
        )
        status, body, _ = mc.post(url, _packet())
        assert status == 200
        assert body["status"] != "absorbed"
    finally:
        _stop(server)


@pytest.mark.parametrize("impl", ["reference", "second_impl"])
def test_idle_timeout_still_cuts_a_silent_client(impl):
    """A silent client is cut by ``read_timeout`` even when ``request_timeout`` is larger."""
    if impl == "reference":
        server = _start_ref(read_timeout=READ_TIMEOUT, request_timeout=TRICKLE_READ_TIMEOUT)
        path = transport.ENDPOINT
    else:
        server, _url = mc.start_in_thread(
            read_timeout=READ_TIMEOUT, request_timeout=TRICKLE_READ_TIMEOUT, schema=False
        )
        path = mc.ENDPOINT
    try:
        port = server.server_address[1]
        elapsed, cut = _slow_body(port, path, declared=400, partial=b'{"id": "pkt-1", ')
        assert cut, "the server kept a connection whose body stopped arriving"
        assert READ_TIMEOUT * 0.5 <= elapsed < min(
            TRICKLE_READ_TIMEOUT * 0.5, READ_TIMEOUT + 1.5
        )
    finally:
        _stop(server)


# ---------------------------------------------------------------------------
# 3. Thread cap is enforced and drops extra connections
# ---------------------------------------------------------------------------


def _tracking_slow_handler():
    """Return (handler, state, release): a handler that holds its thread."""
    release = threading.Event()
    lock = threading.Lock()
    state = {"entered": 0, "now": 0, "peak": 0}

    def handler(msg):
        with lock:
            state["entered"] += 1
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
        try:
            release.wait(15)
        finally:
            with lock:
                state["now"] -= 1
        return _absorb(msg)

    return handler, state, release


def test_reference_thread_cap_drops_the_third_connection():
    handler, state, release = _tracking_slow_handler()
    server = _start_ref(handler, max_threads=2)
    results = []
    clients = []
    try:
        port = server.server_address[1]
        url = f"http://127.0.0.1:{port}"

        def client():
            try:
                results.append(send_message(url, _packet(), timeout=30))
            except Exception as exc:  # noqa: BLE001 - recorded, asserted below
                results.append(exc)

        for _ in range(2):
            thread = threading.Thread(target=client)
            thread.start()
            clients.append(thread)
        assert _wait_until(lambda: state["entered"] == 2)

        # The third connection is dropped: closed, never reaches the handler.
        assert _drop_probe(port, transport.ENDPOINT, json.dumps(_packet()).encode()) is False
        assert state["entered"] == 2
        assert state["peak"] == 2
        assert server.max_threads == 2
        assert server.request_queue_size >= 64
        assert server.request_queue_size != server.max_threads

        release.set()
        for thread in clients:
            thread.join(20)
        assert [isinstance(r, dict) and r["status"] == "absorbed" for r in results] == [True, True]
        # And the server still works once the slots are free again.
        assert send_message(url, _packet())["status"] == "absorbed"
        assert state["peak"] == 2
    finally:
        release.set()
        _stop(server)


def test_second_impl_thread_cap_drops_the_third_connection(monkeypatch):
    release = threading.Event()
    lock = threading.Lock()
    state = {"entered": 0, "now": 0, "peak": 0}

    def slow_respond(msg, *, core_constraints=None, limits=None, peer=None):
        with lock:
            state["entered"] += 1
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
        try:
            release.wait(15)
        finally:
            with lock:
                state["now"] -= 1
        return core.rejected(msg, "isolated: held by the thread-cap test")

    monkeypatch.setattr(core, "respond", slow_respond)
    server, url = mc.start_in_thread(schema=False, max_threads=2)
    results = []
    clients = []
    try:
        port = server.server_address[1]

        def client():
            try:
                results.append(mc.post(url, _packet()))
            except Exception as exc:  # noqa: BLE001 - recorded, asserted below
                results.append(exc)

        for _ in range(2):
            thread = threading.Thread(target=client)
            thread.start()
            clients.append(thread)
        assert _wait_until(lambda: state["entered"] == 2)

        assert _drop_probe(port, mc.ENDPOINT, json.dumps(_packet()).encode()) is False
        assert state["entered"] == 2
        assert state["peak"] == 2
        assert server.max_threads == 2
        assert server.request_queue_size >= 64
        assert server.request_queue_size != server.max_threads

        release.set()
        for thread in clients:
            thread.join(20)
        assert [isinstance(r, tuple) and r[0] == 200 for r in results] == [True, True]
        status, body, _ = mc.post(url, _packet())
        assert status == 200 and body["status"] == "rejected"
        assert state["peak"] == 2
    finally:
        release.set()
        _stop(server)


# ---------------------------------------------------------------------------
# 4. Defaults and API compatibility
# ---------------------------------------------------------------------------


def test_make_server_defaults_are_unchanged_and_limited():
    server = make_server(_absorb)
    try:
        assert server.server_address[0] == "127.0.0.1"
        assert server.daemon_threads is True
        assert server.request_queue_size >= 64
        assert server.read_timeout == 15.0
        assert server.request_timeout == 15.0
        assert server.max_threads == 32
        assert transport.DEFAULT_READ_TIMEOUT == 15.0
        assert transport.DEFAULT_REQUEST_TIMEOUT == 15.0
        assert transport.DEFAULT_MAX_THREADS == 32
        assert transport.DEFAULT_TIMEOUT == 30.0  # the client knob is not reused
        assert "DEFAULT_READ_TIMEOUT" in transport.__all__
        assert "DEFAULT_REQUEST_TIMEOUT" in transport.__all__
        assert "DEFAULT_MAX_THREADS" in transport.__all__
    finally:
        server.server_close()


def test_second_impl_defaults_are_unchanged_and_limited():
    server, url = mc.start_in_thread(schema=False)
    try:
        assert server.server_address[0] == "127.0.0.1"
        assert server.daemon_threads is True
        assert server.request_queue_size >= 64
        assert server.read_timeout == 15.0
        assert server.request_timeout == 15.0
        assert server.max_threads == 32
        assert mc.DEFAULT_READ_TIMEOUT == 15.0
        assert mc.DEFAULT_REQUEST_TIMEOUT == 15.0
        assert mc.DEFAULT_MAX_THREADS == 32
        assert core.CLIENT_TIMEOUT_SECONDS == 30.0  # the send timeout is not reused
        status, body, _ = mc.post(url, _packet())
        assert status == 200 and body["status"] != "absorbed"
    finally:
        _stop(server)


@pytest.mark.parametrize("func", ["reference", "second_impl"])
def test_new_parameters_are_keyword_only_with_fixed_defaults(func):
    factory = make_server if func == "reference" else mc.make_server
    params = inspect.signature(factory).parameters
    for name, default in (
        ("read_timeout", 15.0),
        ("request_timeout", 15.0),
        ("max_threads", 32),
    ):
        assert params[name].kind is inspect.Parameter.KEYWORD_ONLY
        assert params[name].default == default
    for name in ("sign_key", "replay_window"):
        assert params[name].kind is inspect.Parameter.KEYWORD_ONLY
        assert params[name].default is None
    if func == "reference":
        params = inspect.signature(transport.serve).parameters
        for name, default in (
            ("read_timeout", 15.0),
            ("request_timeout", 15.0),
            ("max_threads", 32),
        ):
            assert params[name].kind is inspect.Parameter.KEYWORD_ONLY
            assert params[name].default == default


def test_existing_signed_and_replay_options_still_work():
    server = _start_ref(sign_key=KEY, replay_window=60)
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        reply = send_message(url, _packet(), sign_key=KEY, add_replay_fields=True)
        assert reply["status"] == "absorbed"
    finally:
        _stop(server)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"read_timeout": 0},
        {"read_timeout": -1.0},
        {"read_timeout": "15"},
        {"read_timeout": None},
        {"read_timeout": float("nan")},
        {"request_timeout": 0},
        {"request_timeout": -1.0},
        {"request_timeout": "15"},
        {"request_timeout": None},
        {"request_timeout": float("nan")},
        {"request_timeout": True},
        {"max_threads": 0},
        {"max_threads": -3},
        {"max_threads": 2.0},
        {"max_threads": "32"},
    ],
)
def test_invalid_server_limits_raise_value_error(kwargs):
    with pytest.raises(ValueError):
        make_server(_absorb, **kwargs)
    with pytest.raises(ValueError):
        mc.make_server(**kwargs)


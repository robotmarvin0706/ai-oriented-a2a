#!/usr/bin/env python3
"""One-click, two-process demo for the minimal Python receiver template.

Starts ``receiver.py`` and ``sender.py`` as *two separate OS processes* on
localhost, waits for the receiver to listen, runs the demo scenario, forwards
both sides' logs labelled by side, then stops the receiver. The receiver and
sender are killed on error or Ctrl-C too.

Exit code 0 means the sender's scenario expectations all held; non-zero means
the demo failed (or the receiver never started).

Run:
    python3 run_two_process.py
    python3 run_two_process.py --port 8123
"""

from __future__ import annotations

import argparse
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import List, Optional

HERE = Path(__file__).resolve().parent
RECEIVER = HERE / "receiver.py"
SENDER = HERE / "sender.py"
CORE_CONSTRAINT = "no parameter_delta"
READY_TIMEOUT_SECONDS = 15.0
SENDER_TIMEOUT_SECONDS = 120.0


def _log(text: str) -> None:
    print("[launcher] " + text, flush=True)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _pump(stream) -> None:  # noqa: ANN001 - a text pipe
    """Forward one child's output; its lines are already labelled by side."""
    try:
        for line in iter(stream.readline, ""):
            sys.stdout.write(line)
            sys.stdout.flush()
    finally:
        try:
            stream.close()
        except OSError:
            pass


def _wait_for_port(port: int, receiver: "subprocess.Popen[str]", timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if receiver.poll() is not None:
            raise RuntimeError(
                "receiver exited with code %s before listening on port %d"
                % (receiver.returncode, port)
            )
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(
        "receiver did not listen on port %d within %.0fs" % (port, timeout)
    )


def _stop(proc: Optional["subprocess.Popen[str]"]) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def run(port: int, ready_timeout: float, sender_timeout: float) -> int:
    for path in (RECEIVER, SENDER, HERE / "messages"):
        if not path.exists():
            _log("error: missing %s; copy the whole template directory" % path)
            return 1

    receiver_cmd = [
        sys.executable,
        "-u",
        str(RECEIVER),
        "--port",
        str(port),
        "--core-constraint",
        CORE_CONSTRAINT,
    ]
    sender_cmd = [
        sys.executable,
        "-u",
        str(SENDER),
        "--peer",
        "http://127.0.0.1:%d" % port,
    ]
    _log("starting receiver: " + " ".join(receiver_cmd))
    _log("starting sender:   " + " ".join(sender_cmd))

    receiver = None
    sender = None
    threads: List[threading.Thread] = []
    try:
        receiver = subprocess.Popen(
            receiver_cmd,
            cwd=str(HERE),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        pump = threading.Thread(target=_pump, args=(receiver.stdout,), daemon=True)
        pump.start()
        threads.append(pump)

        _wait_for_port(port, receiver, ready_timeout)
        _log("receiver is listening; starting the sender")

        sender = subprocess.Popen(
            sender_cmd,
            cwd=str(HERE),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        sender_pump = threading.Thread(target=_pump, args=(sender.stdout,), daemon=True)
        sender_pump.start()
        threads.append(sender_pump)

        try:
            sender_rc = sender.wait(timeout=sender_timeout)
        except subprocess.TimeoutExpired:
            _log("error: sender did not finish within %.0fs" % sender_timeout)
            sender.kill()
            sender.wait(timeout=5)
            return 1

        if sender_rc == 0:
            _log("demo passed: sender exited 0")
            return 0
        _log("demo failed: sender exited %s" % sender_rc)
        return sender_rc
    except KeyboardInterrupt:
        _log("interrupted; stopping the receiver")
        return 130
    except Exception as exc:  # a clear launcher error, not a traceback
        _log("error: %s" % exc)
        return 1
    finally:
        _stop(sender)
        _stop(receiver)
        for thread in threads:
            thread.join(timeout=2)
        _log("stopped sender and receiver")


def parse_args(argv: Optional[list] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Start the template receiver and the demo sender as two OS "
            "processes, show both sides, and clean up."
        )
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="port for the receiver; 0 (default) picks a free local port",
    )
    parser.add_argument(
        "--ready-timeout",
        type=float,
        default=READY_TIMEOUT_SECONDS,
        metavar="SECONDS",
        help="how long to wait for the receiver to listen (default 15)",
    )
    parser.add_argument(
        "--sender-timeout",
        type=float,
        default=SENDER_TIMEOUT_SECONDS,
        metavar="SECONDS",
        help="how long to wait for the sender to finish (default 120)",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list] = None) -> int:
    args = parse_args(argv)
    port = args.port or _free_port()
    return run(port, args.ready_timeout, args.sender_timeout)


if __name__ == "__main__":
    raise SystemExit(main())

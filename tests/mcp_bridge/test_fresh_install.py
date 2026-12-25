"""Fresh-environment acceptance test for the ``ai-oriented-a2a-mcp`` distribution.

Opt-in: set ``A2A_FRESH_INSTALL=1``. Without it, or without ``uv``/``uvx`` on
PATH, or without the in-process ``mcp`` SDK, the whole module is skipped with a
reason. Goal: in a temp directory outside the checkout, in an environment with
nothing preinstalled, one config line (``uvx ai-oriented-a2a-mcp``) starts the
server and all four tools answer correctly.

Modes (the test prints which one it used):

- ``wheels-built`` (default): both wheels are built from this checkout into a
  temp dir, ``python -m build --wheel --outdir <tmp> packaging/mcp`` and the
  same for the repository root. The bridge depends on
  ``ai-oriented-a2a==0.4.11``, which is not on the index before the release, so
  an overrides file ``ai-oriented-a2a @ file://<root wheel>`` is passed to
  every ``uvx`` call as ``--overrides``: the run exercises the checkout's core
  library, not an index copy.
- ``wheel-file``: ``A2A_FRESH_WHEEL`` is an existing file, so ``uvx`` runs
  ``--from <wheel>`` and nothing is built.
- ``spec``: ``A2A_FRESH_WHEEL`` is not a file, so it is a package spec such as
  ``ai-oriented-a2a-mcp==0.4.11`` for a release check against TestPyPI or PyPI;
  ``A2A_FRESH_INDEX_URL`` adds ``--index-url <url> --extra-index-url
  https://pypi.org/simple`` so the dependencies still resolve.

Environment variables:

- ``A2A_FRESH_INSTALL=1``: opt in (CI sets it for the ``mcp-fresh-install`` job).
- ``A2A_FRESH_WHEEL``: wheel path or package spec, see the modes above.
- ``A2A_FRESH_INDEX_URL``: index for spec mode (TestPyPI), optional.
- ``A2A_FRESH_CORE_WHEEL``: core wheel to force through ``--overrides`` in the
  wheel-file and spec modes, optional.
- ``A2A_FRESH_UV_CACHE``: reuse this uv cache directory instead of a new empty
  one; the default is a cold cache, so the first start includes the install.

Network: the only traffic that leaves 127.0.0.1 is ``uv`` downloading the
packages (and possibly a Python interpreter) from the index; that download is
accepted for this check and the cache is not pre-warmed. All test traffic is
to 127.0.0.1. Both printed metrics are measured locally; nothing is uploaded
and nothing is reported anywhere.

Metrics printed for the release maintainer:

- ``fresh-install cold start: <seconds> s``: from starting the first ``uvx``
  server subprocess (cold cache) until ``query_experience`` returns at least
  one item. Over 300 s fails the test.
- ``first-hit ratio: <hits>/10 = <ratio>``: how many of ten typical English
  queries return at least one item when that query is the first call of a new
  session (with a warm cache). Baseline only, no threshold: the bundled
  timeout-only corpus is expected to miss rate-limit queries.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import pytest

REPO = Path(__file__).resolve().parents[2]

BRIDGE_VERSION = "0.4.11"
BRIDGE_SPEC = f"ai-oriented-a2a-mcp=={BRIDGE_VERSION}"
#: Console script of the distribution, started by the one config line.
SCRIPT = "ai-oriented-a2a-mcp"
#: Corpus member inside the bridge wheel; read from the artifact, not the checkout.
CORPUS_MEMBER = "mcp_a2a/corpus/pkt-synth-timeout-001.json"
#: Environment passed to every child; nothing else from the parent leaks in.
ALLOWED_ENV = ("PATH", "HOME", "LOGNAME", "SHELL", "TERM", "USER", "LANG", "LC_ALL", "TMPDIR")

COLD_START_LIMIT_SECONDS = 300.0
UVX_TIMEOUT_SECONDS = 300
SESSION_TIMEOUT_SECONDS = 120
BUILD_TIMEOUT_SECONDS = 600

FIRST_HIT_QUERIES = (
    "tool call timeout",
    "HTTP 429 rate limit",
    "retry storm",
    "stale partial results",
    "request timed out after retries",
    "backoff and jitter",
    "slow upstream tool",
    "partial results after timeout",
    "rate limited API",
    "circuit breaker open",
)


def _skip_reason() -> Optional[str]:
    """Why this module cannot run here, or None."""
    if os.environ.get("A2A_FRESH_INSTALL", "").strip() != "1":
        return (
            "fresh-install acceptance test is opt-in: set A2A_FRESH_INSTALL=1 "
            "(installs ai-oriented-a2a-mcp with uvx; needs uv and index access)"
        )
    if shutil.which("uv") is None or shutil.which("uvx") is None:
        return "uv/uvx is not on PATH; install uv to run the fresh-install check"
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from mcp_a2a import MCP_REQUIREMENT, mcp_unavailable_reason

    reason = mcp_unavailable_reason()
    if reason is not None:
        return f"{reason}; install with: pip install 'ai-oriented-a2a[mcp]' ({MCP_REQUIREMENT})"
    return None


_SKIP = _skip_reason()
if _SKIP is not None:  # pragma: no cover - depends on the environment
    pytest.skip(_SKIP, allow_module_level=True)

from mcp import ClientSession  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402


@dataclass
class Fresh:
    """One prepared fresh environment, shared by the tests of this module."""

    mode: str
    root: Path
    env: Dict[str, str]
    #: Arguments for ``uvx`` that start the console script of the distribution.
    server_args: List[str]
    #: Arguments for ``uvx`` that run ``python`` from the same package.
    python_args: List[str]
    wheel: Optional[Path] = None
    #: The uv cache directory every child uses (empty when the run is cold).
    uv_cache: Optional[Path] = None
    #: True when the cache starts empty, so the first start includes the install.
    cold: bool = True


#: Every uvx launch of this run, in order; the cold metric must be the first one.
_UVX_LAUNCHES: List[str] = []


def _note_uvx(label: str) -> None:
    """Record that a uvx process is about to start."""
    _UVX_LAUNCHES.append(label)


def _tempdir(root: Path, name: str) -> Path:
    """A new directory under ``root`` (outside the repository) that exists."""
    path = root / name
    path.mkdir(parents=True, exist_ok=False)
    return path


def _child_env(root: Path, uv_cache: Path, uv_tool: Path) -> Dict[str, str]:
    """The minimal environment for every child process.

    Only ``ALLOWED_ENV`` comes from the parent, so ``PYTHONPATH``,
    ``VIRTUAL_ENV`` and every ``A2A_*`` variable (including ``A2A_SIGN_KEY``)
    stay behind. The mcp SDK's stdio transport additionally inherits HOME,
    LOGNAME, PATH, SHELL, TERM and USER from this process and nothing else,
    so the allowlist below cannot be widened by it.
    """
    env = {name: os.environ[name] for name in ALLOWED_ENV if os.environ.get(name)}
    env["HOME"] = env.get("HOME", str(_tempdir(root, "home")))
    env["TMPDIR"] = str(_tempdir(root, "tmp"))
    env["UV_NO_CONFIG"] = "1"
    env["UV_CACHE_DIR"] = str(uv_cache)
    env["UV_TOOL_DIR"] = str(uv_tool)
    return env


def _write_overrides(root: Path, core_wheel: Path) -> Path:
    """Pin the core distribution to a local wheel for every ``uvx`` call."""
    overrides = root / "overrides.txt"
    overrides.write_text(f"ai-oriented-a2a @ file://{core_wheel.resolve()}\n", encoding="utf-8")
    return overrides


def _build_wheel(project: Path, outdir: Path) -> Path:
    """Build one wheel from the checkout; returns the artifact path."""
    outdir.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-m", "build", "--wheel", "--outdir", str(outdir), str(project)]
    proc = subprocess.run(
        command,
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=BUILD_TIMEOUT_SECONDS,
    )
    assert proc.returncode == 0, f"build failed: {' '.join(command)}\n{proc.stdout[-1500:]}{proc.stderr[-1500:]}"
    wheels = sorted(outdir.glob("*.whl"))
    assert len(wheels) == 1, f"expected one wheel from {project}, found {wheels}"
    return wheels[0]


def _prepare(root: Path) -> Fresh:
    """Build or select the wheel(s) and assemble the child environment."""
    cache = os.environ.get("A2A_FRESH_UV_CACHE", "").strip()
    if cache:
        # Reuse a warm uv cache instead of downloading everything again.
        uv_cache = Path(cache).expanduser().resolve()
        uv_cache.mkdir(parents=True, exist_ok=True)
    else:
        uv_cache = _tempdir(root, "uv-cache")
    uv_tool = _tempdir(root, "uv-tools")
    env = _child_env(root, uv_cache, uv_tool)

    wheel_arg = os.environ.get("A2A_FRESH_WHEEL", "").strip()
    core_arg = os.environ.get("A2A_FRESH_CORE_WHEEL", "").strip()
    core = Path(core_arg).expanduser().resolve() if core_arg else None
    wheel: Optional[Path] = None

    if wheel_arg and Path(wheel_arg).expanduser().is_file():
        mode = "wheel-file"
        wheel = Path(wheel_arg).expanduser().resolve()
        overrides = [] if core is None else ["--overrides", str(_write_overrides(root, core))]
        server_args = overrides + ["--from", str(wheel), SCRIPT]
        python_args = overrides + ["--from", str(wheel), "python"]
    elif wheel_arg:
        mode = "spec"
        index: List[str] = []
        index_url = os.environ.get("A2A_FRESH_INDEX_URL", "").strip()
        if index_url:
            index = ["--index-url", index_url, "--extra-index-url", "https://pypi.org/simple"]
        overrides = [] if core is None else ["--overrides", str(_write_overrides(root, core))]
        server_args = index + overrides + [wheel_arg]
        python_args = index + overrides + ["--from", wheel_arg, "python"]
    else:
        mode = "wheels-built"
        wheel = _build_wheel(REPO / "packaging" / "mcp", _tempdir(root, "wheel-bridge"))
        core_wheel = _build_wheel(REPO, _tempdir(root, "wheel-core"))
        overrides = ["--overrides", str(_write_overrides(root, core_wheel))]
        server_args = overrides + ["--from", str(wheel), SCRIPT]
        python_args = overrides + ["--from", str(wheel), "python"]

    print(f"fresh-install mode: {mode} (uv cache: {'warm' if cache else 'cold'})", flush=True)
    return Fresh(mode, root, env, server_args, python_args, wheel, uv_cache=uv_cache, cold=not cache)


@pytest.fixture(scope="module")
def fresh() -> Iterator[Fresh]:
    """Build the wheel(s) once and keep one child environment for the module."""
    root = Path(tempfile.mkdtemp(prefix="a2a-fresh-install-"))
    assert REPO not in root.parents, f"the fresh environment must live outside the checkout: {root}"
    try:
        yield _prepare(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _free_port() -> int:
    """A free port on 127.0.0.1."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_port(port: int, proc: "subprocess.Popen[bytes]") -> None:
    """Block until the receiver accepts connections, or fail."""
    deadline = time.monotonic() + SESSION_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            pytest.fail(f"reference receiver exited with {proc.returncode} before listening")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1.0):
                return
        except OSError:
            time.sleep(0.2)
    pytest.fail(f"reference receiver did not listen on 127.0.0.1:{port} in {SESSION_TIMEOUT_SECONDS}s")


@contextlib.contextmanager
def _receiver(fresh: Fresh, key: str) -> Iterator[str]:
    """Run the reference receiver from the SAME installed package on 127.0.0.1."""
    port = _free_port()
    _note_uvx("receiver")
    log_path = fresh.root / "receiver.log"
    with open(log_path, "ab") as log:
        proc = subprocess.Popen(
            [
                "uvx",
                *fresh.python_args,
                "-m",
                "mcp_a2a._second_impl.minimal_client",
                "serve",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--sign-key",
                key,
            ],
            cwd=str(fresh.root),
            env=fresh.env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            _wait_for_port(port, proc)
            yield f"http://127.0.0.1:{port}"
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:  # pragma: no cover - a hung receiver
                proc.kill()
                proc.wait(timeout=30)


@contextlib.asynccontextmanager
async def _session(fresh: Fresh, extra_env: Optional[Dict[str, str]] = None):
    """One stdio session with the server started by the single config line."""
    work = fresh.root / "work"
    work.mkdir(exist_ok=True)
    _note_uvx("session")
    env = dict(fresh.env)
    env.update(extra_env or {})
    with open(fresh.root / "server-stderr.log", "ab") as errlog:
        params = StdioServerParameters(
            command="uvx",
            args=fresh.server_args,
            env=env,
            cwd=str(work),
        )
        async with stdio_client(params, errlog=errlog) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                yield session


async def _call(session: ClientSession, tool: str, arguments: Dict[str, Any]) -> Any:
    """Call one tool and return its structured content."""
    result = await session.call_tool(tool, arguments)
    texts = [getattr(block, "text", "") for block in result.content]
    assert not result.is_error, f"{tool} returned a tool error: {texts}"
    return result.structured_content


def _run(coro, timeout: float = SESSION_TIMEOUT_SECONDS) -> Any:
    """Run one coroutine with a hard timeout, so a hung session fails."""

    async def bounded() -> Any:
        return await asyncio.wait_for(coro, timeout)

    return asyncio.run(bounded())


@pytest.fixture(scope="module")
def packet(fresh: Fresh) -> Dict[str, Any]:
    """The bundled corpus packet, read from the installed artifact."""
    name = CORPUS_MEMBER.rsplit("/", 1)[1]
    if fresh.wheel is not None:
        with zipfile.ZipFile(fresh.wheel) as archive:
            return json.loads(archive.read(CORPUS_MEMBER).decode("utf-8"))
    _note_uvx("corpus-read")
    code = (
        "import importlib.resources as r, sys;"
        f"sys.stdout.write('PACKET:' + r.files('mcp_a2a').joinpath('corpus', {name!r}).read_text(encoding='utf-8'))"
    )
    proc = subprocess.run(
        ["uvx", *fresh.python_args, "-c", code],
        cwd=str(fresh.root),
        env=fresh.env,
        capture_output=True,
        text=True,
        timeout=UVX_TIMEOUT_SECONDS,
    )
    assert proc.returncode == 0, f"cannot read the corpus from the installed package: {proc.stderr[-1000:]}"
    marker = proc.stdout.rfind("PACKET:")
    assert marker >= 0, f"unexpected output: {proc.stdout[-500:]}"
    return json.loads(proc.stdout[marker + len("PACKET:"):])


EXPECTED_TOOLS = {"send_packet", "report_absorption", "query_experience", "verify_packet"}


def test_cold_start_and_local_tools(fresh: Fresh, packet: Dict[str, Any]) -> None:
    """Session A, cold cache: metric 1 plus the local tools of the installed copy."""
    # Nothing of the parent's A2A configuration (above all A2A_SIGN_KEY) is passed on.
    assert [name for name in fresh.env if name.startswith("A2A_")] == []
    # No uv variable of the parent leaks in, and the cache is the one we made.
    assert sorted(name for name in fresh.env if name.startswith("UV_")) == [
        "UV_CACHE_DIR",
        "UV_NO_CONFIG",
        "UV_TOOL_DIR",
    ], fresh.env
    if fresh.cold and fresh.mode != "spec":
        # The timed launch must be the FIRST uvx call of the run, on an empty cache,
        # so the measured span really contains uv's download and install. In spec mode
        # the corpus has to be read through uvx first, so the check does not apply.
        assert _UVX_LAUNCHES == [], f"a uvx call already warmed the cache: {_UVX_LAUNCHES}"
        assert fresh.uv_cache is not None
        assert not any(fresh.uv_cache.iterdir()), f"the uv cache is not empty: {fresh.uv_cache}"
        print(f"fresh-install timed launch: first uvx call, empty cache at {fresh.uv_cache}", flush=True)

    async def scenario():
        start = time.monotonic()
        async with _session(fresh) as session:
            listing = await session.list_tools()
            names = {tool.name for tool in listing.tools}
            experience = await _call(session, "query_experience", {"query": "tool call timeout"})
            elapsed = time.monotonic() - start
            verified = await _call(session, "verify_packet", {"packet": packet})
            return names, experience, verified, elapsed

    names, experience, verified, elapsed = _run(scenario(), timeout=COLD_START_LIMIT_SECONDS)
    print(f"fresh-install cold start: {elapsed:.1f} s", flush=True)
    assert elapsed < COLD_START_LIMIT_SECONDS, f"cold start took {elapsed:.1f}s"
    assert names == EXPECTED_TOOLS
    assert len(experience["items"]) >= 1, experience
    assert verified["valid"] is True, verified
    assert verified["signature"] == "not_checked", verified


def test_server_runs_from_the_installed_copy(fresh: Fresh) -> None:
    """The single config line starts the installed wheel, not a checkout."""
    _note_uvx("version")
    proc = subprocess.run(
        ["uvx", *fresh.server_args, "--version"],
        cwd=str(fresh.root),
        env=fresh.env,
        capture_output=True,
        text=True,
        timeout=UVX_TIMEOUT_SECONDS,
    )
    assert proc.returncode == 0, proc.stderr[-1000:]
    assert proc.stdout.strip() == f"{SCRIPT} {BRIDGE_VERSION}"
    assert "(checkout)" not in proc.stdout


def test_outbound_tools_against_the_installed_receiver(fresh: Fresh, packet: Dict[str, Any]) -> None:
    """Session B: send_packet and report_absorption talk to the reference receiver."""
    key = secrets.token_hex(32)  # ephemeral, per run, never printed and never written to a file
    with _receiver(fresh, key) as url:
        environ = {"A2A_PEER_URL": url, "A2A_SIGN_KEY": key}

        async def scenario():
            async with _session(fresh, environ) as session:
                sent = await _call(session, "send_packet", {"packet": packet})
                ack = await _call(
                    session,
                    "report_absorption",
                    {
                        "result": {
                            "packet_ref": packet["id"],
                            "status": "absorbed",
                            "effect_summary": {"note": "one retry, then the short-cache fallback"},
                        }
                    },
                )
                return sent, ack

        sent, ack = _run(scenario())

    assert sent["packet_ref"] == packet["id"]
    assert sent["status"] in {"absorbed", "rejected", "isolated"}, sent
    assert ack["ack"] is True, ack
    assert ack["type"] == "result_ack", ack


def test_first_hit_ratio(fresh: Fresh) -> None:
    """Metric 2: first-call hit rate of ten typical queries, one session each."""
    hits = []
    for query in FIRST_HIT_QUERIES:

        async def probe(text: str = query) -> Dict[str, Any]:
            async with _session(fresh) as session:
                return await _call(session, "query_experience", {"query": text})

        hits.append(bool(_run(probe()).get("items")))

    total = len(FIRST_HIT_QUERIES)
    print(f"first-hit ratio: {sum(hits)}/{total} = {sum(hits) / total:.2f}", flush=True)
    print(
        "first-hit flags: "
        + " ".join(f"{query!r}={'hit' if hit else 'miss'}" for query, hit in zip(FIRST_HIT_QUERIES, hits)),
        flush=True,
    )
    assert total == 10
    assert any(hits), "at least one of the ten queries must hit the bundled corpus"

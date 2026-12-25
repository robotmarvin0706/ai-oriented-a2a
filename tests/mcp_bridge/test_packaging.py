"""Packaging checks for the separate distribution ``ai-oriented-a2a-mcp``.

``packaging/mcp`` holds metadata only: the wheel and the sdist are assembled at
build time from files that stay in the repository root. These tests build the
project once (offline, ``--no-isolation``) and compare every copied file byte
for byte with its repository source, so no second copy of a source file can
appear in git and drift.

The default ``python -m build`` path builds the sdist first and the wheel from
that sdist, so both artefacts are checked from a single run.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PROJECT = REPO / "packaging" / "mcp"

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("build") is None
    or importlib.util.find_spec("hatchling") is None,
    reason="offline build tooling not installed (needs build and hatchling)",
)

BRIDGE_FILES = ("__init__.py", "lookup.py", "receive.py", "server.py")
CORE_FILES = ("__init__.py", "a2a_core.py", "minimal_client.py")
FORBIDDEN_PREFIXES = ("second_impl/", "tests/", "experiments/", "impls/", "examples/", "datasets/")
#: Every corpus directory that is flattened into ``mcp_a2a/corpus/``.
CORPUS_DIRS = (
    REPO / "datasets" / "timeout_recovery" / "packets",
    REPO / "datasets" / "seed_packets" / "packets",
)


def _expected_files() -> dict:
    """Map every packaged path to the repository file it is copied from."""
    expected = {f"mcp_a2a/{name}": REPO / "mcp_a2a" / name for name in BRIDGE_FILES}
    expected.update(
        {f"mcp_a2a/_second_impl/{name}": REPO / "second_impl" / name for name in CORE_FILES}
    )
    for path in sorted((REPO / "schema").glob("*.schema.json")):
        expected[f"mcp_a2a/schema/{path.name}"] = path
    for directory in CORPUS_DIRS:
        for path in sorted(directory.glob("*.json")):
            expected[f"mcp_a2a/corpus/{path.name}"] = path
    expected["mcp_a2a/corpus/LICENSE"] = REPO / "datasets" / "LICENSE"
    return expected


@pytest.fixture(scope="module")
def dist(tmp_path_factory):
    """Build the sdist and the wheel once; return their paths."""
    outdir = tmp_path_factory.mktemp("dist")
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "build",
            "--no-isolation",
            "--outdir",
            str(outdir),
            str(PROJECT),
        ],
        cwd=str(REPO),
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    wheels = sorted(outdir.glob("*.whl"))
    sdists = sorted(outdir.glob("*.tar.gz"))
    assert len(wheels) == 1, wheels
    assert len(sdists) == 1, sdists
    return wheels[0], sdists[0]


def test_wheel_contents(dist):
    wheel, _ = dist
    expected = _expected_files()
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())

    missing = sorted(set(expected) - names)
    assert missing == []

    corpus = sorted(name for name in names if name.startswith("mcp_a2a/corpus/"))
    expected_corpus = sorted(
        [f"mcp_a2a/corpus/{path.name}" for directory in CORPUS_DIRS for path in directory.glob("*.json")]
        + ["mcp_a2a/corpus/LICENSE"]
    )
    assert corpus == expected_corpus
    schemas = sorted(name for name in names if name.startswith("mcp_a2a/schema/"))
    assert schemas == sorted(
        f"mcp_a2a/schema/{path.name}" for path in (REPO / "schema").glob("*.schema.json")
    )


def test_wheel_has_no_forbidden_entries(dist):
    wheel, _ = dist
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
    assert [name for name in names if name.startswith(FORBIDDEN_PREFIXES)] == []
    assert [name for name in names if "__pycache__" in name or name.endswith(".pyc")] == []
    assert [name for name in names if not name.startswith(("mcp_a2a/", "ai_oriented_a2a_mcp-"))] == []


def test_copied_files_are_byte_identical(dist):
    wheel, _ = dist
    with zipfile.ZipFile(wheel) as archive:
        for target, source in _expected_files().items():
            assert archive.read(target) == source.read_bytes(), target


def test_entry_points_file(dist):
    wheel, _ = dist
    with zipfile.ZipFile(wheel) as archive:
        entry_points = archive.read("ai_oriented_a2a_mcp-0.4.11.dist-info/entry_points.txt")
    text = entry_points.decode("utf-8")
    assert "[console_scripts]" in text
    assert "ai-oriented-a2a-mcp = mcp_a2a.server:main" in text


def test_metadata(dist):
    wheel, _ = dist
    with zipfile.ZipFile(wheel) as archive:
        metadata = archive.read("ai_oriented_a2a_mcp-0.4.11.dist-info/METADATA").decode("utf-8")
    lines = metadata.splitlines()
    assert "Metadata-Version: 2.4" in lines or any(
        line.startswith("Metadata-Version:") for line in lines
    )
    assert "Name: ai-oriented-a2a-mcp" in lines
    assert "Version: 0.4.11" in lines
    assert "Requires-Python: >=3.10" in lines
    assert "Requires-Dist: ai-oriented-a2a==0.4.11" in lines
    mcp_requirement = [line for line in lines if line.startswith("Requires-Dist: mcp")]
    assert len(mcp_requirement) == 1
    assert "<3" in mcp_requirement[0] and ">=2" in mcp_requirement[0]
    assert "Requires-Dist: jsonschema>=4.18" in lines


def test_sdist_contains_copied_files(dist):
    _, sdist = dist
    expected = set(_expected_files())
    with tarfile.open(sdist) as archive:
        names = archive.getnames()
    root = names[0].split("/")[0]
    assert root == "ai_oriented_a2a_mcp-0.4.11"
    present = {name.split("/", 1)[1] for name in names if "/" in name}
    assert sorted(expected - present) == []
    assert [name for name in names if "__pycache__" in name or name.endswith(".pyc")] == []


def test_packaging_readme_marker():
    readme = (PROJECT / "README.md").read_text(encoding="utf-8")
    marker = "<!-- mcp-name: io.github.robotmarvin0706/ai-oriented-a2a -->"
    assert marker in readme.splitlines()
    assert "Available from version 0.4.5" in readme
    root_readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "mcp-name:" not in root_readme

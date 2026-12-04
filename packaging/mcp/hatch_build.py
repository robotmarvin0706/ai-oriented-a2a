"""Hatch build hook: assemble ``ai-oriented-a2a-mcp`` from files kept at the repo root.

No shipped file is duplicated in git. ``packaging/mcp`` holds only this package
metadata; every source is copied (never edited) at build time, and the same
wheel layout is produced for both build paths:

- from the repository checkout, the sources sit two levels up
  (``../../mcp_a2a/server.py``, ``../../second_impl/``, ``../../schema/``, ...);
- from the sdist that ``python -m build packaging/mcp`` unpacks before building
  the wheel, the sources are already at the sdist root in the wheel layout
  (``mcp_a2a/server.py``, ``mcp_a2a/_second_impl/``, ...), because the sdist
  pass of this hook copied them there.

``second_impl/`` is mapped to ``mcp_a2a/_second_impl/`` so that
``a2a_core.schema_dir()`` (``Path(__file__).parent.parent / "schema"``) points
at ``mcp_a2a/schema/`` in the installed package.
"""

from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

#: Copied from ``mcp_a2a/`` itself; ``mcp_a2a/README.md`` and caches stay out.
BRIDGE_FILES = ("__init__.py", "lookup.py", "receive.py", "server.py")
#: Vendored copy of ``second_impl/`` (unmodified).
CORE_FILES = ("__init__.py", "a2a_core.py", "minimal_client.py")
#: JSON Schemas from ``schema/``.
SCHEMA_GLOB = "*.schema.json"
#: The CC0 corpus directories (timeout recovery plus seed packets); ``lookup``
#: only globs ``*.json``, and both are flattened into ``mcp_a2a/corpus/``.
CORPUS_GLOB = "*.json"


class CustomBuildHook(BuildHookInterface):
    PLUGIN_NAME = "custom"

    def initialize(self, version, build_data):
        root = Path(self.root).resolve()
        sdist_layout = root / "mcp_a2a" / "server.py"
        repo_layout = root.parent.parent / "mcp_a2a" / "server.py"
        if sdist_layout.is_file():
            source, groups = root, self._sdist_groups(root)
        elif repo_layout.is_file():
            source = root.parent.parent
            groups = self._repo_groups(source)
        else:
            message = (
                f"{self.PLUGIN_NAME} build hook: neither {sdist_layout} nor "
                f"{repo_layout} exists; build inside the repository or from the "
                "unpacked sdist"
            )
            raise FileNotFoundError(message)

        files = {}
        for source_dir, target_dir, names, pattern in groups:
            directory = source / source_dir
            listed = list(names) if names else []
            listed += [path.name for path in sorted(directory.glob(pattern))] if pattern else []
            for name in listed:
                files[str(directory / name)] = f"{target_dir}/{name}"

        # The sdist carries the MIT license at its root, so the wheel built from
        # it picks the file up through ``license-files``. A direct wheel build
        # from the repository has no such file next to this pyproject, so the
        # license goes straight into ``dist-info/licenses/`` where a wheel keeps
        # it (``License-File`` still comes from the repository metadata).
        license_file = source / "LICENSE"
        if self.target_name == "sdist":
            files[str(license_file)] = "LICENSE"
        elif not (root / "LICENSE").is_file():
            files[str(license_file)] = f"{self._dist_info()}/licenses/LICENSE"

        build_data["force_include"].update(files)

    def _dist_info(self) -> str:
        """Return the ``*.dist-info`` directory name hatchling will use."""
        name = self.metadata.name.replace("-", "_").replace(".", "_").lower()
        return f"{name}-{self.metadata.version}.dist-info"

    @staticmethod
    def _repo_groups(source: Path) -> list:
        return [
            ("mcp_a2a", "mcp_a2a", BRIDGE_FILES, None),
            ("second_impl", "mcp_a2a/_second_impl", CORE_FILES, None),
            ("schema", "mcp_a2a/schema", (), SCHEMA_GLOB),
            ("datasets/timeout_recovery/packets", "mcp_a2a/corpus", (), CORPUS_GLOB),
            ("datasets/seed_packets/packets", "mcp_a2a/corpus", (), CORPUS_GLOB),
            ("datasets", "mcp_a2a/corpus", ("LICENSE",), None),
        ]

    @staticmethod
    def _sdist_groups(source: Path) -> list:
        return [
            ("mcp_a2a", "mcp_a2a", BRIDGE_FILES, None),
            ("mcp_a2a/_second_impl", "mcp_a2a/_second_impl", CORE_FILES, None),
            ("mcp_a2a/schema", "mcp_a2a/schema", (), SCHEMA_GLOB),
            ("mcp_a2a/corpus", "mcp_a2a/corpus", ("LICENSE",), CORPUS_GLOB),
        ]

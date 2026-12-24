# Releasing and publishing to PyPI

This document is for maintainers. It covers building the `ai-oriented-a2a` package and publishing it to TestPyPI and PyPI. Nothing is published automatically: the publish workflow only runs when a maintainer starts it by hand.

- Distribution name: `ai-oriented-a2a`
- Import name: `ai_oriented_a2a`
- Version source: `__version__` in `ai_oriented_a2a/__init__.py` (read by hatchling)
- Required dependencies: none. Optional extra: `[schema]` (`jsonschema>=4.18`)

## First PyPI upload: 0.3.2

Done. `0.3.2` was published to TestPyPI and PyPI on 2026-11-14, built from tag `v0.3.2`: https://pypi.org/project/ai-oriented-a2a/0.3.2/. `0.3.1` was never uploaded: tag `v0.3.1` predates the packaging metadata and the package code has changed since.

The steps that were followed:

1. Merge the PR that sets `__version__ = "0.3.2"`.
2. Create tag `v0.3.2` (and the GitHub release) on that merge commit. Use an annotated tag (`git tag -a`).
3. Build from the tag (`git checkout v0.3.2`) and publish with one of the methods below, TestPyPI first.

## Version numbers can never be reused

PyPI and TestPyPI accept each version of a file only once. A deleted release cannot be uploaded again under the same version. If an upload is wrong, bump the version (for example `0.3.3`) and publish again. Always publish to TestPyPI first.

## Pre-flight checklist

- [ ] `main` is green (`docs-and-examples`, `mcp-bridge`, `go-second-impl`).
- [ ] `__version__` in `ai_oriented_a2a/__init__.py` is the version you intend to publish, and that version is not already on the target index.
- [ ] `CHANGELOG.md` has a section for this version.
- [ ] `server.json` version, `packages[0].version`, `ai_oriented_a2a.__version__` and packaging/mcp version are identical; only `packaging/mcp/README.md` carries the `mcp-name` marker.
- [ ] A clean local build passes:

  ```bash
  rm -rf dist/
  python -m pip install --upgrade build twine
  python -m build
  twine check --strict dist/*
  ```

- [ ] The wheel contains only `ai_oriented_a2a/` (including `ai_oriented_a2a/schema/`) plus `.dist-info`. No `datasets/`, `examples/`, or `tests/`:

  ```bash
  python -m zipfile -l dist/ai_oriented_a2a-*.whl
  tar -tzf dist/ai_oriented_a2a-*.tar.gz
  ```

- [ ] Publishing credentials are set up (next section).

## Credentials

### Option A (recommended): Trusted Publishing

Trusted Publishing lets PyPI trust this repository's workflow through OIDC. No token is stored anywhere.

Add a pending publisher on **both** indexes. Before the first upload the project does not exist yet, so use "Add a new pending publisher":

- PyPI: <https://pypi.org/manage/account/publishing/>
- TestPyPI: <https://test.pypi.org/manage/account/publishing/>

Use these values on both:

| Field | Value |
| --- | --- |
| PyPI project name | `ai-oriented-a2a` |
| Owner | `robotmarvin0706` |
| Repository name | `ai-oriented-a2a` |
| Workflow name | `publish.yml` |
| Environment name | `pypi` |

The first upload of the separate `ai-oriented-a2a-mcp` distribution also needs a pending publisher on **both** indexes, with the same owner, repository, workflow (`publish.yml`), and environment (`pypi`), but with PyPI project name `ai-oriented-a2a-mcp`.

Then, in the GitHub repository, go to Settings → Environments and create an environment named `pypi`. Add yourself as a required reviewer so each publish waits for manual approval.

### Option B (fallback): API token

Use this only if Trusted Publishing is not possible.

1. Create a project-scoped API token on PyPI (and separately on TestPyPI if you need it there). Before the first upload, a token can only be account-scoped. Replace it with a project-scoped token after the first upload.
2. Store it yourself as the repository secret `PYPI_API_TOKEN` (Settings → Secrets and variables → Actions). Never paste the value into an issue, PR, commit, or chat.
3. In `.github/workflows/publish.yml`, uncomment the `password: ${{ secrets.PYPI_API_TOKEN }}` line.

A single secret holds one token, and PyPI and TestPyPI tokens are different. If you use the token path for both indexes, update the secret between runs, or use local uploads (Method 2 or 3) for TestPyPI.

## Method 1: GitHub Actions (manual run)

1. Go to Actions → `publish` → "Run workflow", on the release tag (for example `v0.3.2`) or on `main` at the tagged commit.
2. Choose `target: testpypi` and run. Approve the `pypi` environment if prompted.
3. Verify the TestPyPI install (see below).
4. Run the workflow again with `target: pypi`.

The workflow builds the `ai-oriented-a2a` and `ai-oriented-a2a-mcp` sdists and wheels into separate directories, runs `twine check --strict` on both, and uploads each with `pypa/gh-action-pypi-publish` (core first, then the MCP package). Both `target: testpypi` and `target: pypi` use the `pypi` environment and Trusted Publishing.

## Method 2: local `twine upload`

```bash
rm -rf dist/
python -m pip install --upgrade build twine
python -m build
twine check --strict dist/*

# TestPyPI first
twine upload --repository testpypi dist/*

# then PyPI
twine upload dist/*
```

When prompted, the username is `__token__` and the password is your API token. You can also set `TWINE_USERNAME=__token__` and `TWINE_PASSWORD` in your shell. Do not commit a `.pypirc` that contains a token.

## Method 3: local `uv build` + `uv publish`

```bash
rm -rf dist/
uv build

# TestPyPI first
uv publish --publish-url https://test.pypi.org/legacy/ --token "$TEST_PYPI_TOKEN"

# then PyPI
uv publish --token "$PYPI_TOKEN"
```

`uv publish` also reads the token from the `UV_PUBLISH_TOKEN` environment variable.

## Verify the TestPyPI install

Use a fresh virtual environment. `--extra-index-url` lets pip fetch `jsonschema` for the `[schema]` extra from the real PyPI.

```bash
python -m venv /tmp/a2a-check && . /tmp/a2a-check/bin/activate
pip install -i https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ ai-oriented-a2a==0.4.10
python -c "import ai_oriented_a2a; print(ai_oriented_a2a.__version__)"   # expect 0.4.10

pip install -i https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ "ai-oriented-a2a[schema]==0.4.10"
python -c "import jsonschema, ai_oriented_a2a; print('schema extra ok')"
deactivate
```

After the PyPI upload, repeat the check with plain `pip install ai-oriented-a2a==0.4.10`.

To confirm the MCP bridge package on TestPyPI (publish the core package first; this distribution pins `ai-oriented-a2a==0.4.10`):

```bash
uvx --python 3.12 --index-url https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ --index-strategy unsafe-best-match --from ai-oriented-a2a-mcp==0.4.10 ai-oriented-a2a-mcp --version   # expect 0.4.10, then exit
```

`--index-strategy unsafe-best-match` is required on TestPyPI: projects named `mcp` and `jsonschema` also exist there, and uv would otherwise take those instead of the real PyPI packages. After the real PyPI upload, drop the `--index-url`, `--extra-index-url`, and `--index-strategy` flags. A fuller four-tool acceptance check is in [Fresh-install check for ai-oriented-a2a-mcp](#fresh-install-check-for-ai-oriented-a2a-mcp).

## After publishing

- [ ] Check <https://pypi.org/project/ai-oriented-a2a/>: the version, description, project links, and license are correct.
- [ ] Update `CHANGELOG.md` to record the PyPI publication (for example "Published to PyPI as `ai-oriented-a2a`") in a follow-up PR. Only write this after the upload has actually succeeded.
- [ ] If a token was used, consider revoking an account-scoped token and replacing it with a project-scoped one.

## Fresh-install check for ai-oriented-a2a-mcp

`ai-oriented-a2a-mcp` is released as a separate distribution that pins the core library at the same version (`ai-oriented-a2a==0.4.10`). `tests/mcp_bridge/test_fresh_install.py` is the acceptance test for a machine that has neither the checkout nor anything preinstalled: it starts the server through the single config line `uvx ai-oriented-a2a-mcp` and exercises all four tools. The test is opt-in, because it builds or fetches wheels and lets `uv` reach an index:

```bash
A2A_FRESH_INSTALL=1 pytest tests/mcp_bridge/test_fresh_install.py -v -s
```

Without `A2A_FRESH_INSTALL=1` the file is skipped with a reason. It also skips, with a reason, when `uv`/`uvx` is not on `PATH` or the `mcp` SDK cannot be imported, so ordinary test runs are unaffected. Run it with `-s` (or `-rs`) to see the printed lines below.

By default the test builds both wheels from the checkout into a temp directory outside the repository and passes `--overrides` to every `uvx` call so that `ai-oriented-a2a` resolves to the core wheel it just built, not to an index copy. It prints `fresh-install mode: wheels-built (uv cache: cold)` first. `A2A_FRESH_UV_CACHE=<dir>` reuses a warm cache on repeated local runs and prints `warm` instead.

### Against a local wheel

```bash
python -m build packaging/mcp                        # packaging/mcp/dist/ai_oriented_a2a_mcp-0.4.10-py3-none-any.whl
python -m build --outdir dist                        # dist/ai_oriented_a2a-0.4.10-py3-none-any.whl
twine check --strict packaging/mcp/dist/*
twine check --strict dist/*

A2A_FRESH_INSTALL=1 \
A2A_FRESH_WHEEL=dist/ai_oriented_a2a_mcp-0.4.10-py3-none-any.whl \
A2A_FRESH_CORE_WHEEL=dist/ai_oriented_a2a-0.4.10-py3-none-any.whl \
pytest tests/mcp_bridge/test_fresh_install.py -v -s
```

Remove the `dist/` directories afterwards; build artefacts do not belong in the repository. If you pass only `A2A_FRESH_WHEEL`, the bridge wheel must already resolve `ai-oriented-a2a==0.4.10` from the index you use.

### Against TestPyPI

When `A2A_FRESH_WHEEL` is not an existing file it is treated as a package spec, and `A2A_FRESH_INDEX_URL` adds `--index-url <url>` plus `--extra-index-url https://pypi.org/simple` so that the dependencies come from PyPI:

```bash
A2A_FRESH_INSTALL=1 \
A2A_FRESH_WHEEL=ai-oriented-a2a-mcp==0.4.10 \
A2A_FRESH_INDEX_URL=https://test.pypi.org/simple/ \
pytest tests/mcp_bridge/test_fresh_install.py -v -s
```

### Against PyPI

After the real upload, drop the index URL so the default index is used:

```bash
A2A_FRESH_INSTALL=1 A2A_FRESH_WHEEL=ai-oriented-a2a-mcp==0.4.10 \
pytest tests/mcp_bridge/test_fresh_install.py -v -s
```

### The two printed metrics

- `fresh-install cold start: <seconds> s` - from starting the first `uvx` server process on an empty uv cache (so `uv` downloads and installs the distribution and its dependencies inside that span) until the first `query_experience` call returns at least one item. The test fails above 300 s. The line `fresh-install timed launch: first uvx call, empty cache at <dir>` confirms that no earlier `uvx` call of the run warmed the cache.
- `first-hit ratio: <hits>/10 = <ratio>` - ten typical English queries, each in a new server session on the warm cache and with `query_experience` as that session's first call; the line after it lists a hit/miss flag per query. The bundled corpus is timeout-shaped, so expect hits on the timeout queries and misses on the rate-limit ones. This is a baseline for the release notes, not a pass/fail threshold.

### Release order

Publish `ai-oriented-a2a` (the core library) first and only then `ai-oriented-a2a-mcp`, both with exactly the same version number: the bridge wheel pins the core version, so an upload out of order leaves a distribution whose dependency does not exist yet. The fresh-install check is meant to run after the TestPyPI upload of both wheels and again after the PyPI upload of both wheels.

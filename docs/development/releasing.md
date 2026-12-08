# Releasing

Releases are published to PyPI by CI when a `vX.Y.Z` tag is pushed (trusted
publishing; no token is stored in GitLab).

## Checklist

1. **Integration gate.** Run the full integration suite locally on a testnet,
   with every variable set (pool, VRF key, funded address, `CT_ALLOW_TX=1`,
   cncli at the tip, wallet server):

   ```sh
   scripts/integration-test.sh
   ```

   Every test must pass. Expected failures (`xfail`) must have a known cause,
   such as the next epoch's schedule not being ready yet. Record the result
   (network, versions, pass/skip/xfail counts) in the changelog entry.
2. Update `version` in `pyproject.toml` and the `CHANGELOG.md` entry (date,
   tested versions).
3. If the tested versions changed, follow
   [Moving to new versions](#moving-to-new-versions).
4. Merge to `main` with a green pipeline (lint, unit tests on all Python
   versions, build, docs).
5. Tag and push: `git tag v3.1.0 && git push origin v3.1.0`. The `publish`
   job checks that the tag matches the package version and uploads to PyPI.

## Moving to new versions

When a release is tested against new versions of cardano-node, cardano-cli,
cncli or cardano-wallet, update all of these in the same change:

- the compatibility table in `README.md` (add a row at the top; the docs
  include it from there),
- `LATEST_SUPPORTED_NODE_VERSION` / `LATEST_SUPPORTED_CLI_VERSION`
  (`cardano_tools/cli_tools.py`) and `LATEST_SUPPORTED_CNCLI_VERSION`
  (`cardano_tools/cncli_tools.py`),
- `tests/integration/VERSIONS`,
- the fixtures: rerun `scripts/capture-fixtures.sh` (and the token test with
  `CT_CAPTURE_FIXTURES=1`), review the diff, and fix the code and tests for
  any changed output,
- the "Tested versions" table of the changelog entry.

Then run the integration gate above against the new versions.

## One-time setup

- PyPI: add a GitLab trusted publisher for `viperscience/cardano-tools`,
  workflow file `.gitlab-ci.yml`, environment `pypi`.
- GitLab: protect the `v*` tags (Settings → Repository → Protected tags).
- Read the Docs: import the project; the build is configured by
  `.readthedocs.yaml`.

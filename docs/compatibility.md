# Compatibility

```{include} ../README.md
:start-after: <!-- compatibility-table-start -->
:end-before: <!-- compatibility-table-end -->
```

Each cardano-tools release is tested against the versions in its row: the unit
tests replay real output captured from those binaries, and the integration
tests run against them on a testnet before the release (see
[Testing](development/testing.md)). Other versions may work but are not tested.

- **cardano-node / cardano-cli**: cardano-cli ships with the node; use the
  pair from the same node release. {class}`~cardano_tools.NodeCLI` logs a
  warning when it finds a different `cardano-cli` version.
- **cncli**: {class}`~cardano_tools.Cncli` logs a warning when it finds a
  different version.
- **cardano-wallet**: the HTTP API and the `cardano-wallet` command line of
  that release.
- **Python**: every version in the range runs the unit tests in CI.

## Known problems with the tested versions

cncli 6.8.3 with cardano-node 11.1.3:

- `pool-stake` and `snapshot` fail with "Unexpected array length: expected 3,
  got 2". cncli's main branch has fixed `pool-stake` (not yet released). Until
  then, take the stake for leader logs from cardano-cli; see
  [Leader schedules](guides/leadership.md).
- `sync` cannot start a new database on **preview** ("First block number must
  be positive"). Start the database with cncli 6.8.0, then continue with
  6.8.3. Mainnet and preprod are not affected.
- `ping`, `sync` and `dump-block` crash when given a remote host name; the
  wrapper resolves names in Python first.

## Adding a row

See [Releasing](development/releasing.md#moving-to-new-versions).

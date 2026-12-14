# Changelog

## 3.2.0 — 2026-12-14

### Added

- `NodeCLI.kes_period_info(opcert_file) -> KesPeriodInfo` (`cardano-cli query
  kes-period-info`): whether an operational certificate is valid now, when it
  expires, and whether the chain accepts its issue counter. `KesPeriodInfo` has
  the KES periods, counters, `expiry` (UTC), `slots_until_expiry`, and the
  properties `expired` and `counter_ok`. An expired opcert or a wrong counter
  is a result, not an exception (cardano-cli exits 0 for them); `NodeCLIError`
  means the query failed. The JSON is read from a temporary `--out-file` in
  `working_dir`, which is always deleted, because cardano-cli prints check
  lines on stdout even with `--output-json`.

Release gate (2026-12-14, preview, transactions enabled): 39 passed, 1 skipped,
2 expected failures (same as 3.1.0); `test_operational_certificate` now also
checks `kes_period_info` on a fresh and an expired opcert. Tested versions are
unchanged from 3.0.0.

## 3.1.0 — 2026-12-09

### Added

- `Cncli.sync_argv(host, port=3001, *, resolve=True, service=True)`: the full
  `cncli sync` command line (binary first) that `sync()` and `start_sync()` run,
  for callers that supervise cncli themselves.
- `Cncli.start_sync(..., stdout=..., env=...)`: send cncli's output to
  `subprocess.PIPE` or an open file instead of a log file, and add environment
  variables for the child (for example `NO_COLOR=1`). `log_file` and `stdout`
  together raise `ValueError`. Existing calls behave as before.

Release gate (2026-12-09, preview, transactions enabled): 39 passed, 1 skipped,
2 expected failures (same as 3.0.0). `start_sync(stdout=PIPE, env={"NO_COLOR": "1"})`
was also run against a preprod node for 3 minutes. Tested versions are unchanged
from 3.0.0.

## 3.0.0 — 2026-12-07

Tested against **cardano-node 11.1.3** and **cardano-cli 11.2.3.0** (the CLI
shipped with that node release); see "Tested versions" below.

### Breaking changes

- **Every failure raises.** `NodeCLI` raises `NodeCLIError` (with `.returncode`,
  `.stderr`, `.cli_args`) whenever cardano-cli exits non-zero, cannot be
  started, or times out. 2.x returned empty output and carried on.
  `WalletHTTP`/`WalletCLI` raise `WalletError` (with `.status_code`, `.code`)
  instead of returning `{}`, `[]`, `False` or `None`.
- **No environment mutation.** The node socket is passed to each child process;
  `os.environ` is never modified. Separate `NodeCLI` objects and threads are safe.
- **Commands are argument lists**, never shell-split strings (paths with spaces
  work; values cannot inject arguments). `NodeCLI.run_cli(str)` is deprecated
  and `WalletCLI.run_cli` is removed.
- **Python ≥ 3.10.**
- `NodeCLI(binary_path, socket_path, working_dir, *, network=..., check_version=True,
  ttl_buffer=1000, era="latest", timeout=60)`: everything after `working_dir`
  is keyword-only. `network` accepts `"--testnet-magic 1"` or
  `["--testnet-magic", "1"]`. `era` is now the era command group (`latest`,
  `conway`); legacy `"--babbage-era"` style values warn and map to `latest`.
  A failed version check only logs a warning.
- `get_utxos()` uses JSON output: `TxIx`, `Lovelace` and asset amounts are `int`
  (were `str`; asset amounts were concatenated as strings).
- Return values: `get_mempool_info()`/`get_mempool_next_tx()` return dicts,
  `tx_in_mempool()` returns `bool`, `get_era()` returns `str`; transaction
  helpers (`send_payment`, `register_stake_address`, `register_stake_pool`,
  `update_stake_pool_registration`, `claim_staking_rewards`, `empty_account`)
  return the transaction ID, or the signed file path when `offline=True`;
  `update_kes_keys()` returns the operational certificate path;
  `build_multisignature_scripts()` and the cert/tx builders return `str` paths.
- `sign_transaction()`/`witness_transaction()` write the signed file next to
  the input transaction (2.x wrote to the current directory).
  `witness_transaction()` uses `transaction assemble`.
- Deposits and limits come from the current protocol parameters, not the
  Shelley genesis: `register_stake_address` (`stakeAddressDeposit`, was a
  hard-coded 2 ADA), `register_stake_pool` (`stakePoolDeposit`),
  `generate_stake_pool_deregistration_cert`/`retire_stake_pool`
  (`poolRetireMaxEpoch`, now raises `ValueError` when out of range). Their
  `genesis_file` arguments are ignored.
- `register_stake_pool`/`update_stake_pool_registration` no longer generate
  (unused) owner delegation certificates; delegate owners separately with
  `generate_delegation_cert`.
- `claim_staking_rewards` and `register_stake_address` only spend ADA-only
  UTxOs (spending token UTxOs produced unbalanced transactions).
- `build_mint_transaction`/`build_burn_transaction` raise `ValueError` for
  duplicate names or mismatched quantities and no longer modify the caller's list.
- **Removed:** `NodeCLI.convert_itn_keys` (the Incentivized Testnet is gone),
  `WalletCLI.run_cli`.
- `CardanoNode.stop()` waits for the process to exit and returns its exit code.

### Additions

- **cncli wrapper** (`cardano_tools.cncli_tools`): `Cncli` with `sync`/`start_sync`,
  `ping`, `status`/`is_synced`, `nonce`, `leaderlog` (typed `LeaderLog`, UTC
  times, bech32 pool IDs, VRF key on stdin, stake fetched with `pool-stake`
  when given `socket_path`), `pool_stake` (`PoolStakes`), `leaderlog_stake`,
  `validate` (`ValidatedBlock`), `dump_block` (`Block`, header parsed),
  `challenge`/`sign`/`verify`, `sendslots`/`start_sendtip`, `snapshot`;
  `CncliError` and `CncliDbNotSynced`. Tested with cncli 6.8.3.
- `NodeCLI.stake_snapshot(pool_id) -> StakeSnapshot`: stake for leader logs
  while the released cncli cannot read it from cardano-node 11.
- `register_stake_pool(..., delegate_owners=True)` / `update_stake_pool_registration(...)`:
  owner delegation certificates in the same transaction (off by default).
- `WalletHTTP.join_drep()` (vote delegation; since Conway, needed before
  reward withdrawals) and `WalletHTTP.minimum_coins()`.
- `WalletCLI.create_wallet(..., restoration_mode="from-genesis" | "from-tip")`.
- `NodeCLI.calc_min_utxo(addr, tokens)` (exact, via the CLI), `NodeCLI.get_txid()`,
  `CardanoNode.command()`, `CliResult`, `py.typed`, type hints throughout.
- Exported from `cardano_tools`: `NodeCLIError`, `LeadershipScheduleNotReady`,
  `Tip`, `LeaderSlot`, `CliResult`, `CardanoNodeError`, `WalletError`,
  `LATEST_SUPPORTED_NODE_VERSION`, `LATEST_SUPPORTED_CLI_VERSION`.

### Methods that handle expected failures themselves (`check=False`)

- `NodeCLI.leadership_schedule`: inspects the exit code and stderr to raise
  `LeadershipScheduleNotReady` for the not-ready case and `NodeCLIError` for
  everything else.

No other method relied on stderr or empty stdout to detect an *expected*
condition: in 2.x those checks (`"slot" not in stdout`, `"txhash" not in
stdout`, `"Failed" in stdout`, `if result.stderr`) all detected real failures,
and now raise through the normal `check=True` path.

### Fixes

Highlights (the commit history has the full list): fees were computed from
drafts with smaller (zero) output amounts than the final transaction, so
`send_payment`, `build_send_tx` and `claim_staking_rewards` could underpay
(`FeeTooSmallUTxO`, found on preview); transaction builders use the
exact minimum UTxO from the CLI (the 2.x estimate over-funded outputs);
`WalletHTTP.send_tokens`/`send_batch_tx` use the wallet's minimum ada instead
of an Alonzo constant; `WalletCLI.create_wallet` (missing restoration mode,
rejected by current cardano-wallet); IPv6 relays, mint/burn
name/quantity pairing, mempool queries (missing network flag), string-sorted
UTxO selection, `empty_account` with native assets, `--ttl` →
`--invalid-hereafter`, `--minting-script-file` → `--mint-script-file`,
`WalletHTTP.forget_transaction` (used GET), `update_settings` (ignored its
argument), secrets possibly logged by `WalletCLI.create_wallet`.

### Tooling

- **Documentation site** (`docs/`, Sphinx + MyST, published on Read the Docs):
  getting started, compatibility, 2.x upgrade guide, guides for every
  component, API reference, contributing/testing/releasing. The README is now
  a short entry point; its examples moved to the guides and were corrected for
  the 3.0 API. CI builds the docs with warnings (and broken references) as
  errors.
- **Release gate**: the integration suite (`scripts/integration-test.sh`) runs
  locally on a testnet before every release; it now covers a native-token
  round trip (mint, send, via the wallet, burn), `WalletHTTP` and `WalletCLI`
  against a real cardano-wallet, and cncli.
- uv (`uv sync`, `uv run pytest`, `uv build`), ruff (lint, format, imports).
- CI: lint → unit tests on Python 3.10–3.13 with a fake cardano-cli → build →
  publish on `v*` tags. No live-node jobs.
- `scripts/integration-test.sh` runs `tests/integration` against a real testnet
  node (refuses mainnet). `scripts/capture-fixtures.sh` regenerates the
  unit-test fixtures from a real CLI.

### Tested versions

| Component | Version |
|---|---|
| cardano-node | 11.1.3 |
| cardano-cli | 11.2.3.0 |
| cncli | 6.8.3 |
| Network | preview (`--testnet-magic 2`), preprod (`--testnet-magic 1`) |
| cardano-wallet | v2026-10-07 |
| Python | 3.10, 3.11, 3.12, 3.13 |

Release gate (2026-12-07, preview, `scripts/integration-test.sh`, transactions
enabled): 39 passed, 1 skipped (fixture capture), 2 expected failures (cncli
`pool-stake` against node 11; next-epoch schedule not available yet mid-epoch).

The original plan named cardano-node 11.3.1, which does not exist upstream; 11.1.3
is the latest stable release as of 2026-12-07.

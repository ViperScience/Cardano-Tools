# Changelog

## 3.0.0 — unreleased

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
  `ping`, `status`/`is_synced`, `nonce`, `leaderlog` (typed `LeaderLog`,
  UTC times, bech32 pool IDs, VRF key on stdin), `validate`, `challenge`/`sign`/
  `verify`, `sendslots`/`start_sendtip`, `snapshot`, `pool_stake`; `CncliError`
  and `CncliDbNotSynced`. Tested with cncli 6.8.3.
- `NodeCLI.stake_snapshot(pool_id) -> StakeSnapshot` (`query stake-snapshot`),
  with `for_ledger_set()` giving the pool and total stake a leader log needs.
- `NodeCLI.tip() -> Tip` (typed; `sync_progress` is a float 0–100;
  `slot_in_epoch`/`slots_to_epoch_end` may be `None`).
- `NodeCLI.leadership_schedule(genesis_file, pool_id, which, *, vrf_skey_file=None,
  vrf_skey_text=None) -> list[LeaderSlot]`: JSON output, UTC datetimes, sorted
  by slot; validates the pool ID (hex or bech32) before running the CLI; an
  empty list only when the CLI exits 0; no timeout.
- `LeadershipScheduleNotReady` (a `NodeCLIError`): `which="next"` before the
  next epoch can be computed. cardano-cli 11.2.3.0 reports this as a
  `PastHorizon` error with exit code 1 until roughly 70% through the epoch.
- **VRF key from memory:** `vrf_skey_text=` passes the key envelope on stdin
  (`--vrf-signing-key-file /dev/stdin`), never in argv, files or logs. Verified
  with cardano-cli 11.2.3.0 against a synced preprod node.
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

Highlights (the commit history has the full list): transaction builders use the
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
| Network | preprod (`--testnet-magic 1`) |
| Python | 3.10, 3.11, 3.12, 3.13 |

The original plan named cardano-node 11.3.1, which does not exist upstream; 11.1.3
is the latest stable release as of 2026-12-07.

# Upgrading from 2.x

3.0 changes how failures are reported and tightens many return types. The full
list is in the [changelog](changelog.md); these are the changes most scripts
need to handle.

## Every failure raises

2.x logged most errors and returned empty output, `{}`, `[]`, `False` or
`None`. 3.0 raises:

| Component | Exception | Attributes |
|---|---|---|
| `NodeCLI` | {class}`~cardano_tools.NodeCLIError` | `returncode`, `stderr`, `cli_args` |
| `NodeCLI.leadership_schedule` (next epoch too early) | {class}`~cardano_tools.LeadershipScheduleNotReady` | as above |
| `Cncli` | {class}`~cardano_tools.CncliError`, {class}`~cardano_tools.CncliDbNotSynced` | `returncode`, `error_message`, `stderr`, `cli_args` |
| `WalletHTTP`, `WalletCLI` | {class}`~cardano_tools.WalletError` | `status_code`, `code` |
| `CardanoNode` | {class}`~cardano_tools.CardanoNodeError` | |

Before:

```python
utxos = cli.get_utxos(addr)
if not utxos:  # empty: no funds, or the query failed?
    ...
```

After:

```python
try:
    utxos = cli.get_utxos(addr)
except NodeCLIError as err:
    log.error("query failed (%s): %s", err.returncode, err.stderr)
    raise
if not utxos:  # really no UTxOs
    ...
```

## Constructor arguments

Everything after `working_dir` is keyword-only, and `network` accepts a string
or a list:

```python
# 2.x
cli = NodeCLI(binary, socket, working_dir, "--testnet-magic 1")
# 3.0
cli = NodeCLI(binary, socket, working_dir, network="--testnet-magic 1")
```

`era` is now the command group (`"latest"` by default, or `"conway"`). Old
values like `"--babbage-era"` still work with a `DeprecationWarning`.

## Return values

| Method | 2.x | 3.0 |
|---|---|---|
| `get_utxos` | amounts as `str` (assets concatenated) | amounts as `int` |
| `get_mempool_info`, `get_mempool_next_tx` | text | `dict` |
| `tx_in_mempool` | text | `bool` |
| `get_era` | `int` | `str` |
| `send_payment`, `register_stake_address`, `register_stake_pool`, `update_stake_pool_registration`, `claim_staking_rewards`, `empty_account` | nothing | transaction ID, or the signed file path with `offline=True` |
| `update_kes_keys` | nothing | operational certificate path |
| `CardanoNode.stop` | nothing | exit code |

New typed results: {meth}`~cardano_tools.NodeCLI.tip` returns a
{class}`~cardano_tools.Tip`, and
{meth}`~cardano_tools.NodeCLI.leadership_schedule` returns a list of
{class}`~cardano_tools.LeaderSlot` with UTC datetimes. The 2.x
`get_leadership_schedule` (text) is deprecated.

## Behavior changes

- `sign_transaction` and `witness_transaction` write the signed file next to
  the input transaction (2.x wrote to the current directory).
- Deposits and limits come from the current protocol parameters, not the
  Shelley genesis. The `genesis_file` arguments of `register_stake_pool`,
  `generate_stake_pool_deregistration_cert` and `retire_stake_pool` are ignored.
- `register_stake_pool` no longer creates (unused) owner delegation
  certificates; pass `delegate_owners=True` to delegate in the same transaction.
- `build_mint_transaction` / `build_burn_transaction` raise `ValueError` for
  duplicate names or mismatched quantities.
- `claim_staking_rewards` and `register_stake_address` only spend ADA-only
  UTxOs.

## Removed and deprecated

- Removed: `NodeCLI.convert_itn_keys`, `WalletCLI.run_cli`.
- Deprecated: `NodeCLI.run_cli(cmd: str)` (raises on failure now; use the
  methods instead), `NodeCLI.cli_tip_query` (use `tip()`),
  `NodeCLI.get_leadership_schedule` (use `leadership_schedule()`).

## Python

Python 3.10 or newer is required.

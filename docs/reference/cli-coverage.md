# CLI coverage

Every public method, the command(s) it runs, and how it is tested. Target:
**cardano-node 11.1.3 / cardano-cli 11.2.3.0** (`tests/integration/VERSIONS`).
`<era>` is the era command group, `latest` by default (`NodeCLI(era=...)`).

Status: `ok` works unchanged · `updated` args or parsing changed · `deprecated`
works, emits `DeprecationWarning`, has a replacement · `removed` gone in 3.0.
Methods new in 3.0 are `ok (new)`.

Unit tests are in `tests/` (fake CLI replaying real output from
`tests/fixtures/cli`); integration tests are in `tests/integration/test_node.py`
and run with `scripts/integration-test.sh`.

## `cli_tools.NodeCLI`

| Method | cardano-cli command(s) used | Status | Unit test | Integration test |
|---|---|---|---|---|
| `__init__` / `check_node_version` | `--version` | updated: compares with 11.2.3.0, warns only, `check_version=False` skips | `test_cli_core::test_version_check_*` | `test_version` |
| `_run` (core) | any | ok (new): argv list, per-call socket env, raises `NodeCLIError` | `test_cli_core` | all |
| `run_cli` | any (string, split with shell rules) | deprecated: use the typed methods; now raises on failure | `test_cli_core::test_run_cli_*` | — |
| `tip` | `query tip --output-json` | ok (new) | `test_cli_methods::test_tip*` | `test_tip` |
| `cli_tip_query` | `query tip` | deprecated: use `tip()` | `test_cli_tip_query_deprecated` | — |
| `get_tip` / `get_slot` / `get_epoch` / `get_era` / `get_sync_progress` | `query tip` | updated: via `tip()`; `get_era` returns `str` | `test_tip_wrappers` | `test_tip` |
| `get_protocol_parameters` | `query protocol-parameters --output-json` | updated: explicit JSON, `refresh=` | `test_get_protocol_parameters_cached` | `test_protocol_parameters` |
| `save_protocol_parameters` | (cached `query protocol-parameters`) | updated: writes the cached JSON, returns the path | `test_save_protocol_parameters` | via fee tests |
| `get_mempool_info` | `query tx-mempool <net> info --output-json` | updated: network flag was missing (always failed); returns `dict` | `test_get_mempool_info` | `test_mempool` |
| `get_mempool_next_tx` | `query tx-mempool <net> next-tx --output-json` | updated: as above | `test_get_mempool_next_tx` | `test_mempool` |
| `tx_in_mempool` | `query tx-mempool <net> tx-exists TXID --output-json` | updated: returns `bool`, validates the ID | `test_tx_in_mempool*` | `test_mempool` |
| `get_min_utxo` | — (protocol parameters) | ok: offline estimate, errs high; no longer used for coin selection | `test_get_min_utxo` | `test_protocol_parameters` |
| `calc_min_utxo` | `<era> transaction calculate-min-required-utxo` | ok (new): exact value; used by every transaction builder for change and token outputs | `test_calc_min_utxo*`, `test_*_uses_exact_min_utxo` | `test_offline_key_and_address_commands` |
| `make_address` | `address key-gen`, `<era> stake-address key-gen`, `address build`, `<era> stake-address build` | updated: argv list | `test_make_address*`, `test_paths_with_spaces_*` | `test_offline_key_and_address_commands` |
| `get_key_hash` | `address key-hash` | ok | `test_get_key_hash` | `test_offline_key_and_address_commands` |
| `get_utxos` | `query utxo --address A --output-json` | updated: JSON instead of the text table; `TxIx`, `Lovelace` and token amounts are `int` | `test_get_utxos_*` | `test_payment_address_readable` |
| `query_balance` | `query utxo` | updated: via `get_utxos` | `test_query_balance` | `test_payment_address_readable` |
| `calc_min_fee` | `<era> transaction calculate-min-fee --output-json` | updated: dropped the deprecated `--tx-in-count/--tx-out-count` (args still accepted, ignored); one params file per call instead of a node query | `test_calc_min_fee` | `test_send_payment_to_self` |
| `send_payment` | build-raw, calculate-min-fee, sign, txid, submit | updated: exact ADA→lovelace; returns txid (or signed file when `offline`) | `test_send_payment*` | `test_send_payment_to_self` |
| `register_stake_address` | `<era> stake-address registration-certificate --key-reg-deposit-amt`, build-raw, sign, submit | updated: deposit from protocol parameters (was hard-coded 2 ADA); cert in `working_dir` | `test_register_stake_address` | — (spends a deposit) |
| `generate_kes_keys` | `node key-gen-KES` | ok | `test_generate_kes_keys` | `test_offline_pool_commands` |
| `create_block_producing_keys` | `node key-gen`, `node key-gen-VRF`, `node key-gen-KES`, `node issue-op-cert`, `<era> stake-pool id` | updated: argv list; `--operational-certificate-issue-counter-file` | `test_create_block_producing_keys` | `test_operational_certificate` |
| `update_kes_keys` | `node key-gen-KES`, `node issue-op-cert` | updated: returns the cert path, raises on failure | `test_update_kes_keys*` | `test_operational_certificate` |
| `kes_period_info` | `query kes-period-info --op-cert-file --output-json --out-file` | new (3.2): JSON read from a temporary out-file (stdout has ✓/✗ check lines even with `--output-json`); exits 0 for an expired opcert, so expiry and counter problems are fields of `KesPeriodInfo` | `test_kes_period_info_*`, `test_kes_counter_ok` | `test_operational_certificate` |
| `create_metadata_file` | `<era> stake-pool metadata-hash --pool-metadata-file` | ok | `test_create_metadata_file` | `test_offline_pool_commands` |
| `generate_stake_pool_cert` | `<era> stake-pool registration-certificate`, `<era> stake-pool metadata-hash --pool-metadata-url` | updated: IPv6 relays used `--pool-relay-ipv4`; multi-host relay arg concatenation; `pool_relays=None` crashed; metadata hashed by the CLI (no `requests`) | `test_generate_stake_pool_cert*` | `test_offline_pool_commands` |
| `generate_delegation_cert` | `<era> stake-address stake-delegation-certificate` | updated: certs written to `folder`/`working_dir`, not next to the key | `test_generate_delegation_cert` | `test_offline_pool_commands` |
| `generate_stake_pool_deregistration_cert` | `<era> stake-pool deregistration-certificate`, `query tip`, `stake-pool id` | updated: max epoch from `poolRetireMaxEpoch` (genesis unused); `ValueError` on range | `test_generate_stake_pool_deregistration_cert*` | `test_offline_pool_commands` |
| `build_raw_transaction` | `query utxo`, `query tip`, `<era> transaction build-raw --invalid-hereafter`, `calculate-min-fee` | updated: `--ttl` → `--invalid-hereafter`; numeric UTxO sort (was string sort); drafts cleaned up on error | `test_build_raw_transaction*` | `test_send_payment_to_self` |
| `build_multisignature_scripts` | — (writes JSON) | updated: `atLeast` now allows `required == len(keys)` | `test_build_multisignature_scripts*` | `test_offline_pool_commands` |
| `witness_transaction` | `<era> transaction assemble` | updated: `sign-witness` alias → `assemble`; output next to the tx (was CWD) | `test_witness_transaction` | — |
| `sign_transaction` | `<era> transaction sign` | updated: output next to the tx (was CWD) | `test_sign_transaction*` | `test_send_payment_to_self` |
| `get_txid` | `<era> transaction txid --output-json` | ok (new) | `test_get_txid` | `test_send_payment_to_self` |
| `submit_transaction` | `<era> transaction txid`, `<era> transaction submit` | updated: txid from `transaction txid`, not parsed from submit output | `test_submit_transaction*` | `test_send_payment_to_self` |
| `register_stake_pool` | stake-pool registration-certificate, build-raw, sign, submit | updated: deposit from `stakePoolDeposit` (genesis unused); certificate generated once; `delegate_owners=True` adds owner delegation certificates | `test_register_stake_pool*` | — (spends a deposit) |
| `update_stake_pool_registration` | as above | updated: certificate generated once; `delegate_owners=` as above | `test_update_stake_pool_registration` | — (needs a registered pool) |
| `retire_stake_pool` | deregistration-certificate, build-raw, sign, submit | updated | `test_retire_stake_pool` | — (retires a pool) |
| `get_stake_pool_id` | `<era> stake-pool id` | ok | `test_get_stake_pool_id` | `test_offline_pool_commands` |
| `leadership_schedule` | `query leadership-schedule --output-json [--vrf-signing-key-file /dev/stdin]` | ok (new) | `test_leadership` | `test_leadership_schedule_*` |
| `get_leadership_schedule` | `query leadership-schedule --output-text` | deprecated: use `leadership_schedule()`; raises on failure | `test_deprecated_text_wrapper*` | `test_leadership_schedule_text_wrapper` |
| `get_rewards_balance` | `query stake-address-info --output-json` | updated: unregistered address → 0 | `test_get_rewards_balance*` | `test_offline_key_and_address_commands` |
| `claim_staking_rewards` | stake-address-info, build-raw `--withdrawal`, sign, submit | updated: only ADA-only UTxOs pay the fee | `test_claim_staking_rewards*` | — (needs rewards) |
| `empty_account` | build-raw, calculate-min-fee, sign, submit | updated: native assets are moved too (tx was unbalanced before) | `test_empty_account*` | — |
| `days2slots` / `days2epochs` | — (genesis) | ok | `test_days2*` | `test_days_conversions` |
| `generate_policy` | `<era> transaction policyid` | ok | `test_generate_policy` | `test_offline_pool_commands` |
| `build_send_tx` | utxo, build-raw, calculate-min-fee | updated: `asset_name=None` crashed | `test_build_send_tx*` | — (needs tokens) |
| `build_mint_transaction` | build-raw `--mint --mint-script-file` | updated: names and quantities could be mis-paired (`set()` reordering); caller's list no longer mutated | `test_build_mint_transaction*` | — (mints) |
| `build_burn_transaction` | build-raw `--mint` (negative) `--mint-script-file` | updated: same pairing fix | `test_build_burn_transaction` | — (needs tokens) |
| `convert_itn_keys` | `key convert-itn-*` | **removed**: the Incentivized Testnet is gone | — | — |

## `node_tools.CardanoNode`

| Method | cardano-node command | Status | Unit test | Integration test |
|---|---|---|---|---|
| `command` | `cardano-node run ...` | ok (new): the argv list | `test_node_tools::test_*_command`, `test_pool_mode_requires_keys` | — |
| `start` | `cardano-node run` (flags checked against 11.1.3) | updated: argv list (paths with spaces broke), refuses double start | `test_start_and_stop` | — (would start a second node) |
| `stop` | SIGINT | updated: waits for exit, returns exit code; safe before `start` | `test_start_and_stop` | — |

## `wallet_tools`

cardano-wallet is still maintained (latest release `v2026-10-07`), so the module
was updated rather than deprecated. Endpoints were checked against that
release's `specifications/api/swagger.yaml`. All methods now raise
`WalletError` on failure instead of returning `{}`/`[]`/`False`, and use a
request timeout. `tests/integration/test_wallet.py` and `test_tokens.py` run
them against a cardano-wallet v2026-10-07 server and binary on preview
(network, lookups, errors, minimum coins, fees, payments, batches, tokens,
vote and stake delegation, interactive wallet creation).

### `WalletHTTP`

| Method | Endpoint | Status | Unit test |
|---|---|---|---|
| `get_settings` / `update_settings` | `GET` / `PUT /v2/settings` | updated: `update_settings` ignored its argument | `test_update_settings_sends_given_source`, `test_endpoints` |
| `get_smash_health` | `GET /v2/smash/health` | updated (raise on failure) | `test_endpoints` |
| `get_network_info` / `get_network_params` / `get_latest_block_header` | `GET /v2/network/information`, `/network/parameters`, `/blocks/latest/header` | updated | `test_get_returns_json_*`, `test_endpoints` |
| `get_network_clock` | `GET /v2/network/clock?forceNtpCheck=` | updated: boolean sent as `true`/`false` | `test_boolean_query_params_are_lowercase` |
| `create_wallet` / `create_wallet_from_key` | `POST /v2/wallets` | updated | `test_create_wallet_*`, `test_endpoints` |
| `rename_wallet` / `update_passphrase` / `delete_wallet` | `PUT /v2/wallets/{id}`, `PUT .../passphrase`, `DELETE /v2/wallets/{id}` | updated | `test_endpoints` |
| `get_all_wallets` / `get_wallet` / `get_wallet_by_name` / `get_balance` | `GET /v2/wallets[/{id}]` | updated | `test_get_wallet_by_name`, `test_get_balance`, `test_endpoints` |
| `get_utxo_stats` / `get_utxo_snapshot` | `GET .../statistics/utxos`, `.../utxo` | updated | `test_endpoints` |
| `get_addresses` / `inspect_address` | `GET .../addresses`, `GET /v2/addresses/{addr}` | updated | `test_get_addresses`, `test_endpoints` |
| `get_transaction` / `get_transactions` | `GET .../transactions[/{tx}]` | updated | `test_endpoints` |
| `forget_transaction` | `DELETE .../transactions/{tx}` | updated: used `GET`, so it never forgot anything | `test_forget_transaction_uses_delete` |
| `confirm_tx` | (polls `get_transaction`) | updated: monotonic clock | `test_send_lovelace_wait_confirms`, `test_confirm_tx_expired_and_timeout` |
| `get_assets` / `get_asset` | `GET .../assets[/{policy}[/{name}]]` | updated | `test_endpoints` |
| `estimate_tx_fee` | `POST .../payment-fees` | updated | `test_endpoints` |
| `send_lovelace` / `send_ada` | `POST .../transactions` | updated: `send_ada` sends integer lovelace | `test_send_ada_converts_*`, `test_http_error_raises_*` |
| `send_tokens` / `send_batch_tx` | `POST .../payment-fees`, `POST .../transactions` | updated: minimum ada from the wallet's `minimum_coins` (was a hard-coded Alonzo constant); batch no longer mutates the caller's payments | `test_send_tokens_*`, `test_send_batch_*` |
| `minimum_coins` | `POST /v2/wallets/{id}/payment-fees` | new: per-output minimum lovelace computed by the wallet; a safe upper bound (+4 x `coinsPerUTxOByte` over the exact minimum on preview) | `test_minimum_coins` |
| `join_drep` | `PUT /v2/dreps/{drep}/wallets/{id}` | new: vote delegation (required for reward withdrawals since Conway) | `test_join_drep*` |
| `construct_transaction` / `sign_transaction` / `decode_transaction` / `submit_transaction` | `POST .../transactions-{construct,sign,decode,submit}` | updated | `test_endpoints` |
| `create_migration_plan` / `migrate_wallet` | `POST .../migrations[/plan]` | updated | `test_endpoints` |
| `list_stake_keys` / `list_stake_pools` / `estimate_delegation_fee` | `GET .../stake-keys`, `GET /v2/stake-pools?stake=`, `GET .../delegation-fees` | updated | `test_endpoints` |
| `pool_maintenance_actions` / `trigger_pool_maintenance` | `GET` / `POST /v2/stake-pools/maintenance-actions` | updated | `test_endpoints` |
| `join_stake_pool` / `quit_staking` | `PUT /v2/stake-pools/{pool}/wallets/{id}`, `DELETE /v2/stake-pools/*/wallets/{id}` | updated: `join_stake_pool` returns the transaction | `test_endpoints` |
| `create_account_public_key` / `get_account_public_key` / `get_public_key` | `POST .../keys/{index}`, `GET .../keys`, `GET .../keys/{role}/{index}` | updated | `test_endpoints` |
| `create_policy_id` / `create_policy_key` / `get_policy_key` | `POST .../policy-id`, `POST`/`GET .../policy-key?hash=` | updated: boolean query param | `test_endpoints`, `test_boolean_query_params_are_lowercase` |

### `WalletCLI`

Checked against the v2026-10-07 CLI source and run against the v2026-10-07
binary (`test_wallet.py::test_cli_*`), including the interactive
`create_wallet`.

| Method | cardano-wallet command | Status | Unit test |
|---|---|---|---|
| `recovery_phrase_generate` | `recovery-phrase generate --size=N` | updated: argv list | `test_cli_recovery_phrase` |
| `create_wallet` | `wallet create from-recovery-phrase {from-genesis,from-tip} --port --address-pool-gap NAME` (interactive) | updated: restoration mode was missing (required by v2026-10-07, so every call failed); raises on failure, never logs the terminal buffer | `test_cli_create_wallet_*` |
| `create_wallet_from_key` / `get_all_wallets` / `get_wallet` / `delete_wallet` | `wallet create from-public-key`, `wallet list`, `wallet get`, `wallet delete` (all `--port`) | updated: `--port` was missing on some; raise on failure | `test_cli_commands_are_argv_lists_with_port`, `test_cli_failure_raises` |
| `get_wallet_by_name` / `get_balance` | (via the above) | updated | `test_cli_commands_are_argv_lists_with_port` |
| `get_utxo_stats` / `get_utxo_snapshot` | `wallet utxo`, `wallet utxo-snapshot` | updated | `test_cli_commands_are_argv_lists_with_port` |
| `run_cli` | — | **removed**: used string commands; use the typed methods | — |

## `cncli_tools.Cncli` (cncli 6.8.3)

All new in 3.0. Unit tests replay real cncli output from `tests/fixtures/cncli`.

| Method | cncli command | Status | Unit tests | Integration |
|---|---|---|---|---|
| `version` | `--version` | ok | `test_version*` | `test_version` |
| `ping` | `ping --host --port --network-magic --timeout-seconds` | ok; host names resolved in Python (cncli segfaults on remote names) | `test_ping*`, `test_host_names_resolved_in_python` | `test_ping*` |
| `sync` / `start_sync` / `sync_argv` | `sync --host --port --network-magic --shelley-genesis-hash --db [--use-redb] [--no-service]` | ok; genesis hash computed from the file. Preview from genesis fails in cncli 6.8.3 | `test_sync_*`, `test_start_sync_*` | `synced` fixture |
| `status` / `is_synced` | `status --db --byron-genesis --shelley-genesis` | ok; `CncliDbNotSynced` when behind | `test_status_ok`, `test_not_synced_*` | `synced` fixture |
| `nonce` | `nonce ... --ledger-set \| --epoch` | ok | `test_nonce*` | `test_nonce` |
| `leaderlog` | `leaderlog ... --pool-id --pool-vrf-skey --pool-stake --active-stake --tz` | ok; bech32 → hex, key on stdin, UTC; stake from `pool-stake` with `socket_path=` | `test_leaderlog*` | `test_leaderlog_matches_cardano_cli`, `test_leaderlog_stdin_matches_file` |
| `validate` | `validate --db --hash` | ok; typed `ValidatedBlock` (orphaned flag) | `test_validate*` | `test_validate_and_dump_block` |
| `challenge` / `sign` / `verify` | `challenge`, `sign`, `verify` | ok; `verify` returns False for a bad proof, raises for a key-hash mismatch | `test_challenge`, `test_sign*`, `test_verify*` | `test_sign_and_verify` |
| `sendslots` / `start_sendtip` | `sendslots`, `sendtip` | wrapped; not run (need a PoolTool API key) | `test_sendslots`, `test_start_sendtip` | — |
| `pool_stake` / `leaderlog_stake` | `pool-stake --socket-path --network-magic --network-id --name --output-file` | ok on cncli main (`ba38163`+); **fails against node 11.1.3 with 6.8.3** (real capture). CSV parsed to `PoolStakes`; ledger set → snapshot (next→mark, current→set, prev→go) | `test_pool_stake*`, `test_leaderlog_stake_*` | `test_pool_stake_from_cncli` (xfail on 6.8.3) |
| `snapshot` | `snapshot ... --stake-prefix` | wrapped; fails against node 11.1.3 (6.8.3 and main) | `test_snapshot*` | — |
| `dump_block` | `dump-block --host --port --network-magic --intersect-slot --intersect-hash` | ok; returns the block **after** the point; `Block` with era, block number, slot, prev hash, header hash | `test_dump_block*`, `test_block_byron_is_not_parsed` | `test_validate_and_dump_block` |

`NodeCLI.stake_snapshot` (`query stake-snapshot`) is the stopgap for leader-log
stake while the released cncli can't read it: `test_stake_snapshot*`.

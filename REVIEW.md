# Code review — cardano-tools 3.0

Full review of `cardano_tools/` (plus `examples/`, tests and CI) done for the 3.0
release, against cardano-node 11.1.3 / cardano-cli 11.2.3.0. One entry per
finding: location (2.x code unless noted), problem, severity, resolution.

Severity: **high** = wrong money/keys/security or silent failure in unattended
use; **medium** = wrong result in some cases, or a real hazard with a workaround;
**low** = hygiene.

Summary: 18 high (all fixed), 15 medium (all fixed), 10 low (8 fixed, 2 left as
is). No open high or medium findings.

## High

| # | Location | Problem | Resolution |
|---|---|---|---|
| H1 | `NodeCLI.run_cli` | Exit code ignored; failures return empty stdout and callers continue (e.g. an empty leader schedule looks like "zero blocks"). | Fixed: `_run` raises `NodeCLIError` (returncode, stderr) on any non-zero exit; OSErrors and timeouts too. |
| H2 | `NodeCLI.run_cli` | Sets `os.environ["CARDANO_NODE_SOCKET_PATH"]` for the whole process; two instances or threads race. | Fixed: socket passed in the child's `env` only. Static test guards against `os.environ` writes. |
| H3 | every `NodeCLI` method, `CardanoNode.__exec`, `WalletCLI.run_cli`, `pexpect.spawn` | Commands built as strings then `shlex.split`/`str.split`: paths with spaces break, unquoted values inject arguments (`name` in `WalletCLI.create_wallet`, addresses, pool IDs). | Fixed: argument lists everywhere. Only the deprecated `NodeCLI.run_cli(str)` still parses a string (for external callers). |
| H4 | `WalletCLI.create_wallet` | Bare `except:` logs `repr(child)` — the pexpect buffer, which can contain the echoed recovery phrase and passphrase — and returns as if it succeeded. | Fixed: echo off, secrets never logged, `WalletError` names the failing prompt only. Test asserts no secret in the error. |
| H5 | `WalletHTTP` (all ~40 methods) | Non-2xx responses logged and turned into `{}`/`[]`/`False`/`None`; callers cannot tell failure from "nothing". `quit_staking`, `create_policy_*`, `create_account_public_key` parsed error bodies as results. | Fixed: one `_request` helper raises `WalletError` (status, wallet error code); request bodies (passphrases) are not included. |
| H6 | `WalletHTTP` | No request timeout; an unresponsive wallet server hangs the caller forever. | Fixed: `timeout` (default 30 s) on every request. |
| H7 | `get_leadership_schedule` | Parsed the human-readable table; `flag` undefined (`UnboundLocalError`) when both booleans are False. | Fixed: `leadership_schedule()` uses `--output-json`, returns typed UTC `LeaderSlot`s, distinct `LeadershipScheduleNotReady`; the old method is a deprecated wrapper that validates its flags. |
| H8 | `build_mint_transaction`, `build_burn_transaction` | `list(set(asset_names))` reorders names but quantities stay by index: tokens can be minted/burned in the wrong amounts. Also mutated the caller's list. | Fixed: order preserved, duplicates rejected (`ValueError`), caller's list untouched. |
| H9 | `get_utxos` | Parsed the text table into strings; asset amounts concatenated as strings (`"5" + "3" = "53"`); callers sorted lovelace as strings (`"9" > "10"`), so coin selection picked the wrong UTxOs. | Fixed: `--output-json`, all amounts `int`. |
| H10 | `empty_account` | Spent every UTxO but output only lovelace: any native assets made the tx unbalanced (CLI failure, previously silent). | Fixed: assets carried to the output. |
| H11 | `claim_staking_rewards`, `register_stake_address` | Spent UTxOs holding native assets without returning the assets (unbalanced tx / silent failure). | Fixed: only ADA-only UTxOs are selected. |
| H12 | `register_stake_address` | Deposit hard-coded to 2 ADA in the certificate while the fee calc used `stakeAddressDeposit`; breaks if the parameter changes. | Fixed: both from the current protocol parameters. |
| H13 | `register_stake_pool` | Pool deposit read from the Shelley **genesis** (stale after governance changes). | Fixed: `stakePoolDeposit` from current protocol parameters. |
| H14 | `generate_stake_pool_cert` | IPv6 relays emitted `--pool-relay-ipv4`; multi-host relay arg concatenated without a space; `pool_relays=None` (the default) crashed. | Fixed; tests for each relay type. |
| H15 | `get_mempool_info`, `get_mempool_next_tx`, `tx_in_mempool` | No network flag: always failed on current CLIs (and the failure was swallowed). `tx_in_mempool` returned raw stdout, annotated `bool`. | Fixed: `query tx-mempool <network> <cmd> --output-json`; returns dicts / `bool`. |
| H16 | `sign_transaction`, `witness_transaction` | Signed tx written to the process CWD, not next to the tx; unattended jobs leave files in random places and later steps miss them. | Fixed: written next to the input tx. |
| H17 | `examples/wallet_demo.py`, old `tests/test_wallet_tools.py` | Two recovery phrases committed (testnet wallets; in history since `67d1025`/`1af623c`). | Fixed in the tree (read from env vars). **Action for maintainers:** treat those wallets as public; never reuse the phrases. Rewriting history is optional. |
| H18 | `.gitlab-ci.yml` | CI only ran on runners with a live node; tests were stubs (`pass`) against a live node; no lint. | Fixed: lint + unit matrix (3.10–3.13) with a fake CLI; live tests moved to `scripts/integration-test.sh`. |

## Medium

| # | Location | Problem | Resolution |
|---|---|---|---|
| M1 | `submit_transaction` | Parsed the txid from submit's stdout, whose format changes between CLI versions. | Fixed: txid from `transaction txid --output-json` before submitting. |
| M2 | `build_raw_transaction` and other tx builders | `--ttl` is undocumented in 11.2.3.0 (`--invalid-hereafter` replaces it). `--minting-script-file` likewise (`--mint-script-file`). | Fixed. |
| M3 | `calc_min_fee` | Re-queried and re-wrote protocol parameters on every call; passed `--tx-in-count/--tx-out-count`, which the CLI now ignores (deprecated). | Fixed: cached parameters; deprecated flags dropped (arguments still accepted). |
| M4 | `NodeCLI.__init__` | Default `era="--babbage-era"` was never used; era-based commands hard-coded `latest`. | Fixed: `era` selects the command group (`latest` default); legacy flags warn. |
| M5 | `generate_stake_pool_deregistration_cert` | `eMax` read from genesis instead of current `poolRetireMaxEpoch`. | Fixed. |
| M6 | `build_multisignature_scripts` | `atLeast` rejected `required == len(keys)` (off by one). | Fixed. |
| M7 | `build_send_tx` | `asset_name=None` (the default) crashed on `.encode`. | Fixed. |
| M8 | tx builders | Draft files not removed when an exception occurred mid-build. | Fixed: `try/finally` cleanup; tested on the error path. |
| M9 | `WalletHTTP.forget_transaction` / `update_settings` / boolean query params | `forget` used `GET` (no-op); `update_settings` ignored `smash_source`; `True`/`False` sent instead of `true`/`false`. | Fixed (verified against cardano-wallet v2026-10-07 `swagger.yaml`). |
| M10 | `NodeCLI` / `WalletCLI` | No subprocess timeout; a hung CLI blocks a job forever. | Fixed: 60 s default (`NodeCLI(timeout=)`, `cli.timeout`), none for the leader schedule. |
| M11 | `register_stake_pool` / `update_stake_pool_registration` | Generated owner delegation certificates, then didn't include them, and generated the pool certificate twice. Owners must delegate separately. | Fixed: certificate generated once; new `delegate_owners=True` puts one delegation certificate per owner after the pool certificate (the owner keys already witness the tx). Off by default so existing callers don't change behavior. |
| M12 | `utils.minimum_utxo`, `get_min_utxo`, token tx builders | Alonzo "words" formula; Babbage+ uses `(160 + output size) × coinsPerUTxOByte`. Measured on preprod it errs **high** (999 920 vs exact 969 750 lovelace ADA-only), so outputs are valid but over-funded. | Fixed: new `NodeCLI.calc_min_utxo` (CLI `calculate-min-required-utxo`) is used for every change and token output in `build_raw_transaction`, `build_send_tx`, `build_mint_transaction`, `build_burn_transaction`. `get_min_utxo` stays as the offline estimate. |
| M13 | `WalletHTTP.send_*` (`"withdrawal": "self"`) | Since the Conway era, reward withdrawals require the stake key to delegate its vote to a DRep; wallets without one fail. | Fixed: new `WalletHTTP.join_drep(wallet_id, passphrase, drep)` (`PUT /dreps/{drep}/wallets/{id}`; DRep ID, `abstain` or `no_confidence`). |
| M14 | `WalletHTTP.send_tokens` / `send_batch_tx` | Minimum ADA pre-fill uses a hard-coded Alonzo constant. | Fixed: the wallet computes it. New `minimum_coins()` asks `payment-fees` with zero-ada outputs (the wallet's balancer assigns the minimum to those: `assignMinimalAdaQuantitiesToOutputsWithoutAda` in cardano-balance-transaction) and reads `minimum_coins`. |
| M15 | `WalletCLI` | Flags couldn't be verified against a binary (none installed) — only against documentation. | Checked against the v2026-10-07 CLI parser source (`lib/application/lib/Cardano/Wallet/Application/CLI.hs`). Found: `wallet create from-recovery-phrase` now requires a restoration-mode subcommand, so `create_wallet` always failed. Fixed (`restoration_mode="from-genesis"` default, or `"from-tip"`). Prompts, `--port`, `--address-pool-gap`, `recovery-phrase generate --size` match. Not yet run against the binary itself. |

## Low

| # | Location | Problem | Resolution |
|---|---|---|---|
| L1 | `utils.minimum_utxo` | Mutable default argument `assets=[]`. | Fixed. |
| L2 | `__init__.__version__` | `"2.0.0"` while `pyproject` said 2.1.0. | Fixed: read from package metadata. |
| L3 | `NodeCLI` | Docstrings out of date (return types, units, `-> int` on `get_era`). | Fixed; type hints everywhere, `py.typed`. |
| L4 | `send_payment`, `send_ada` | `amt * 1_000_000` float math (e.g. 1.1 ADA → 1100000.0000000002). | Fixed: `Decimal` / integer lovelace. |
| L5 | `CardanoNode.stop` | `AttributeError` if never started; didn't wait for exit. | Fixed. |
| L6 | `examples/get_shelley_balance.py`, `examples/wallet_demo.py` | `Path + str` `TypeError`; undefined `w1_tokens`. | Fixed. |
| L7 | `convert_itn_keys` | ITN is long gone. | Removed. |
| L8 | `generate_stake_pool_cert` | Downloaded metadata with `requests` (no timeout) to hash it. | Fixed: `stake-pool metadata-hash --pool-metadata-url`. |
| L9 | `register_stake_address` | Leaves its `.cert` in `working_dir` after success. | Left as is: certificates are not secret and are useful records. |
| L10 | `retire_stake_pool` | `cleanup` defaults to `False`, unlike the other tx methods. | Left as is to avoid a silent behavior change; documented. |

## Checked, no finding

- Key material in argv: none. Keys are always passed as file paths; the only
  in-memory key (`vrf_skey_text`) goes to stdin (`/dev/stdin`), verified on
  preprod with cardano-cli 11.2.3.0 and asserted by unit tests.
- Key material in logs / exception messages: argv and stderr only (no key
  contents); wallet request bodies are never logged.
- File permissions: cardano-cli 11.2.3.0 creates `.skey`/`.vkey` files with
  mode 600 (checked); the package writes no signing keys itself.
- Temporary signing-key files: none are created by the package.
- Units: all public amounts are lovelace (`int`) except the documented ADA
  arguments of `send_payment`, `send_ada`, `build_*_tx(ada=)` and `WalletCLI.get_balance`.
- TTL: `invalid-hereafter = tip.slot + ttl_buffer`; KES period = `slot // slotsPerKESPeriod`.

# cardano-wallet

cardano-tools talks to a running
[cardano-wallet](https://github.com/cardano-foundation/cardano-wallet) server,
either over HTTP ({class}`~cardano_tools.WalletHTTP`, recommended) or through
the `cardano-wallet` command line ({class}`~cardano_tools.WalletCLI`). Every
failure raises {class}`~cardano_tools.WalletError` with the HTTP
`status_code` and the wallet's error `code` (for example
`"wrong_encryption_passphrase"`). Passphrases and request bodies are never
logged or included in errors.

## HTTP

```python
import os
from cardano_tools import WalletHTTP

wallet_api = WalletHTTP("http://127.0.0.1", 8090, timeout=30)

wallet_api.get_network_info()["sync_progress"]
```

### Create or restore a wallet

```python
wallet = wallet_api.create_wallet(
    "My Wallet",
    recovery_phrase.split(),          # 15-24 words
    passphrase,                       # spending passphrase, 10+ characters
    restoration_mode="from_tip",      # new wallet; "from_genesis" (default) restores history
)
wid = wallet["id"]

wallet = wallet_api.get_wallet_by_name("My Wallet")   # {} if not found
```

Restoring from genesis can take hours; use `from_tip` for a wallet that has
never been used.

### Balance and addresses

```python
lovelace, assets = wallet_api.get_balance(wid)   # ({"quantity": ..., "unit": "lovelace"}, [...])
addresses = wallet_api.get_addresses(wid)
```

### Send

Keep the passphrase out of scripts, for example in an environment variable:

```python
passphrase = os.environ["WALLET_PASSPHRASE"]

tx = wallet_api.send_ada(wid, rx_address, 10.5, passphrase, wait=True)
tx = wallet_api.send_lovelace(wid, rx_address, 2_000_000, passphrase)
wallet_api.confirm_tx(wid, tx["id"])        # True when in the ledger

wallet_api.estimate_tx_fee(wid, rx_address, 2_000_000)
```

`wait=True` returns once the transaction is in the ledger.

### Native tokens and batches

```python
asset = {"policy_id": policy_id, "asset_name": name_hex, "quantity": 1}
tx = wallet_api.send_tokens(wid, rx_address, [asset], passphrase, wait=True)

tx = wallet_api.send_batch_tx(wid, [
    {"address": addr_a, "amount": {"quantity": 2_000_000, "unit": "lovelace"}},
    {"address": addr_b, "amount": {"quantity": 0, "unit": "lovelace"}, "assets": [asset]},
], passphrase)
```

ADA amounts below an output's minimum are raised to it. The minimum comes from
the wallet itself ({meth}`~cardano_tools.WalletHTTP.minimum_coins`), computed
from the current protocol parameters. It is a safe upper bound: it can be
slightly above the ledger's exact minimum (by 17,240 lovelace on preview,
because the wallet sizes the ADA amount at its largest encoding), never below.
{meth}`~cardano_tools.NodeCLI.calc_min_utxo` gives the exact value.

### Staking and governance

```python
wallet_api.join_drep(wid, passphrase, "abstain")    # or "no_confidence", or drep1...
wallet_api.join_stake_pool(wid, passphrase, pool_id)
wallet_api.quit_staking(wid, passphrase)
```

Since the Conway era, a wallet must delegate its vote (`join_drep`) before it
can withdraw rewards; until then, transactions that withdraw rewards fail.

## Command line

```python
from cardano_tools import WalletCLI

wallet_cli = WalletCLI("/usr/local/bin/cardano-wallet", port=8090)

wallet_cli.get_all_wallets()
wallet = wallet_cli.get_wallet_by_name("My Wallet")
wallet_cli.get_balance(wallet["id"])        # ADA, float

phrase = wallet_cli.recovery_phrase_generate(24)
wallet_cli.create_wallet("New Wallet", phrase, passphrase, restoration_mode="from-tip")
```

`create_wallet` answers the command's interactive prompts; the phrase and
passphrase go only to the child process's terminal. On failure the error names
the prompt that was not reached, never the secrets.

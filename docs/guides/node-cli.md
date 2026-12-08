# Queries and keys

{class}`~cardano_tools.NodeCLI` wraps `cardano-cli`. Simple queries return
Python values; multi-step tasks (payments, pool registration, minting) are
single method calls covered in the other guides.

```python
from cardano_tools import NodeCLI

cli = NodeCLI(
    "/usr/local/bin/cardano-cli",
    "/run/cardano/node.socket",
    "/var/lib/cardano-tools",       # where generated files go
    network="--testnet-magic 1",    # default "--mainnet"; a list also works
    # check_version=True, ttl_buffer=1000, era="latest", timeout=60
)
```

The socket is passed to each `cardano-cli` process in its own environment;
`os.environ` is never changed, so several `NodeCLI` objects (for different
nodes or networks) and threads can be used at once. Commands time out after
`timeout` seconds (60 by default; `None` disables it).

## Chain state

```python
tip = cli.tip()
tip.epoch, tip.slot, tip.block, tip.hash, tip.era
tip.sync_progress        # float, 0-100
tip.slot_in_epoch        # may be None while syncing
tip.slots_to_epoch_end

cli.get_epoch()          # shortcuts for single tip fields
cli.get_slot()
cli.get_era()            # "Conway"

params = cli.get_protocol_parameters()          # dict, cached
params = cli.get_protocol_parameters(refresh=True)
cli.save_protocol_parameters("pparams.json")
```

## Addresses, balances and UTxOs

```python
lovelace = cli.query_balance(addr)

for utxo in cli.get_utxos(addr):
    utxo["TxHash"], utxo["TxIx"], utxo["Lovelace"]   # str, int, int
    # one "<policy_id>.<asset_name_hex>" key per native asset, with an int quantity

ada_only = cli.get_utxos(addr, filter="Lovelace")
with_token = cli.get_utxos(addr, filter=f"{policy_id}.{asset_name_hex}")
```

All amounts are lovelace as `int` (1 ADA = 1,000,000 lovelace), except the
arguments explicitly named in ADA, such as `send_payment(amt, ...)`.

## Keys and addresses

```python
# Payment and stake key pairs plus both addresses, in the working directory:
# NAME.vkey/.skey, NAME_stake.vkey/.skey, NAME.addr, NAME_stake.addr
addr = cli.make_address("wallet1")

key_hash = cli.get_key_hash("wallet1.vkey")
```

cardano-cli writes signing keys with mode 600. cardano-tools never writes key
material itself.

## Minimum UTxO

```python
# Exact, computed by cardano-cli for this output:
cli.calc_min_utxo(addr)                                    # ADA only
cli.calc_min_utxo(addr, {f"{policy_id}.{name_hex}": 1})    # with assets

cli.get_min_utxo()   # offline estimate for an ADA-only output; errs high
```

The transaction builders use `calc_min_utxo`.

## Mempool

```python
cli.get_mempool_info()          # dict: capacity, size, number of txs
cli.get_mempool_next_tx()       # dict
cli.tx_in_mempool(txid)         # bool
```

## Stake

```python
cli.get_rewards_balance(stake_addr)         # lovelace
cli.get_stake_pool_id("cold.vkey")          # pool1...
snapshot = cli.stake_snapshot("pool1...")   # mark/set/go stake (see Leader schedules)
```

## Time conversions

```python
cli.days2slots(7, "shelley-genesis.json")
cli.days2epochs(7, "shelley-genesis.json")
```

## Anything else

For a cardano-cli command without a method, the deprecated
`run_cli("cardano-cli ...")` still works (it raises on failure). Prefer opening
an issue: methods give typed results and are covered by the tests.

# cncli

{class}`~cardano_tools.Cncli` wraps [cncli](https://github.com/cardano-community/cncli),
the community tool for leader logs, chain validation and PoolTool reporting.
Every failure raises {class}`~cardano_tools.CncliError`; a database behind the
chain tip raises its subclass {class}`~cardano_tools.CncliDbNotSynced`.

```python
from cardano_tools import Cncli

cncli = Cncli(
    "/usr/local/bin/cncli",
    "/var/lib/cncli/cncli.db",  # cncli's database (SQLite by default)
    "byron-genesis.json",
    "shelley-genesis.json",
    network="--testnet-magic 1",  # same notation as NodeCLI
    # shelley_transition_epoch=None, use_redb=False, timeout=60, check_version=True
)
```

## Syncing the database

cncli keeps its own database of block headers, synced from a node over the
node-to-node protocol (a host and port, not the socket).

```python
# Run until the database is at the tip, then return (no timeout):
cncli.sync("127.0.0.1", 3001)

# Or keep following the chain in the background:
proc = cncli.start_sync("127.0.0.1", 3001, log_file="cncli-sync.log")
...
proc.terminate()
proc.wait()

cncli.status()  # raises CncliDbNotSynced while behind
cncli.is_synced()  # True / False
```

To run cncli under your own supervisor, read its output as it arrives:

```python
import subprocess

proc = cncli.start_sync("127.0.0.1", 3001, stdout=subprocess.PIPE, env={"NO_COLOR": "1"})
for line in proc.stdout:  # stdout and stderr together; keep reading
    print(line.decode().rstrip())
```

`env` is added to the current environment (cncli colours its log even when the
output is not a terminal). `cncli.sync_argv(host, port)` returns the exact
command line `start_sync` runs, binary first (`service=False` adds
`--no-service`, as `sync` does), if you start the process yourself.

The Shelley genesis hash cncli needs is computed from the genesis file. Run one
sync per database; if a `cncli sync` service already owns the database, only
read from it.

```{note}
cncli 6.8.3 cannot start a new database on **preview** ("First block number
must be positive"). Start it with cncli 6.8.0 until a few blocks are stored,
then continue with 6.8.3. Mainnet and preprod are not affected.
```

## Leader logs

See [Leader schedules](leadership.md#with-cncli). In short:

```python
log = cncli.leaderlog(
    "pool1...",
    ledger_set="next",
    socket_path="/run/cardano/node.socket",
    vrf_skey_file="vrf.skey",
)
```

```python
cncli.nonce("next")  # epoch nonce (hex) for a ledger set
cncli.nonce(epoch=1500)
```

## Stake

```python
stakes = cncli.pool_stake("/run/cardano/node.socket", "set")  # "mark", "set" or "go"
stakes.total  # total active stake (lovelace)
stakes.stake_of("pool1...")  # this pool's stake; 0 if none
stakes.pools  # {pool_id_hex: stake}

pool_stake, active_stake = cncli.leaderlog_stake(socket, "pool1...", "next")
```

`pool_stake` needs a node-local socket. With cncli 6.8.3 and cardano-node
11.1.3 it fails; see [Leader schedules](leadership.md#with-cncli) for the
workaround. `cncli.snapshot(...)` (stake per stake address) has the same
problem and is not fixed upstream yet.

## Node checks and debugging

```python
result = cncli.ping("relay1.example.com", 3001)
result.network_protocol_version, result.handshake_ms, result.duration_ms

block = cncli.validate("a02a1425")  # full or partial block hash, from the database
block.block_number, block.slot, block.hash, block.prev_hash, block.orphaned

# The block that FOLLOWS a point (slot, hash), fetched from a node:
nxt = cncli.dump_block(block.slot, block.hash, "127.0.0.1", 3001)
nxt.era, nxt.block_number, nxt.slot, nxt.prev_hash, nxt.hash
nxt.cbor  # raw block bytes (nxt.cbor_hex as hex)
```

`dump_block` parses the header of Shelley-era and later blocks (block number,
slot, previous hash, and the block hash computed from the header); for Byron
blocks only `era` and `cbor` are set.

Host names are resolved in Python before calling cncli, because cncli 6.8.3
crashes resolving remote names (`resolve=False` turns this off).

## PoolTool

```python
nonce = cncli.challenge("pooltool.io")
signature = cncli.sign("pooltool.io", nonce, vrf_skey_file="vrf.skey")
cncli.verify("pooltool.io", nonce, signature, "vrf.vkey", vrf_vkey_hash)  # True/False

cncli.sendslots("pooltool.json")  # assigned-slot counts (API key in config)
proc = cncli.start_sendtip("pooltool.json", "/usr/local/bin/cardano-node")
```

`sign` and `leaderlog` accept `vrf_skey_text=` instead of a file; the key then
goes to cncli on standard input only.

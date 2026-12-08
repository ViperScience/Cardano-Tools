# Leader schedules

There are two ways to compute a pool's leader schedule: `cardano-cli query
leadership-schedule` through {class}`~cardano_tools.NodeCLI`, and `cncli
leaderlog` through {class}`~cardano_tools.Cncli`. They give the same slots (the
integration tests check this); cncli is much faster once its database is
synced, cardano-cli needs nothing but the node.

## With cardano-cli

```python
from cardano_tools import LeadershipScheduleNotReady

slots = cli.leadership_schedule(
    "shelley-genesis.json",
    "pool1...",            # bech32 or 56-char hex; validated before running
    "current",             # or "next"
    vrf_skey_file="vrf.skey",
)
for s in slots:            # sorted LeaderSlot(slot, time); time is UTC
    print(s.slot, s.time.isoformat())
```

- An empty list means no blocks this epoch; it is only returned when
  cardano-cli succeeds.
- The query takes minutes and has no timeout.
- `"next"` can only be computed late in the epoch (in the last ~30%, once the
  next epoch's nonce is fixed). Before that it raises
  {class}`~cardano_tools.LeadershipScheduleNotReady`:

```python
try:
    slots = cli.leadership_schedule(genesis, pool_id, "next", vrf_skey_file="vrf.skey")
except LeadershipScheduleNotReady:
    ...  # retry later in the epoch
```

## With cncli

cncli computes the schedule from its own database of block headers, which
`cncli sync` keeps up to date (see [cncli](cncli.md)). It also needs the pool's
stake and the total active stake from the ledger snapshot that belongs to the
epoch: **mark** for `next`, **set** for `current`, **go** for `prev`.

```python
from cardano_tools import Cncli

cncli = Cncli(
    "/usr/local/bin/cncli",
    "/var/lib/cncli/cncli.db",
    "byron-genesis.json",
    "shelley-genesis.json",
    network="--testnet-magic 1",
)

log = cncli.leaderlog(
    "pool1...",
    ledger_set="next",
    socket_path="/run/cardano/node.socket",   # stake via `cncli pool-stake`
    vrf_skey_file="vrf.skey",
)
log.epoch, log.sigma, log.epoch_slots, log.epoch_slots_ideal, log.max_performance
for s in log.assigned_slots:   # AssignedSlot(no, slot, slot_in_epoch, time)
    print(s.slot, s.time.isoformat())
```

````{important}
With cncli 6.8.3 and cardano-node 11.1.3, `cncli pool-stake` fails ("Unexpected
array length"). Until a cncli release has the fix, get the stake from
cardano-cli and pass it in:

```python
pool_stake, active_stake = cli.stake_snapshot("pool1...").for_ledger_set("next")
log = cncli.leaderlog("pool1...", pool_stake, active_stake, "next",
                      vrf_skey_file="vrf.skey")
```
````

Times are UTC (cncli's own default is America/Los_Angeles; pass `tz=` to
change). A database behind the chain tip raises
{class}`~cardano_tools.CncliDbNotSynced`. `epoch=` computes a specific epoch
instead of a ledger set; then pass the stake for that epoch yourself.

## The VRF key

Both methods take the key as a file (`vrf_skey_file=`) or as the key file's
text (`vrf_skey_text=`). The text is passed to the CLI on standard input
(`/dev/stdin`): it never appears on the command line, in a file or in logs.
This lets a key be loaded from a secret store:

```python
slots = cli.leadership_schedule(
    genesis, pool_id, "current", vrf_skey_text=secret_store.get("pool/vrf.skey")
)
```

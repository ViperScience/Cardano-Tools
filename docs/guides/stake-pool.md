# Stake pool operations

## Keys

```python
pool_id = cli.create_block_producing_keys("shelley-genesis.json", pool_name="POOL")
```

This creates, in the working directory: the cold keys and counter
(`POOL_cold.vkey/.skey/.counter`), VRF keys (`POOL_vrf.vkey/.skey`), KES keys
(`POOL_kes.vkey/.skey`), the operational certificate (`POOL.cert`) and
`POOL.id`, and returns the pool ID. It needs a running node for the current KES period.

```{warning}
Create cold keys on an offline machine and keep them in secure, offline
storage. Only the VRF key, KES key and operational certificate belong on the
block producer.
```

### KES rotation

```python
cert = cli.update_kes_keys(
    "shelley-genesis.json", "POOL_cold.skey", "POOL_cold.counter", pool_name="POOL"
)
```

New KES keys plus a new operational certificate; returns the certificate path.
Copy the KES signing key and the certificate to the block producer and restart
it.

### Checking the operational certificate

```python
info = cli.kes_period_info("POOL.cert")
info.expired  # the opcert's KES period has run out: rotate now
info.expiry  # UTC datetime it expires (None once expired)
info.slots_until_expiry  # None once expired
info.counter_ok  # the chain will accept this opcert's issue number
info.on_disk_counter, info.node_state_counter  # node_state_counter is None before the first block
info.current_kes_period, info.start_kes_period, info.end_kes_period
```

The node's ledger state answers this (`cardano-cli query kes-period-info`). An
expired opcert or a wrong counter is a result, not an exception;
`NodeCLIError` means the query itself failed. The issue number is accepted if
it equals the last one the chain saw or is one more.

## Metadata

```python
metadata_hash = cli.create_metadata_file(
    {
        "name": "My Pool",
        "description": "...",
        "ticker": "POOL",
        "homepage": "https://example.com",
    }
)
```

Writes `POOL_metadata.json` and returns its hash. Host the file at a public URL
(64 characters at most).

## Registration

```python
relays = [
    {"host-type": "single", "host": "relay1.example.com", "port": 3001},
    {"host-type": "ipv4", "host": "203.0.113.10", "port": 3001},
    {"host-type": "ipv6", "host": "2001:db8::10", "port": 3001},
    {"host-type": "multi", "host": "_cardano._tcp.example.com"},  # SRV, no port
]

txid = cli.register_stake_pool(
    "POOL",
    pool_pledge=500_000_000_000,  # lovelace
    pool_cost=170_000_000,
    pool_margin=1.0,  # percent
    pool_cold_vkey="POOL_cold.vkey",
    pool_cold_skey="POOL_cold.skey",
    pool_vrf_key="POOL_vrf.vkey",
    pool_reward_vkey="owner_stake.vkey",
    owner_stake_vkeys=["owner_stake.vkey"],
    owner_stake_skeys=["owner_stake.skey"],
    payment_addr=payment_addr,
    payment_skey="payment.skey",
    pool_relays=relays,
    pool_metadata_url="https://example.com/POOL_metadata.json",
    pool_metadata_hash=metadata_hash,
    delegate_owners=True,
)
```

- The pool deposit is the current `stakePoolDeposit` protocol parameter.
- Owner stake addresses must already be registered
  ({meth}`~cardano_tools.NodeCLI.register_stake_address`).
- `delegate_owners=True` adds one delegation certificate per owner after the
  pool certificate, so the owners delegate to the pool in the same
  transaction. Without it, delegate separately with
  {meth}`~cardano_tools.NodeCLI.generate_delegation_cert`.
- If `pool_metadata_hash` is omitted, cardano-cli downloads the metadata from
  the URL to hash it.
- `offline=True` returns the signed file instead of submitting.

To change pledge, cost, margin, relays or metadata later, call
{meth}`~cardano_tools.NodeCLI.update_stake_pool_registration` with the same
arguments (no deposit is charged).

### With hardware wallets or offline cold keys

Build the certificate and an unsigned transaction, collect witnesses from each
signer, then assemble and submit:

```python
cert = cli.generate_stake_pool_cert(
    "POOL",
    500_000_000_000,
    170_000_000,
    1.0,
    "POOL_cold.vkey",
    "POOL_vrf.vkey",
    "owner_stake.vkey",
    ["owner_stake.vkey"],
    pool_relays=relays,
    pool_metadata_url="https://example.com/POOL_metadata.json",
    pool_metadata_hash=metadata_hash,
)
pool_deposit = int(cli.get_protocol_parameters()["stakePoolDeposit"])
raw = cli.build_raw_transaction(payment_addr, witness_count=3, certs=[cert], deposits=pool_deposit)

# payment, cold key and owner witnesses, created on their own devices:
signed = cli.witness_transaction(raw, ["payment.witness", "cold.witness", "owner.witness"])
txid = cli.submit_transaction(signed)
```

## Retirement

```python
txid = cli.retire_stake_pool(
    2,  # retire at the end of current epoch + 2
    None,  # genesis_file is no longer used
    "POOL_cold.vkey",
    "POOL_cold.skey",
    "payment.skey",
    payment_addr,
)
```

The number of epochs must be between 1 and the `poolRetireMaxEpoch` protocol
parameter. The deposit returns to the reward account after retirement.

## Running the block producer

See [Running the node](node.md) for starting `cardano-node` with the KES key,
VRF key and operational certificate, and [Leader schedules](leadership.md) for
the pool's schedule.

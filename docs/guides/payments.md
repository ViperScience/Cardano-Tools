# Payments and transactions

## Send ADA

```python
txid = cli.send_payment(10, to_addr, from_addr, "payment.skey")  # 10 ADA
```

`send_payment` selects ADA-only UTxOs from `from_addr` (largest first),
computes the fee and the change, signs and submits, and returns the
transaction ID. Amounts in ADA are converted with `Decimal`, so `1.1` is exactly
1,100,000 lovelace.

Change below the minimum UTxO is not allowed: if the change would be too small,
more UTxOs are added, and if there are none, `NodeCLIError` explains the
shortfall.

## Empty an address

```python
txid = cli.empty_account(to_addr, from_addr, "payment.skey")
```

Sends everything at `from_addr`, native assets included, minus the fee.

## Offline signing

Every transaction method accepts `offline=True`: it builds and signs the
transaction but returns the signed file path instead of submitting.

```python
signed = cli.send_payment(10, to_addr, from_addr, "payment.skey", offline=True)
# ... copy to an online machine ...
txid = cli.submit_transaction(signed)
```

## Build, sign and submit step by step

For transactions that need several signers, such as hardware wallets or
cold keys on another machine:

```python
raw = cli.build_raw_transaction(
    payment_addr,
    witness_count=3,                 # all signatures the tx will carry
    receive_addrs=[addr_a, addr_b],
    payments=[5_000_000, 2_000_000], # lovelace
    certs=["pool.cert"],             # optional certificates
    deposits=0,                      # lovelace taken for deposits
)

# Sign with local keys...
signed = cli.sign_transaction(raw, ["payment.skey", "cold.skey"])
# ...or assemble witness files made elsewhere:
signed = cli.witness_transaction(raw, ["payment.witness", "cold.witness", "owner.witness"])

txid = cli.get_txid(signed)
txid = cli.submit_transaction(signed)
```

Signed files are written next to the transaction file. `build_raw_transaction`
uses `invalid-hereafter = tip + ttl_buffer` (1000 slots by default; set
`NodeCLI(..., ttl_buffer=...)`), so submit within that window.

## Fees

The builders compute fees with `cardano-cli transaction calculate-min-fee` on a
draft of the transaction. The draft always carries amounts at least as large
(in encoded size) as the final transaction, so the fee is never too low.

```python
fee = cli.calc_min_fee("tx.draft", witness_count=2)
```

## Rewards

```python
cli.get_rewards_balance(stake_addr)

# Withdraw everything to receive_addr; fees from receive_addr's ADA-only UTxOs
txid = cli.claim_staking_rewards(stake_addr, "stake.skey", receive_addr, "payment.skey")

# ...or with fees paid by another address
txid = cli.claim_staking_rewards(
    stake_addr, "stake.skey", receive_addr, "payment.skey", payment_addr=fee_addr
)
```

Since the Conway era, a stake address must delegate its vote (to a DRep,
`abstain` or `no_confidence`) before rewards can be withdrawn.

## Stake address registration

```python
txid = cli.register_stake_address(addr, "stake.vkey", "stake.skey", "payment.skey")
```

The deposit is the current `stakeAddressDeposit` protocol parameter.

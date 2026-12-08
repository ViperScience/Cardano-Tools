# Native assets

Minting, sending and burning native tokens (fungible tokens and NFTs) with
simple native-script policies. The integration tests run this whole flow on a
testnet (see `tests/integration/test_tokens.py`).

Asset names are given as text (`"COOL_NFT_00"`) and hex-encoded for you. In
UTxOs, assets appear as `"<policy_id>.<asset_name_hex>"` keys.

## Policy

```python
# A key that will sign minting and burning transactions
cli.make_address("policy")                  # policy.vkey / policy.skey
key_hash = cli.get_key_hash("policy.vkey")

# Optional time lock: no minting or burning after end_slot
end_slot = cli.tip().slot + cli.days2slots(365, "shelley-genesis.json")

script = cli.build_multisignature_scripts(
    "policy",                 # writes policy.json in the working directory
    [key_hash],               # several keys are supported
    "all",                    # "all", "any" or "atLeast" (with required=N)
    end_slot=end_slot,
)
policy_id = cli.generate_policy(script)
```

Keep the policy signing key as safe as a payment key: whoever holds it can mint
until the time lock expires.

## Mint

```python
raw = cli.build_mint_transaction(
    policy_id,
    ["COOL_NFT_00", "COOL_NFT_01"],   # names, paired with quantities by position
    [1, 1],
    payment_addr,                     # pays the fee and receives the tokens
    witness_count=2,                  # payment key + policy key
    minting_script=script,
    tx_metadata="nft_metadata.json",  # optional (e.g. CIP-25 "721" metadata)
    ada=2,                            # optional ADA in the token output
)
signed = cli.sign_transaction(raw, ["payment.skey", "policy.skey"])
txid = cli.submit_transaction(signed)
```

The token output carries at least the exact minimum UTxO for its assets.
Duplicate names, or names and quantities of different lengths, raise
`ValueError`.

CIP-25 metadata for NFTs is plain JSON:

```python
import json

metadata = {
    "721": {
        policy_id: {
            "COOL_NFT_00": {"name": "Cool NFT #0", "image": "ipfs://...", "mediaType": "image/png"},
        },
        "version": "1.0",
    }
}
with open("nft_metadata.json", "w") as f:
    json.dump(metadata, f, indent=2)
```

## Send

```python
raw = cli.build_send_tx(
    to_addr,
    from_addr,
    1,                     # quantity
    policy_id,
    asset_name="COOL_NFT_00",   # None for a token with an empty name
    ada=2,                 # optional; at least the minimum UTxO is sent
)
signed = cli.sign_transaction(raw, ["payment.skey"])
txid = cli.submit_transaction(signed)
```

Other assets in the selected UTxOs are returned to `from_addr`. ADA-only UTxOs
are added only when needed for the fee and minimum values.

## Burn

```python
raw = cli.build_burn_transaction(
    policy_id,
    ["COOL_NFT_00"],
    [1],                   # positive or negative, both mean "burn 1"
    payment_addr,          # holds the tokens and pays the fee
    witness_count=2,
    minting_script=script,
)
signed = cli.sign_transaction(raw, ["payment.skey", "policy.skey"])
txid = cli.submit_transaction(signed)
```

Burning must happen before the policy's time lock expires.

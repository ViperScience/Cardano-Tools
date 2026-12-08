#!/usr/bin/env bash
# Capture real cardano-cli output as unit-test fixtures (tests/fixtures/cli).
#
# Each capture writes NAME.stdout, NAME.stderr and NAME.rc. The unit tests'
# fake cardano-cli replays them, so the parsers are tested against what the
# pinned CLI really prints.
#
# Testnets only. Signing keys are generated in a temporary directory that is
# removed on exit; key contents are never written to the fixture directory.
# The VRF key (CT_VRF_SKEY) is only ever passed to cardano-cli by path.
#
# Usage:
#   CT_CARDANO_CLI=~/.local/bin/cardano-cli CT_NODE_SOCKET=/path/node.socket \
#   [CT_NETWORK="--testnet-magic 1"] [CT_SHELLEY_GENESIS=...] \
#   [CT_POOL_ID=pool1... CT_VRF_SKEY=/path/vrf.skey] [CT_TEST_PAYMENT_ADDR=addr_test1...] \
#   scripts/capture-fixtures.sh
set -euo pipefail

: "${CT_CARDANO_CLI:?set CT_CARDANO_CLI to the cardano-cli binary}"
: "${CT_NODE_SOCKET:?set CT_NODE_SOCKET to the node socket}"
CT_NETWORK="${CT_NETWORK:---testnet-magic 1}"
if [[ "$CT_NETWORK" == *mainnet* ]]; then
    echo "Refusing to run against mainnet." >&2
    exit 2
fi
read -r -a NET <<<"$CT_NETWORK"

OUT="$(cd "$(dirname "$0")/.." && pwd)/tests/fixtures/cli"
mkdir -p "$OUT"
TMP="$(mktemp -d)"
chmod 700 "$TMP"
trap 'rm -rf "$TMP"' EXIT
export CARDANO_NODE_SOCKET_PATH="$CT_NODE_SOCKET"
CLI="$CT_CARDANO_CLI"

# capture NAME cmd args...  -- run the CLI, store stdout/stderr/exit code.
capture() {
    local name="$1"
    shift
    set +e
    "$CLI" "$@" >"$OUT/$name.stdout" 2>"$OUT/$name.stderr"
    echo $? >"$OUT/$name.rc"
    set -e
    printf '%-45s rc=%s\n' "$name" "$(cat "$OUT/$name.rc")"
}

"$CLI" --version | head -1 >"$OUT/VERSION"
capture version --version

# ---- Node queries ----------------------------------------------------------
capture query_tip query tip "${NET[@]}"
capture query_protocol_parameters query protocol-parameters "${NET[@]}"
capture query_tx_mempool_info query tx-mempool "${NET[@]}" info
capture query_tx_mempool_next_tx query tx-mempool "${NET[@]}" next-tx
capture query_tx_mempool_tx_exists query tx-mempool "${NET[@]}" tx-exists \
    0000000000000000000000000000000000000000000000000000000000000000
capture error_no_socket query tip "${NET[@]}" --socket-path "$TMP/no such dir/node.socket"
capture error_bad_address query utxo "${NET[@]}" --address not_an_address --output-json

# A registered stake address: the reward account of the first pool.
POOL1="$("$CLI" query stake-pools "${NET[@]}" --output-json | python3 -c 'import json,sys; print(json.load(sys.stdin)[0])')"
REWARD_HASH="$("$CLI" query pool-state "${NET[@]}" --stake-pool-id "$POOL1" |
    python3 -c 'import json,sys; d=json.load(sys.stdin); print(next(iter(d.values()))["poolParams"]["spsAccountId"]["keyHash"])')"
STAKE_ADDR="$("$CLI" latest stake-address build --stake-key-hash "$REWARD_HASH" "${NET[@]}")"
capture query_stake_address_info query stake-address-info "${NET[@]}" --address "$STAKE_ADDR"

# ---- Offline commands (throwaway keys) --------------------------------------
"$CLI" address key-gen --verification-key-file "$TMP/pay.vkey" --signing-key-file "$TMP/pay.skey"
"$CLI" latest stake-address key-gen --verification-key-file "$TMP/stake.vkey" \
    --signing-key-file "$TMP/stake.skey"
"$CLI" node key-gen --cold-verification-key-file "$TMP/cold.vkey" \
    --cold-signing-key-file "$TMP/cold.skey" \
    --operational-certificate-issue-counter-file "$TMP/cold.counter"
capture address_build address build --payment-verification-key-file "$TMP/pay.vkey" \
    --stake-verification-key-file "$TMP/stake.vkey" "${NET[@]}"
capture address_key_hash address key-hash --payment-verification-key-file "$TMP/pay.vkey"
capture stake_address_build latest stake-address build \
    --stake-verification-key-file "$TMP/stake.vkey" "${NET[@]}"
capture stake_address_info_unregistered query stake-address-info "${NET[@]}" \
    --address "$(cat "$OUT/stake_address_build.stdout")"
capture stake_pool_id latest stake-pool id --cold-verification-key-file "$TMP/cold.vkey"
capture stake_pool_id_hex latest stake-pool id --cold-verification-key-file "$TMP/cold.vkey" \
    --output-hex
echo '{"name":"Test","description":"Test pool","ticker":"TEST","homepage":"https://example.com"}' \
    >"$TMP/meta.json"
capture stake_pool_metadata_hash latest stake-pool metadata-hash --pool-metadata-file "$TMP/meta.json"
KEYHASH="$(cat "$OUT/address_key_hash.stdout")"
echo "{\"type\":\"sig\",\"keyHash\":\"$KEYHASH\"}" >"$TMP/policy.json"
capture transaction_policyid latest transaction policyid --script-file "$TMP/policy.json"

# Fee calculation on a throwaway raw transaction with real protocol parameters.
cp "$OUT/query_protocol_parameters.stdout" "$TMP/pp.json"
ADDR="$(cat "$OUT/address_build.stdout")"
"$CLI" latest transaction build-raw \
    --tx-in 0000000000000000000000000000000000000000000000000000000000000000#0 \
    --tx-out "$ADDR+5000000" --invalid-hereafter 1000 --fee 0 --out-file "$TMP/tx.raw"
capture transaction_calculate_min_fee latest transaction calculate-min-fee \
    --tx-body-file "$TMP/tx.raw" --protocol-params-file "$TMP/pp.json" --witness-count 1
capture transaction_build_raw latest transaction build-raw \
    --tx-in 0000000000000000000000000000000000000000000000000000000000000000#0 \
    --tx-out "$ADDR+5000000" --invalid-hereafter 1000 --fee 200000 --out-file "$TMP/tx2.raw"
capture transaction_sign latest transaction sign --tx-body-file "$TMP/tx2.raw" \
    --signing-key-file "$TMP/pay.skey" "${NET[@]}" --out-file "$TMP/tx2.signed"
capture transaction_txid latest transaction txid --tx-file "$TMP/tx2.signed" --output-json
"$CLI" latest transaction witness --tx-body-file "$TMP/tx2.raw" \
    --signing-key-file "$TMP/pay.skey" "${NET[@]}" --out-file "$TMP/pay.witness"
capture transaction_assemble latest transaction assemble --tx-body-file "$TMP/tx2.raw" \
    --witness-file "$TMP/pay.witness" --out-file "$TMP/tx2.assembled"
capture node_key_gen_kes node key-gen-KES --verification-key-file "$TMP/kes.vkey" \
    --signing-key-file "$TMP/kes.skey"
capture stake_address_registration_certificate latest stake-address registration-certificate \
    --stake-verification-key-file "$TMP/stake.vkey" --key-reg-deposit-amt 2000000 \
    --out-file "$TMP/stake.cert"
POLICY="$(cat "$OUT/transaction_policyid.stdout")"
capture transaction_calculate_min_required_utxo latest transaction calculate-min-required-utxo \
    --protocol-params-file "$TMP/pp.json" --tx-out "$ADDR+0 + 1 $POLICY.4e4654"
capture transaction_calculate_min_required_utxo_ada latest transaction \
    calculate-min-required-utxo --protocol-params-file "$TMP/pp.json" --tx-out "$ADDR+0"
capture error_build_raw_bad_txin latest transaction build-raw --tx-in nothex#0 \
    --tx-out "$ADDR+5000000" --invalid-hereafter 1000 --fee 0 --out-file "$TMP/bad.raw"

# ---- Optional: an address with UTxOs ---------------------------------------
if [[ -n "${CT_TEST_PAYMENT_ADDR:-}" ]]; then
    capture query_utxo query utxo "${NET[@]}" --address "$CT_TEST_PAYMENT_ADDR" --output-json
fi
capture query_utxo_empty query utxo "${NET[@]}" --address "$ADDR" --output-json

# ---- Optional: leadership schedule ------------------------------------------
if [[ -n "${CT_POOL_ID:-}" ]]; then
    capture query_stake_snapshot query stake-snapshot "${NET[@]}" --stake-pool-id "$CT_POOL_ID" \
        --output-json
fi
if [[ -n "${CT_POOL_ID:-}" && -n "${CT_VRF_SKEY:-}" && -n "${CT_SHELLEY_GENESIS:-}" ]]; then
    for which in current next; do
        capture "leadership_schedule_${which}" query leadership-schedule "${NET[@]}" \
            --genesis "$CT_SHELLEY_GENESIS" --stake-pool-id "$CT_POOL_ID" \
            --vrf-signing-key-file "$CT_VRF_SKEY" "--$which" --output-json
    done
    capture leadership_schedule_current_text query leadership-schedule "${NET[@]}" \
        --genesis "$CT_SHELLEY_GENESIS" --stake-pool-id "$CT_POOL_ID" \
        --vrf-signing-key-file "$CT_VRF_SKEY" --current --output-text
    # Same query with the key piped through stdin instead of a file argument.
    capture leadership_schedule_current_stdin query leadership-schedule "${NET[@]}" \
        --genesis "$CT_SHELLEY_GENESIS" --stake-pool-id "$CT_POOL_ID" \
        --vrf-signing-key-file /dev/stdin --current --output-json <"$CT_VRF_SKEY"
fi

echo "Fixtures written to $OUT"

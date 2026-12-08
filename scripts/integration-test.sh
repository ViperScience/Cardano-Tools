#!/usr/bin/env bash
# Run tests/integration against a real, synced cardano-node on a TESTNET.
# Not run in CI. Writes JUnit XML to reports/integration.xml.
#
#   CT_CARDANO_CLI         (required) path to cardano-cli
#   CT_NODE_SOCKET         (required) node socket path
#   CT_CARDANO_NODE        path to cardano-node, for the version report
#   CT_NETWORK             default "--testnet-magic 1" (preprod); mainnet is refused
#   CT_SHELLEY_GENESIS     Shelley genesis of the network (leader schedule, KES tests)
#   CT_POOL_ID, CT_VRF_SKEY            a testnet pool and its VRF signing key
#   CT_TEST_PAYMENT_ADDR, CT_TEST_PAYMENT_SKEY   a funded testnet address
#   CT_ALLOW_TX            must be 1 to run tests that submit transactions
#   CT_CNCLI, CT_CNCLI_DB, CT_BYRON_GENESIS   cncli binary, its database, Byron genesis
#   CT_CNCLI_HOST, CT_CNCLI_PORT              node-to-node endpoint cncli syncs from
#   CT_VRF_VKEY_HASH       VRF key hash (with the .vkey next to CT_VRF_SKEY) for sign/verify
#   CT_WALLET_URL, CT_WALLET_PORT, CT_CARDANO_WALLET   cardano-wallet server and binary
#   CT_WALLET_PHRASE_1/2, CT_WALLET_PASSPHRASE         the public test wallets
#   CT_CAPTURE_FIXTURES    1 = write real captures from the token test
#
# This suite is the release gate: run it in full before tagging a release.
#   CT_PYTHON              Python version to run with (default 3.13)
#
# Variables can also be put in a .env file at the repository root (gitignored;
# see .env.example). Variables already set in the environment take precedence.
#
# Tests whose variables are unset are skipped with the reason; a partial run
# still reports.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ -f .env ]]; then
    while IFS= read -r line; do
        [[ "$line" =~ ^[[:space:]]*(#|$) ]] && continue
        name="${line%%=*}"
        [[ -n "${!name:-}" ]] || eval "export $line"
    done < .env
fi

: "${CT_CARDANO_CLI:?set CT_CARDANO_CLI to the cardano-cli binary}"
: "${CT_NODE_SOCKET:?set CT_NODE_SOCKET to the node socket}"
export CT_NETWORK="${CT_NETWORK:---testnet-magic 1}"
CT_PYTHON="${CT_PYTHON:-3.13}"

if [[ "$CT_NETWORK" == *mainnet* ]]; then
    echo "Refusing to run: CT_NETWORK is mainnet. These tests are for testnets only." >&2
    exit 2
fi

# ---- version report -----------------------------------------------------------
want() { sed -n "s/^$1=//p" tests/integration/VERSIONS; }
cli_version="$("$CT_CARDANO_CLI" --version | head -1 | awk '{print $2}')"
echo "cardano-cli : $cli_version (tested: $(want cardano-cli))"
if [[ "$cli_version" != "$(want cardano-cli)" ]]; then
    echo "WARNING: cardano-cli differs from tests/integration/VERSIONS" >&2
fi
if [[ -n "${CT_CARDANO_NODE:-}" ]]; then
    node_version="$("$CT_CARDANO_NODE" --version | head -1 | awk '{print $2}')"
    echo "cardano-node: $node_version (tested: $(want cardano-node))"
    if [[ "$node_version" != "$(want cardano-node)" ]]; then
        echo "WARNING: cardano-node differs from tests/integration/VERSIONS" >&2
    fi
fi
if [[ -n "${CT_CNCLI:-}" ]]; then
    cncli_version="$("$CT_CNCLI" --version | head -1 | awk '{print $2}')"
    cncli_version="${cncli_version#v}"
    echo "cncli       : $cncli_version (tested: $(want cncli))"
    if [[ "$cncli_version" != "$(want cncli)" ]]; then
        echo "WARNING: cncli differs from tests/integration/VERSIONS" >&2
    fi
fi
echo "network     : $CT_NETWORK"
echo "transactions: $([[ "${CT_ALLOW_TX:-}" == 1 ]] && echo enabled || echo disabled)"
echo

mkdir -p reports
exec uv run --python "$CT_PYTHON" pytest -m integration tests/integration \
    -rsx -v --junitxml=reports/integration.xml "$@"

"""Integration tests against a real, synced node on a testnet.

Run with scripts/integration-test.sh (never in CI). Configuration comes from the
CT_* environment variables documented in that script; tests whose variables are
missing are skipped with the reason.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from cardano_tools import NodeCLI


def env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is not set")
    return value


@pytest.fixture(scope="session")
def network() -> str:
    network = os.environ.get("CT_NETWORK", "--testnet-magic 1")
    if "mainnet" in network:
        pytest.exit("Refusing to run integration tests against mainnet.", returncode=2)
    return network


@pytest.fixture(scope="session")
def cli(network, tmp_path_factory) -> NodeCLI:
    binary = env("CT_CARDANO_CLI")
    socket = env("CT_NODE_SOCKET")
    working_dir = tmp_path_factory.mktemp("cardano tools work")
    return NodeCLI(binary, socket, working_dir, network=network)


@pytest.fixture(scope="session")
def genesis() -> Path:
    return Path(env("CT_SHELLEY_GENESIS"))


@pytest.fixture(scope="session")
def pool_id() -> str:
    return env("CT_POOL_ID")


@pytest.fixture(scope="session")
def vrf_skey() -> Path:
    return Path(env("CT_VRF_SKEY"))


@pytest.fixture(scope="session")
def payment_addr() -> str:
    return env("CT_TEST_PAYMENT_ADDR")


@pytest.fixture(scope="session")
def payment_skey() -> Path:
    return Path(env("CT_TEST_PAYMENT_SKEY"))


@pytest.fixture(scope="session")
def allow_tx() -> None:
    if os.environ.get("CT_ALLOW_TX") != "1":
        pytest.skip("CT_ALLOW_TX=1 is not set (transaction tests submit to the testnet)")


# ---- cncli -------------------------------------------------------------------------
@pytest.fixture(scope="session")
def cncli(network, genesis):
    from cardano_tools import Cncli

    return Cncli(
        env("CT_CNCLI"),
        env("CT_CNCLI_DB"),
        env("CT_BYRON_GENESIS"),
        genesis,
        network=network,
    )


@pytest.fixture(scope="session")
def cncli_node() -> tuple[str, int]:
    """A node-to-node endpoint (host, port) of a node on the same network."""
    return env("CT_CNCLI_HOST"), int(os.environ.get("CT_CNCLI_PORT", "3001"))


@pytest.fixture(scope="session")
def socket_path() -> str:
    return env("CT_NODE_SOCKET")


# ---- transactions and the wallet server ---------------------------------------------
def wait_for_utxo(cli, addr: str, txid: str, timeout: float = 600) -> list[dict]:
    """Wait until a transaction's outputs at ``addr`` are on chain; return them."""
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = [u for u in cli.get_utxos(addr) if u["TxHash"] == txid]
        if found:
            return found
        time.sleep(5)
    pytest.fail(f"transaction {txid} did not reach {addr} within {timeout} s")


@pytest.fixture(scope="session")
def wallet_http():
    from cardano_tools import WalletHTTP

    return WalletHTTP(env("CT_WALLET_URL"), int(env("CT_WALLET_PORT")), timeout=120)


@pytest.fixture(scope="session")
def wallet_passphrase() -> str:
    return env("CT_WALLET_PASSPHRASE")


@pytest.fixture(scope="session")
def test_wallet(wallet_http, wallet_passphrase) -> dict:
    """The public test wallet 1 (get or restore from the tip); returns its JSON."""
    import time

    phrase = env("CT_WALLET_PHRASE_1").split()
    wallet = wallet_http.get_wallet_by_name("cardano-tools test 1")
    if not wallet:
        wallet = wallet_http.create_wallet(
            "cardano-tools test 1", phrase, wallet_passphrase, restoration_mode="from_tip"
        )
    for _ in range(60):
        wallet = wallet_http.get_wallet(wallet["id"])
        if wallet["state"]["status"] == "ready":
            return wallet
        time.sleep(5)
    pytest.fail(f"test wallet not ready: {wallet['state']}")


@pytest.fixture(scope="session")
def funded_wallet(cli, wallet_http, test_wallet, allow_tx, payment_addr, payment_skey) -> dict:
    """Test wallet 1 with at least 20 ADA, topped up from CT_TEST_PAYMENT_ADDR if needed."""
    import time

    wid = test_wallet["id"]
    lovelace, _ = wallet_http.get_balance(wid)
    if lovelace["quantity"] < 20_000_000:
        address = wallet_http.get_addresses(wid)[0]
        cli.send_payment(50, address, payment_addr, payment_skey)
        for _ in range(120):
            lovelace, _ = wallet_http.get_balance(wid)
            if lovelace["quantity"] >= 20_000_000:
                break
            time.sleep(5)
        else:
            pytest.fail("the funding transaction never reached the test wallet")
    return wallet_http.get_wallet(wid)


def assert_wallet_minimum(cli, wallet_minimum: int, exact: int) -> None:
    """The wallet's minimum ADA is a safe upper bound of the ledger's exact one:
    never below, and at most 8 bytes x coinsPerUTxOByte above (the wallet sizes
    the ADA amount at its largest encoding; measured +4 bytes on preview)."""
    per_byte = int(cli.get_protocol_parameters()["utxoCostPerByte"])
    assert exact <= wallet_minimum <= exact + 8 * per_byte, (wallet_minimum, exact)

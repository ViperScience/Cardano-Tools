"""WalletHTTP and WalletCLI against a real cardano-wallet server on a testnet.

Uses the public test wallets (CT_WALLET_PHRASE_1/2; recovery phrases that were
committed in cardano-tools 2.x history, so never use them for real funds).
Tests that move ADA need CT_ALLOW_TX=1; the wallet is funded from
CT_TEST_PAYMENT_ADDR and pays back to it.
"""

from __future__ import annotations

import os

import pytest

from cardano_tools import WalletCLI, WalletError

from .conftest import assert_wallet_minimum

pytestmark = pytest.mark.integration


# ---- HTTP: read-only ----------------------------------------------------------------
def test_network(wallet_http):
    info = wallet_http.get_network_info()
    assert info["sync_progress"]["status"] == "ready"
    params = wallet_http.get_network_params()
    assert params["epoch_length"]["quantity"] > 0


def test_wallet_lookup(wallet_http, test_wallet):
    assert wallet_http.get_wallet(test_wallet["id"])["name"] == "cardano-tools test 1"
    assert wallet_http.get_wallet_by_name("CARDANO-TOOLS TEST 1")["id"] == test_wallet["id"]
    assert any(w["id"] == test_wallet["id"] for w in wallet_http.get_all_wallets())
    addresses = wallet_http.get_addresses(test_wallet["id"])
    assert addresses and all(a.startswith("addr_test1") for a in addresses)
    assert wallet_http.inspect_address(addresses[0])["address_style"] == "Shelley"
    assert "distribution" in wallet_http.get_utxo_stats(test_wallet["id"])


def test_unknown_wallet_raises(wallet_http):
    with pytest.raises(WalletError) as exc_info:
        wallet_http.get_wallet("0" * 40)
    assert exc_info.value.status_code == 404
    assert exc_info.value.code == "no_such_wallet"


def test_wrong_passphrase_raises(wallet_http, funded_wallet, payment_addr):
    with pytest.raises(WalletError) as exc_info:
        wallet_http.send_lovelace(funded_wallet["id"], payment_addr, 1_000_000, "xq-not-it-91")
    assert exc_info.value.status_code == 403
    assert "xq-not-it-91" not in str(exc_info.value)


def test_minimum_coins_match_cardano_cli(cli, wallet_http, funded_wallet, payment_addr):
    payment = {"address": payment_addr, "amount": {"quantity": 0, "unit": "lovelace"}}
    (minimum,) = wallet_http.minimum_coins(funded_wallet["id"], [payment])
    assert_wallet_minimum(cli, minimum, cli.calc_min_utxo(payment_addr))


def test_estimate_fee(wallet_http, funded_wallet, payment_addr):
    fee = wallet_http.estimate_tx_fee(funded_wallet["id"], payment_addr, 2_000_000)
    assert 0 < fee["estimated_min"]["quantity"] <= fee["estimated_max"]["quantity"]


# ---- HTTP: transactions ---------------------------------------------------------------
def test_send_lovelace_back(cli, wallet_http, funded_wallet, wallet_passphrase, payment_addr):
    from .conftest import wait_for_utxo

    tx = wallet_http.send_lovelace(
        funded_wallet["id"], payment_addr, 2_000_000, wallet_passphrase, wait=True
    )
    assert tx["status"] == "in_ledger"
    outs = wait_for_utxo(cli, payment_addr, tx["id"])
    assert [u["Lovelace"] for u in outs].count(2_000_000) == 1
    assert wallet_http.get_transaction(funded_wallet["id"], tx["id"])["id"] == tx["id"]


def test_send_batch(wallet_http, funded_wallet, wallet_passphrase, payment_addr):
    payments = [
        {"address": payment_addr, "amount": {"quantity": 1, "unit": "lovelace"}},
        {"address": payment_addr, "amount": {"quantity": 1_500_000, "unit": "lovelace"}},
    ]
    tx = wallet_http.send_batch_tx(funded_wallet["id"], payments, wallet_passphrase, wait=True)
    assert tx["status"] == "in_ledger"
    assert payments[0]["amount"]["quantity"] == 1  # raised in the request only


def test_delegate_vote_and_stake(wallet_http, funded_wallet, wallet_passphrase, pool_id):
    """Since Conway, withdrawals need a vote delegation: join_drep, then a pool.

    Joins CT_POOL_ID if the wallet server knows it; a freshly started server's
    pool registry can lag the chain, so otherwise any pool it lists.
    """
    wid = funded_wallet["id"]
    known = [p["id"] for p in wallet_http.list_stake_pools(1_000_000_000)]
    assert known, "the wallet server lists no stake pools"
    target = pool_id if pool_id in known else known[0]
    try:
        tx = wallet_http.join_drep(wid, wallet_passphrase, "abstain")
        assert wallet_http.confirm_tx(wid, tx["id"]) is True
    except WalletError as err:
        if err.code != "same_vote":  # an earlier run already voted "abstain"
            raise
    try:
        tx = wallet_http.join_stake_pool(wid, wallet_passphrase, target)
        assert wallet_http.confirm_tx(wid, tx["id"]) is True
    except WalletError as err:
        if err.code not in ("pool_already_joined", "pool_already_joined_same_vote"):
            raise
    assert wallet_http.list_stake_keys(wid)["ours"]


# ---- CLI (the cardano-wallet binary) ------------------------------------------------------
@pytest.fixture(scope="module")
def wallet_cli():
    binary = os.environ.get("CT_CARDANO_WALLET")
    if not binary:
        pytest.skip("CT_CARDANO_WALLET is not set")
    return WalletCLI(binary, port=int(os.environ["CT_WALLET_PORT"]), timeout=120)


def test_cli_recovery_phrase_generate(wallet_cli):
    for size in (15, 24):
        assert len(wallet_cli.recovery_phrase_generate(size).split()) == size


def test_cli_reads_wallets(wallet_cli, test_wallet):
    wid = test_wallet["id"]
    assert any(w["id"] == wid for w in wallet_cli.get_all_wallets())
    assert wallet_cli.get_wallet(wid)["name"] == "cardano-tools test 1"
    assert wallet_cli.get_wallet_by_name("cardano-tools test 1")["id"] == wid
    assert wallet_cli.get_balance(wid) >= 0
    assert "distribution" in wallet_cli.get_utxo_stats(wid)
    assert "entries" in wallet_cli.get_utxo_snapshot(wid)


def test_cli_create_and_delete_wallet(wallet_cli, wallet_http, wallet_passphrase):
    """Interactive create (pexpect) with public test wallet 2, then delete it."""
    phrase = os.environ.get("CT_WALLET_PHRASE_2")
    if not phrase:
        pytest.skip("CT_WALLET_PHRASE_2 is not set")
    name = "cardano-tools test 2"
    existing = wallet_http.get_wallet_by_name(name)
    if existing:
        wallet_cli.delete_wallet(existing["id"])
    wallet_cli.create_wallet(name, phrase, wallet_passphrase, restoration_mode="from-tip")
    created = wallet_cli.get_wallet_by_name(name)
    assert created
    wallet_cli.delete_wallet(created["id"])
    assert wallet_cli.get_wallet_by_name(name) == {}


def test_cli_errors_raise(wallet_cli):
    with pytest.raises(WalletError):
        wallet_cli.get_wallet("0" * 40)

"""Native-token round trip on a testnet: mint, send to self, via the wallet, burn.

Spends test ADA (CT_ALLOW_TX=1). The steps run in order and share one
throwaway policy; each later step is skipped if an earlier one failed. With
CT_CAPTURE_FIXTURES=1 the multi-asset UTxO set after minting is written to
tests/fixtures/cli/query_utxo_multiasset.* (a real capture for unit tests).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from .conftest import assert_wallet_minimum, wait_for_utxo

pytestmark = pytest.mark.integration

TOKEN = "CTTEST"
TOKEN_HEX = TOKEN.encode().hex()
MINTED = 3
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "cli"

state: dict = {}


def _require(*steps: str) -> None:
    missing = [s for s in steps if not state.get(s)]
    if missing:
        pytest.skip(f"earlier step(s) did not complete: {', '.join(missing)}")


def _token_count(cli, addr: str, policy_id: str) -> int:
    asset = f"{policy_id}.{TOKEN_HEX}"
    return sum(u.get(asset, 0) for u in cli.get_utxos(addr))


@pytest.fixture(scope="module")
def policy(cli, allow_tx, tmp_path_factory) -> dict:
    """A throwaway policy: one signing key, valid for ~1 day of slots."""
    folder = tmp_path_factory.mktemp("policy keys")
    cli.make_address("policy", folder=folder)
    key_hash = cli.get_key_hash(folder / "policy.vkey")
    end_slot = cli.tip().slot + 86_400
    script = cli.build_multisignature_scripts(
        "policy", [key_hash], "all", end_slot=end_slot, folder=folder
    )
    return {
        "script": script,
        "skey": folder / "policy.skey",
        "id": cli.generate_policy(script),
    }


def _submit(cli, raw_tx: str, skeys: list) -> str:
    return cli.submit_transaction(cli.sign_transaction(raw_tx, skeys))


def test_mint(cli, policy, payment_addr, payment_skey):
    before = _token_count(cli, payment_addr, policy["id"])
    raw = cli.build_mint_transaction(
        policy["id"], [TOKEN], [MINTED], payment_addr, 2, policy["script"]
    )
    txid = _submit(cli, raw, [payment_skey, policy["skey"]])
    (out,) = [
        u for u in wait_for_utxo(cli, payment_addr, txid) if u.get(f"{policy['id']}.{TOKEN_HEX}")
    ]
    assert out[f"{policy['id']}.{TOKEN_HEX}"] == MINTED
    assert out["Lovelace"] >= cli.calc_min_utxo(
        payment_addr, {f"{policy['id']}.{TOKEN_HEX}": MINTED}
    )
    assert _token_count(cli, payment_addr, policy["id"]) == before + MINTED
    if os.environ.get("CT_CAPTURE_FIXTURES") == "1":
        result = cli._run(["query", "utxo", *cli.network, "--address", payment_addr,
                           "--output-json"])  # fmt: skip
        (FIXTURES / "query_utxo_multiasset.stdout").write_text(result.stdout + "\n")
        (FIXTURES / "query_utxo_multiasset.stderr").write_text(result.stderr)
        (FIXTURES / "query_utxo_multiasset.rc").write_text(f"{result.returncode}\n")
    state["minted"] = True


def test_send_token_to_self(cli, policy, payment_addr, payment_skey):
    _require("minted")
    raw = cli.build_send_tx(payment_addr, payment_addr, 1, policy["id"], asset_name=TOKEN)
    txid = _submit(cli, raw, [payment_skey])
    outs = wait_for_utxo(cli, payment_addr, txid)
    assert sum(u.get(f"{policy['id']}.{TOKEN_HEX}", 0) for u in outs) == MINTED
    state["sent_to_self"] = True


def test_send_token_through_wallet(
    cli, policy, payment_addr, payment_skey, wallet_http, funded_wallet, wallet_passphrase
):
    """cardano-cli sends one token to the wallet; the wallet sends it back."""
    _require("minted")
    wid = funded_wallet["id"]
    wallet_addr = wallet_http.get_addresses(wid)[0]
    raw = cli.build_send_tx(wallet_addr, payment_addr, 1, policy["id"], asset_name=TOKEN)
    txid = _submit(cli, raw, [payment_skey])
    for _ in range(120):
        _, assets = wallet_http.get_balance(wid)
        held = [a for a in assets if a["policy_id"] == policy["id"]]
        if held:
            break
        time.sleep(5)
    else:
        pytest.fail(f"wallet never saw the token (tx {txid})")
    assert held[0]["asset_name"] == TOKEN_HEX and held[0]["quantity"] == 1

    asset = {"policy_id": policy["id"], "asset_name": TOKEN_HEX, "quantity": 1}
    minimum = wallet_http.minimum_coins(
        wid, [{"address": payment_addr, "amount": {"quantity": 0, "unit": "lovelace"},
               "assets": [asset]}]
    )[0]  # fmt: skip
    exact = cli.calc_min_utxo(payment_addr, {f"{policy['id']}.{TOKEN_HEX}": 1})
    assert_wallet_minimum(cli, minimum, exact)
    tx = wallet_http.send_tokens(wid, payment_addr, [asset], wallet_passphrase, wait=True)
    assert tx["status"] == "in_ledger"
    wait_for_utxo(cli, payment_addr, tx["id"])
    assert _token_count(cli, payment_addr, policy["id"]) == MINTED
    state["wallet_round_trip"] = True


def test_burn(cli, policy, payment_addr, payment_skey):
    _require("minted")
    held = _token_count(cli, payment_addr, policy["id"])
    assert held >= 1
    raw = cli.build_burn_transaction(
        policy["id"], [TOKEN], [held], payment_addr, 2, policy["script"]
    )
    txid = _submit(cli, raw, [payment_skey, policy["skey"]])
    wait_for_utxo(cli, payment_addr, txid)
    assert _token_count(cli, payment_addr, policy["id"]) == 0


def test_capture_fixture_is_valid():
    """If a capture was written, it parses and holds the minted token."""
    path = FIXTURES / "query_utxo_multiasset.stdout"
    if os.environ.get("CT_CAPTURE_FIXTURES") != "1" or not path.exists():
        pytest.skip("CT_CAPTURE_FIXTURES=1 not set")
    data = json.loads(path.read_text())
    assert any(len(v["value"]) > 1 for v in data.values())

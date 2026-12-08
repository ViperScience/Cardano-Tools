"""cardano-wallet clients, with HTTP mocked and a fake wallet binary."""

from __future__ import annotations

import json
import stat
import sys

import pytest
import requests

from cardano_tools import WalletCLI, WalletError, WalletHTTP

PASSPHRASE = "correct horse battery staple"


class FakeResponse:
    def __init__(self, status: int, body=None):
        self.status_code = status
        self.ok = 200 <= status < 300
        self.content = b"" if body is None else json.dumps(body).encode()
        self.text = self.content.decode()

    def json(self):
        return json.loads(self.text)


@pytest.fixture
def http(monkeypatch):
    """WalletHTTP with requests.request replaced; ``http.calls`` records requests."""
    responses: list[FakeResponse] = []
    calls: list[dict] = []

    def fake_request(method, url, **kwargs):
        calls.append({"method": method, "url": url, **kwargs})
        return responses.pop(0) if responses else FakeResponse(200, {})

    monkeypatch.setattr(requests, "request", fake_request)
    client = WalletHTTP("http://wallet", 8090, timeout=5)
    client.responses = responses
    client.calls = calls
    return client


def test_get_returns_json_and_uses_timeout(http):
    http.responses.append(FakeResponse(200, {"network_tip": {"slot_number": 1}}))
    assert http.get_network_info() == {"network_tip": {"slot_number": 1}}
    call = http.calls[0]
    assert (call["method"], call["url"]) == ("GET", "http://wallet:8090/v2/network/information")
    assert call["timeout"] == 5


def test_http_error_raises_with_code_and_hides_body(http, caplog):
    http.responses.append(
        FakeResponse(403, {"code": "wrong_encryption_passphrase", "message": "Nope."})
    )
    with pytest.raises(WalletError) as exc_info:
        http.send_lovelace("w1", "addr_test1...", 1_000_000, PASSPHRASE)
    err = exc_info.value
    assert err.status_code == 403
    assert err.code == "wrong_encryption_passphrase"
    assert "Nope." in str(err)
    assert PASSPHRASE not in str(err)
    assert PASSPHRASE not in caplog.text


def test_connection_error_raises(http, monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(requests, "request", boom)
    with pytest.raises(WalletError, match="refused"):
        http.get_settings()


def test_non_json_success_body_raises(http):
    resp = FakeResponse(200)
    resp.content, resp.text = b"<html>", "<html>"
    http.responses.append(resp)
    with pytest.raises(WalletError, match="not JSON"):
        http.get_settings()


def test_forget_transaction_uses_delete(http):
    http.responses.append(FakeResponse(204))
    assert http.forget_transaction("w1", "tx1") is None
    assert http.calls[0]["method"] == "DELETE"
    assert http.calls[0]["url"].endswith("/v2/wallets/w1/transactions/tx1")


def test_update_settings_sends_given_source(http):
    http.responses.append(FakeResponse(204))
    http.update_settings("https://smash.example.com")
    assert http.calls[0]["json"] == {
        "settings": {"pool_metadata_source": "https://smash.example.com"}
    }


@pytest.mark.parametrize("flag, expected", [(True, "true"), (False, "false")])
def test_boolean_query_params_are_lowercase(http, flag, expected):
    http.get_network_clock(force_ntp_check=flag)
    http.get_policy_key("w1", hash_format=flag)
    assert http.calls[0]["params"] == {"forceNtpCheck": expected}
    assert http.calls[1]["params"] == {"hash": expected}


def test_send_ada_converts_to_integer_lovelace(http):
    http.responses.append(FakeResponse(202, {"id": "tx1"}))
    http.send_ada("w1", "addr_test1...", 1.1, PASSPHRASE)
    amount = http.calls[0]["json"]["payments"][0]["amount"]
    assert amount == {"quantity": 1_100_000, "unit": "lovelace"}


def test_send_lovelace_wait_confirms(http):
    http.responses += [
        FakeResponse(202, {"id": "tx1"}),
        FakeResponse(200, {"id": "tx1", "status": "in_ledger"}),
        FakeResponse(200, {"id": "tx1", "status": "in_ledger"}),
    ]
    assert http.send_lovelace("w1", "a", 1, PASSPHRASE, wait=True)["status"] == "in_ledger"


def test_confirm_tx_expired_and_timeout(http, monkeypatch):
    http.responses.append(FakeResponse(200, {"status": "expired"}))
    assert http.confirm_tx("w1", "tx1") is False
    http.responses.append(FakeResponse(200, {"status": "pending"}))
    with pytest.raises(WalletError, match="Timeout"):
        http.confirm_tx("w1", "tx1", timeout=-1)


def _min_coins(*values):
    return FakeResponse(
        202, {"minimum_coins": [{"quantity": v, "unit": "lovelace"} for v in values]}
    )


def test_send_tokens_raises_lovelace_to_wallet_minimum(http):
    http.responses += [_min_coins(1_189_560), FakeResponse(202, {"id": "tx1"})]
    assets = [{"policy_id": "ab" * 28, "asset_name": "4e4654", "quantity": 1}]
    http.send_tokens("w1", "a", assets, PASSPHRASE, lovelace_amount=1)
    fees, send = http.calls
    assert fees["url"].endswith("/wallets/w1/payment-fees")
    # The estimate asks with zero ada so the wallet assigns the minimum itself.
    assert fees["json"]["payments"][0]["amount"]["quantity"] == 0
    assert fees["json"]["payments"][0]["assets"] == assets
    assert "passphrase" not in fees["json"]
    assert send["json"]["payments"][0]["amount"]["quantity"] == 1_189_560


def test_send_tokens_keeps_larger_amount(http):
    http.responses += [_min_coins(1_189_560), FakeResponse(202, {"id": "tx1"})]
    assets = [{"policy_id": "ab" * 28, "asset_name": "4e4654", "quantity": 1}]
    http.send_tokens("w1", "a", assets, PASSPHRASE, lovelace_amount=5_000_000)
    assert http.calls[1]["json"]["payments"][0]["amount"]["quantity"] == 5_000_000


def test_send_batch_raises_each_payment_and_keeps_callers_list(http):
    http.responses += [_min_coins(969_750, 1_189_560), FakeResponse(202, {"id": "tx1"})]
    payments = [
        {"address": "a", "amount": {"quantity": 1, "unit": "lovelace"}},
        {"address": "b", "amount": {"quantity": 9_000_000, "unit": "lovelace"}},
    ]
    http.send_batch_tx("w1", payments, PASSPHRASE)
    assert payments[0]["amount"]["quantity"] == 1  # caller's list not modified
    sent = http.calls[1]["json"]["payments"]
    assert [p["amount"]["quantity"] for p in sent] == [969_750, 9_000_000]


def test_minimum_coins(http):
    http.responses.append(_min_coins(969_750))
    payment = {"address": "a", "amount": {"quantity": 7, "unit": "lovelace"}}
    assert http.minimum_coins("w1", [payment]) == [969_750]
    assert payment["amount"]["quantity"] == 7


@pytest.mark.parametrize(
    "drep",
    ["abstain", "no_confidence", "drep1wqaz0q0zhtxlgn0ewssevn2mrtm30fgh2g7hr7z9rj5856457mm",
     "drep_vkh15k6929drl7xt0spvudgcxndryn4kmlzpk4meed0xhqe254czjh2"],
)  # fmt: skip
def test_join_drep(http, drep):
    http.responses.append(FakeResponse(202, {"id": "tx1"}))
    assert http.join_drep("w1", PASSPHRASE, drep) == {"id": "tx1"}
    call = http.calls[0]
    assert (call["method"], call["url"]) == (
        "PUT",
        f"http://wallet:8090/v2/dreps/{drep}/wallets/w1",
    )
    assert call["json"] == {"passphrase": PASSPHRASE}


@pytest.mark.parametrize("drep", ["", "pool1abc", "abstain/../x", "yes"])
def test_join_drep_rejects_invalid(http, drep):
    with pytest.raises(ValueError):
        http.join_drep("w1", PASSPHRASE, drep)
    assert http.calls == []


def test_get_wallet_by_name(http):
    http.responses.append(FakeResponse(200, [{"name": "Alice", "id": "1"}]))
    assert http.get_wallet_by_name("alice") == {"name": "Alice", "id": "1"}
    http.responses.append(FakeResponse(200, []))
    assert http.get_wallet_by_name("bob") == {}


def test_get_balance(http):
    http.responses.append(
        FakeResponse(200, {"balance": {"total": {"quantity": 5}}, "assets": {"total": []}})
    )
    assert http.get_balance("w1") == ({"quantity": 5}, [])


def test_get_addresses(http):
    http.responses.append(FakeResponse(200, [{"id": "addr1"}, {"id": "addr2"}]))
    assert http.get_addresses("w1") == ["addr1", "addr2"]


def test_create_wallet_omits_empty_second_factor(http):
    http.create_wallet("w", ["word"] * 24, PASSPHRASE)
    assert "mnemonic_second_factor" not in http.calls[0]["json"]


@pytest.mark.parametrize(
    "method, args, verb, path",
    [
        ("get_settings", (), "GET", "settings"),
        ("get_smash_health", (), "GET", "smash/health"),
        ("get_network_params", (), "GET", "network/parameters"),
        ("get_latest_block_header", (), "GET", "blocks/latest/header"),
        ("create_wallet_from_key", ("n", "xpub"), "POST", "wallets"),
        ("rename_wallet", ("w1", "n"), "PUT", "wallets/w1"),
        ("update_passphrase", ("w1", "a", "b"), "PUT", "wallets/w1/passphrase"),
        ("delete_wallet", ("w1",), "DELETE", "wallets/w1"),
        ("get_all_wallets", (), "GET", "wallets"),
        ("get_wallet", ("w1",), "GET", "wallets/w1"),
        ("get_utxo_stats", ("w1",), "GET", "wallets/w1/statistics/utxos"),
        ("get_utxo_snapshot", ("w1",), "GET", "wallets/w1/utxo"),
        ("inspect_address", ("a1",), "GET", "addresses/a1"),
        ("get_transaction", ("w1", "t1"), "GET", "wallets/w1/transactions/t1"),
        ("get_transactions", ("w1",), "GET", "wallets/w1/transactions"),
        ("get_assets", ("w1",), "GET", "wallets/w1/assets"),
        ("get_asset", ("w1", "p1", "n1"), "GET", "wallets/w1/assets/p1/n1"),
        ("get_asset", ("w1", "p1"), "GET", "wallets/w1/assets/p1"),
        ("estimate_tx_fee", ("w1", "a", 1), "POST", "wallets/w1/payment-fees"),
        ("construct_transaction", ("w1", {}), "POST", "wallets/w1/transactions-construct"),
        ("sign_transaction", ("w1", "p", "tx"), "POST", "wallets/w1/transactions-sign"),
        ("decode_transaction", ("w1", "tx"), "POST", "wallets/w1/transactions-decode"),
        ("submit_transaction", ("w1", "tx"), "POST", "wallets/w1/transactions-submit"),
        ("create_migration_plan", ("w1", ["a"]), "POST", "wallets/w1/migrations/plan"),
        ("migrate_wallet", ("w1", "p", ["a"]), "POST", "wallets/w1/migrations"),
        ("list_stake_keys", ("w1",), "GET", "wallets/w1/stake-keys"),
        ("list_stake_pools", (1,), "GET", "stake-pools"),
        ("pool_maintenance_actions", (), "GET", "stake-pools/maintenance-actions"),
        ("trigger_pool_maintenance", ("gc",), "POST", "stake-pools/maintenance-actions"),
        ("estimate_delegation_fee", ("w1",), "GET", "wallets/w1/delegation-fees"),
        ("join_stake_pool", ("w1", "p", "pool1"), "PUT", "stake-pools/pool1/wallets/w1"),
        ("quit_staking", ("w1", "p"), "DELETE", "stake-pools/*/wallets/w1"),
        ("create_account_public_key", ("w1", "0H", "p"), "POST", "wallets/w1/keys/0H"),
        ("get_account_public_key", ("w1",), "GET", "wallets/w1/keys"),
        ("get_public_key", ("w1", "utxo_external", "0"), "GET", "wallets/w1/keys/utxo_external/0"),
        ("create_policy_id", ("w1", "cosigner#0"), "POST", "wallets/w1/policy-id"),
        ("create_policy_key", ("w1", "p"), "POST", "wallets/w1/policy-key"),
    ],
)
def test_endpoints(http, method, args, verb, path):
    getattr(http, method)(*args)
    assert http.calls[0]["method"] == verb
    assert http.calls[0]["url"] == f"http://wallet:8090/v2/{path}"


# ---- CLI -------------------------------------------------------------------------
@pytest.fixture
def wallet_bin(tmp_path):
    """A fake cardano-wallet that echoes its argv as JSON (exit 1 if argv has 'fail')."""
    script = tmp_path / "fake_wallet.py"
    script.write_text(
        "import json, sys\n"
        "if 'fail' in sys.argv:\n"
        "    sys.stderr.write('\\nno_such_wallet: gone\\n'); sys.exit(1)\n"
        "print(json.dumps({'argv': sys.argv[1:], 'name': 'Alice',\n"
        "                  'balance': {'total': {'quantity': 2500000}}}))\n"
    )
    wrapper = tmp_path / "bin dir" / "cardano-wallet"
    wrapper.parent.mkdir()
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    return wrapper


def test_cli_commands_are_argv_lists_with_port(wallet_bin):
    cli = WalletCLI(wallet_bin, port=9000)
    out = cli.get_wallet("id with space")
    assert out["argv"] == ["wallet", "get", "--port", "9000", "id with space"]
    assert cli.get_balance("w1") == 2.5
    assert cli.get_utxo_stats("w1")["argv"][:2] == ["wallet", "utxo"]
    assert cli.get_utxo_snapshot("w1")["argv"][:2] == ["wallet", "utxo-snapshot"]
    assert cli.create_wallet_from_key("n", "xpub")["argv"][-2:] == ["n", "xpub"]
    assert cli.get_all_wallets()["argv"] == ["wallet", "list", "--port", "9000"]
    cli.delete_wallet("w1")


def test_cli_failure_raises(wallet_bin):
    with pytest.raises(WalletError, match="no_such_wallet"):
        WalletCLI(wallet_bin).delete_wallet("fail")


def test_cli_recovery_phrase(wallet_bin):
    assert "recovery-phrase" in WalletCLI(wallet_bin).recovery_phrase_generate(15)


def test_cli_missing_binary_raises(tmp_path):
    with pytest.raises(WalletError):
        WalletCLI(tmp_path / "nope").get_all_wallets()


def test_cli_create_wallet_failure_hides_secrets(tmp_path):
    """The prompts never appear; the error must not leak the phrase or passphrase."""
    script = tmp_path / "w.sh"
    script.write_text("#!/bin/sh\necho 'Please enter the 24 recovery phrase:'\nread x\nexit 1\n")
    script.chmod(0o755)
    phrase = "abandon " * 23 + "art"
    with pytest.raises(WalletError) as exc_info:
        WalletCLI(script).create_wallet("w", phrase, PASSPHRASE)
    assert phrase not in str(exc_info.value)
    assert PASSPHRASE not in str(exc_info.value)
    assert "second factor" in str(exc_info.value)


def test_cli_create_wallet_success(tmp_path):
    script = tmp_path / "w.sh"
    script.write_text(
        "#!/bin/sh\n"
        "echo 'Please enter the 24 recovery phrase:'; read a\n"
        "echo 'Please enter a 9-12 word second factor:'; read b\n"
        "echo 'Please enter a passphrase:'; read c\n"
        "echo 'Enter the passphrase a second time:'; read d\n"
        "echo 'Ok.'\n"
    )
    script.chmod(0o755)
    WalletCLI(script).create_wallet("w", "abandon art", PASSPHRASE)


def _recording_wallet_script(tmp_path):
    log = tmp_path / "argv"
    script = tmp_path / "w.sh"
    script.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$@" > "{log}"\n'
        "echo 'Please enter the 15-24 word recovery phrase:'; read a\n"
        "echo 'Please enter a 9-12 word second factor:'; read b\n"
        "echo 'Please enter a passphrase:'; read c\n"
        "echo 'Enter the passphrase a second time:'; read d\n"
        "echo 'Ok.'\n"
    )
    script.chmod(0o755)
    return script, log


@pytest.mark.parametrize("mode", ["from-genesis", "from-tip"])
def test_cli_create_wallet_passes_restoration_mode(tmp_path, mode):
    """cardano-wallet v2026-10-07 requires the restoration mode right after
    ``from-recovery-phrase`` (lib/application/.../CLI.hs, restorationModeOption)."""
    script, log = _recording_wallet_script(tmp_path)
    WalletCLI(script, port=9000).create_wallet("my w", "abandon art", PASSPHRASE,
                                                restoration_mode=mode)  # fmt: skip
    assert log.read_text().splitlines() == [
        "wallet", "create", "from-recovery-phrase", mode,
        "--port", "9000", "--address-pool-gap", "20", "my w",
    ]  # fmt: skip


def test_cli_create_wallet_rejects_unknown_restoration_mode(tmp_path):
    script, log = _recording_wallet_script(tmp_path)
    with pytest.raises(ValueError):
        WalletCLI(script).create_wallet("w", "abandon art", PASSPHRASE, restoration_mode="x")
    assert not log.exists()


def test_create_wallet_restoration_mode(http):
    http.create_wallet("w", ["word"] * 24, PASSPHRASE, restoration_mode="from_tip")
    assert http.calls[0]["json"]["restoration_mode"] == "from_tip"
    with pytest.raises(ValueError):
        http.create_wallet("w", ["word"] * 24, PASSPHRASE, restoration_mode="tip")

"""One or more unit tests per public NodeCLI method (see docs/cli-coverage.md)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from cardano_tools import KesPeriodInfo, NodeCLIError, Tip

from .conftest import FIXTURES, NETWORK, fixture_text

GENESIS = FIXTURES / "preprod-shelley-genesis.json"
ADDR = fixture_text("address_build").strip()
POLICY = fixture_text("transaction_policyid").strip()
TIP = json.loads(fixture_text("query_tip"))
PARAMS = json.loads(fixture_text("query_protocol_parameters"))
FEE = json.loads(fixture_text("transaction_calculate_min_fee"))["fee"]
TXID = json.loads(fixture_text("transaction_txid"))["txhash"]
STAKE_ADDR = fixture_text("stake_address_build").strip()
OTHER_ADDR = "addr_test1vzw3uzysfcmh487mftu8z87u7ndxaz20lh6d3gfvdupndzck8qhp2"


def value_of(argv, flag="--tx-out"):
    return [argv[i + 1] for i, a in enumerate(argv) if a == flag]


@pytest.fixture
def chain(fake_cli):
    """Rules for a synced node with the synthetic UTxO set at ADDR."""
    fake_cli.on("query", "tip", fixture="query_tip")
    fake_cli.on("query", "protocol-parameters", fixture="query_protocol_parameters")
    fake_cli.on("query", "utxo", fixture="query_utxo_synthetic")
    fake_cli.on("transaction", "calculate-min-fee", fixture="transaction_calculate_min_fee")
    # ADA-only minimum (real capture). Tests with token outputs add their own rule.
    fake_cli.on(
        "calculate-min-required-utxo", fixture="transaction_calculate_min_required_utxo_ada"
    )
    fake_cli.on("transaction", "build-raw", fixture="transaction_build_raw")
    fake_cli.on("transaction", "sign", fixture="transaction_sign")
    fake_cli.on("transaction", "txid", fixture="transaction_txid")
    fake_cli.on("transaction", "submit", stdout="Transaction successfully submitted.")
    return fake_cli


def build_raws(fake_cli):
    return [a for a in fake_cli.argvs() if "build-raw" in a]


# ---- queries -------------------------------------------------------------------
def test_tip(node, fake_cli):
    fake_cli.on("query", "tip", fixture="query_tip")
    tip = node.tip()
    assert tip == Tip(
        slot=TIP["slot"],
        epoch=TIP["epoch"],
        era="Conway",
        block=TIP["block"],
        hash=TIP["hash"],
        sync_progress=float(TIP["syncProgress"]),
        slot_in_epoch=TIP["slotInEpoch"],
        slots_to_epoch_end=TIP["slotsToEpochEnd"],
    )
    assert isinstance(tip.sync_progress, float)  # the CLI prints it as a string
    assert fake_cli.argvs()[0][-1] == "--output-json"


def test_tip_missing_optional_fields(node, fake_cli):
    data = {k: v for k, v in TIP.items() if k not in ("slotInEpoch", "slotsToEpochEnd")}
    fake_cli.on("query", "tip", stdout=json.dumps(data))
    tip = node.tip()
    assert tip.slot_in_epoch is None
    assert tip.slots_to_epoch_end is None


def test_tip_unparseable(node, fake_cli):
    fake_cli.on("query", "tip", stdout="not json")
    with pytest.raises(NodeCLIError, match="Unparseable"):
        node.tip()


@pytest.mark.parametrize(
    "method, expected",
    [
        ("get_epoch", TIP["epoch"]),
        ("get_slot", TIP["slot"]),
        ("get_tip", TIP["slot"]),
        ("get_era", "Conway"),
        ("get_sync_progress", float(TIP["syncProgress"])),
    ],
)
def test_tip_wrappers(node, fake_cli, method, expected):
    fake_cli.on("query", "tip", fixture="query_tip")
    assert getattr(node, method)() == expected


def test_unsynced_node_warns(node, fake_cli, caplog):
    fake_cli.on("query", "tip", fixture="query_tip")
    node.get_epoch()
    assert "not fully synced" in caplog.text  # fixture node was at 96%


def test_cli_tip_query_deprecated(node, fake_cli):
    fake_cli.on("query", "tip", fixture="query_tip")
    with pytest.warns(DeprecationWarning):
        assert node.cli_tip_query()["slot"] == TIP["slot"]


def test_get_protocol_parameters_cached(node, fake_cli):
    fake_cli.on("query", "protocol-parameters", fixture="query_protocol_parameters")
    assert node.get_protocol_parameters() == PARAMS
    assert node.get_protocol_parameters() == PARAMS
    assert len(fake_cli.calls()) == 1
    node.get_protocol_parameters(refresh=True)
    assert len(fake_cli.calls()) == 2


def test_save_protocol_parameters(node, fake_cli, tmp_path):
    fake_cli.on("query", "protocol-parameters", fixture="query_protocol_parameters")
    out = tmp_path / "pp file.json"
    assert node.save_protocol_parameters(out) == str(out)
    assert json.loads(out.read_text()) == PARAMS


def test_get_mempool_info(node, fake_cli):
    fake_cli.on("query", "tx-mempool", "info", fixture="query_tx_mempool_info")
    assert node.get_mempool_info()["capacityInBytes"] > 0
    argv = fake_cli.argvs()[0]
    # The network flag must come before the subcommand.
    assert argv.index("--testnet-magic") < argv.index("info")


def test_get_mempool_next_tx(node, fake_cli):
    fake_cli.on("query", "tx-mempool", "next-tx", fixture="query_tx_mempool_next_tx")
    assert node.get_mempool_next_tx()["nextTx"] is None


def test_tx_in_mempool(node, fake_cli):
    fake_cli.on("query", "tx-mempool", "tx-exists", fixture="query_tx_mempool_tx_exists")
    assert node.tx_in_mempool("0" * 64) is False


def test_tx_in_mempool_rejects_bad_id(node, fake_cli):
    with pytest.raises(ValueError):
        node.tx_in_mempool("--help")
    assert fake_cli.calls() == []


def test_get_min_utxo(node, fake_cli):
    fake_cli.on("query", "protocol-parameters", fixture="query_protocol_parameters")
    assert node.get_min_utxo() == 29 * 8 * PARAMS["utxoCostPerByte"]


def test_calc_min_utxo(node, fake_cli):
    fake_cli.on("query", "protocol-parameters", fixture="query_protocol_parameters")
    fake_cli.on("calculate-min-required-utxo", fixture="transaction_calculate_min_required_utxo")
    assert node.calc_min_utxo(ADDR, {f"{POLICY}.4e4654": 1}) == 1133530
    argv = fake_cli.argvs()[-1]
    assert value_of(argv) == [f"{ADDR}+0 + 1 {POLICY}.4e4654"]


def test_calc_min_utxo_unparseable(node, fake_cli):
    fake_cli.on("query", "protocol-parameters", fixture="query_protocol_parameters")
    fake_cli.on("calculate-min-required-utxo", stdout="Lovelace 5")
    with pytest.raises(NodeCLIError):
        node.calc_min_utxo(ADDR)


def test_get_utxos_parses_json(node, fake_cli):
    fake_cli.on("query", "utxo", fixture="query_utxo_synthetic")
    utxos = node.get_utxos(ADDR)
    assert utxos[0] == {"TxHash": "1" * 64, "TxIx": 0, "Lovelace": 10_000_000}
    assert utxos[1] == {
        "TxHash": "2" * 64,
        "TxIx": 3,
        "Lovelace": 2_000_000,
        f"{POLICY}.4e4654": 5,
        POLICY: 3,
    }
    assert fake_cli.argvs()[0][-1] == "--output-json"


def test_get_utxos_filters(node, fake_cli):
    fake_cli.on("query", "utxo", fixture="query_utxo_synthetic")
    assert [u["TxIx"] for u in node.get_utxos(ADDR, filter="Lovelace")] == [0, 1]
    assert [u["TxIx"] for u in node.get_utxos(ADDR, filter=f"{POLICY}.4e4654")] == [3]


def test_get_utxos_empty(node, fake_cli):
    fake_cli.on("query", "utxo", fixture="query_utxo_empty")
    assert node.get_utxos(ADDR) == []


def test_get_utxos_bad_address_raises(node, fake_cli):
    fake_cli.on("query", "utxo", fixture="error_bad_address")
    with pytest.raises(NodeCLIError):
        node.get_utxos("not_an_address")


def test_query_balance(node, fake_cli):
    fake_cli.on("query", "utxo", fixture="query_utxo_synthetic")
    assert node.query_balance(ADDR) == 16_000_000


def test_get_rewards_balance(node, fake_cli):
    fake_cli.on("query", "stake-address-info", fixture="query_stake_address_info")
    expected = sum(
        e["rewardAccountBalance"] for e in json.loads(fixture_text("query_stake_address_info"))
    )
    assert node.get_rewards_balance(STAKE_ADDR) == expected


def test_get_rewards_balance_unregistered(node, fake_cli):
    fake_cli.on("query", "stake-address-info", fixture="stake_address_info_unregistered")
    assert node.get_rewards_balance(STAKE_ADDR) == 0


# ---- keys and addresses ---------------------------------------------------------
def test_make_address(node, fake_cli, working_dir):
    fake_cli.on("address", "key-gen")
    fake_cli.on("stake-address", "key-gen")
    fake_cli.on("address", "build", write={"--out-file": ADDR + "\n"})
    fake_cli.on("stake-address", "build", write={"--out-file": STAKE_ADDR})
    assert node.make_address("alice") == ADDR
    argvs = fake_cli.argvs()
    assert argvs[1][:3] == ["latest", "stake-address", "key-gen"]
    assert (working_dir / "alice_stake.addr").read_text() == STAKE_ADDR


def test_make_address_into_folder(node, fake_cli, tmp_path):
    fake_cli.on("address", "build", write={"--out-file": ADDR})
    fake_cli.on("key-gen")
    fake_cli.on("stake-address", "build")
    folder = tmp_path / "new folder"
    node.make_address("bob", folder=folder)
    assert folder.is_dir()


def test_get_key_hash(node, fake_cli):
    fake_cli.on("address", "key-hash", fixture="address_key_hash")
    assert node.get_key_hash("p.vkey") == fixture_text("address_key_hash").strip()


def test_generate_kes_keys(node, fake_cli, working_dir):
    fake_cli.on("node", "key-gen-KES", fixture="node_key_gen_kes")
    vkey, skey = node.generate_kes_keys("POOL")
    assert vkey == str(working_dir / "POOL_kes.vkey")
    assert skey == str(working_dir / "POOL_kes.skey")


def test_create_block_producing_keys(node, fake_cli, working_dir):
    fake_cli.on("query", "tip", fixture="query_tip")
    fake_cli.on("node", "key-gen")  # cold keys
    fake_cli.on("node", "key-gen-VRF")
    fake_cli.on("node", "key-gen-KES")
    fake_cli.on("node", "issue-op-cert")
    fake_cli.on("stake-pool", "id", fixture="stake_pool_id")
    pool_id = node.create_block_producing_keys(GENESIS, "POOL")
    assert pool_id == fixture_text("stake_pool_id").strip()
    assert (working_dir / "POOL.id").read_text() == pool_id
    op_cert = next(a for a in fake_cli.argvs() if "issue-op-cert" in a)
    assert op_cert[op_cert.index("--kes-period") + 1] == str(TIP["slot"] // 129600)
    assert "--operational-certificate-issue-counter-file" in op_cert


def test_update_kes_keys(node, fake_cli, working_dir):
    fake_cli.on("query", "tip", fixture="query_tip")
    fake_cli.on("node", "key-gen-KES")
    fake_cli.on("node", "issue-op-cert")
    assert node.update_kes_keys(GENESIS, "cold.skey", "cold.counter", "POOL") == str(
        working_dir / "POOL.cert"
    )


def test_update_kes_keys_failure_raises(node, fake_cli):
    fake_cli.on("query", "tip", fixture="query_tip")
    fake_cli.on("node", "key-gen-KES")
    fake_cli.on("node", "issue-op-cert", stderr="bad counter", rc=1)
    with pytest.raises(NodeCLIError, match="bad counter"):
        node.update_kes_keys(GENESIS, "cold.skey", "cold.counter")


def test_get_stake_pool_id(node, fake_cli):
    fake_cli.on("stake-pool", "id", fixture="stake_pool_id")
    assert node.get_stake_pool_id("cold.vkey").startswith("pool1")


def test_create_metadata_file(node, fake_cli, working_dir):
    fake_cli.on("stake-pool", "metadata-hash", fixture="stake_pool_metadata_hash")
    meta = {"name": "Test", "description": "Test pool", "ticker": "TEST", "homepage": "x"}
    assert node.create_metadata_file(meta) == fixture_text("stake_pool_metadata_hash").strip()
    assert json.loads((working_dir / "TEST_metadata.json").read_text()) == meta


# ---- certificates ---------------------------------------------------------------
def test_generate_stake_pool_cert(node, fake_cli):
    fake_cli.on("stake-pool", "registration-certificate")
    relays = [
        {"host-type": "ipv4", "host": "1.2.3.4", "port": 3001},
        {"host-type": "ipv6", "host": "2001:db8::1", "port": 3002},
        {"host-type": "single", "host": "relay.example.com", "port": 3003},
        {"host-type": "multi", "host": "_srv.example.com"},
    ]
    path = node.generate_stake_pool_cert(
        "POOL", 100_000_000, 340_000_000, 1.5, "cold.vkey", "vrf.vkey", "reward.vkey",
        ["owner1.vkey", "owner2.vkey"], pool_relays=relays,
        pool_metadata_url="https://example.com/m.json", pool_metadata_hash="ab" * 32,
    )  # fmt: skip
    argv = fake_cli.argvs()[0]
    assert path.endswith(".cert")
    assert argv[argv.index("--pool-margin") + 1] == "0.015"
    assert argv[argv.index("--pool-relay-ipv6") + 1] == "2001:db8::1"
    assert argv.count("--pool-relay-port") == 3
    assert argv[argv.index("--multi-host-pool-relay") + 1] == "_srv.example.com"
    assert argv.count("--pool-owner-stake-verification-key-file") == 2
    assert argv[argv.index("--metadata-hash") + 1] == "ab" * 32


def test_generate_stake_pool_cert_hashes_metadata_url_with_cli(node, fake_cli):
    fake_cli.on("stake-pool", "metadata-hash", fixture="stake_pool_metadata_hash")
    fake_cli.on("stake-pool", "registration-certificate")
    node.generate_stake_pool_cert(
        "P", 1, 2, 1, "c", "v", "r", [], pool_metadata_url="https://example.com/m.json"
    )
    hash_call, cert_call = fake_cli.argvs()
    assert "--pool-metadata-url" in hash_call
    expected = fixture_text("stake_pool_metadata_hash").strip()
    assert cert_call[cert_call.index("--metadata-hash") + 1] == expected


def test_generate_stake_pool_cert_without_relays(node, fake_cli):
    fake_cli.on("stake-pool", "registration-certificate")
    node.generate_stake_pool_cert("P", 1, 2, 1, "c", "v", "r", ["o"])
    assert "--pool-relay-port" not in fake_cli.argvs()[0]


def test_generate_stake_pool_cert_bad_relay(node):
    with pytest.raises(ValueError):
        node.generate_stake_pool_cert(
            "P", 1, 2, 1, "c", "v", "r", [], pool_relays=[{"host-type": "x", "host": "h"}]
        )


def test_generate_delegation_cert(node, fake_cli, working_dir):
    fake_cli.on("stake-address", "stake-delegation-certificate")
    certs = node.generate_delegation_cert(["a/owner1.vkey", "b/owner2.vkey"], "cold.vkey")
    assert len(certs) == 2
    assert all(Path(c).parent == working_dir for c in certs)


def test_generate_stake_pool_deregistration_cert(node, fake_cli):
    fake_cli.on("query", "protocol-parameters", fixture="query_protocol_parameters")
    fake_cli.on("query", "tip", fixture="query_tip")
    fake_cli.on("stake-pool", "id", fixture="stake_pool_id")
    fake_cli.on("stake-pool", "deregistration-certificate")
    node.generate_stake_pool_deregistration_cert(2, None, "cold.vkey")
    argv = fake_cli.argvs()[-1]
    assert argv[argv.index("--epoch") + 1] == str(TIP["epoch"] + 2)


@pytest.mark.parametrize("epochs", [0, PARAMS["poolRetireMaxEpoch"] + 1])
def test_generate_stake_pool_deregistration_cert_range(node, fake_cli, epochs):
    fake_cli.on("query", "protocol-parameters", fixture="query_protocol_parameters")
    with pytest.raises(ValueError):
        node.generate_stake_pool_deregistration_cert(epochs, None, "cold.vkey")


# ---- transactions ----------------------------------------------------------------
def test_calc_min_fee(node, fake_cli):
    fake_cli.on("query", "protocol-parameters", fixture="query_protocol_parameters")
    fake_cli.on("calculate-min-fee", fixture="transaction_calculate_min_fee")
    assert node.calc_min_fee("tx.draft", 1, 2, witness_count=3) == FEE
    argv = fake_cli.argvs()[-1]
    assert "--tx-in-count" not in argv and "--tx-out-count" not in argv
    assert argv[argv.index("--witness-count") + 1] == "3"


def test_build_raw_transaction(node, chain, working_dir):
    raw = node.build_raw_transaction(ADDR, receive_addrs=[OTHER_ADDR], payments=[3_000_000])
    final = build_raws(chain)[-1]
    assert raw == final[final.index("--out-file") + 1]
    assert final[final.index("--invalid-hereafter") + 1] == str(TIP["slot"] + 1000)
    assert final[final.index("--fee") + 1] == str(FEE)
    assert value_of(final) == [f"{ADDR}+{10_000_000 - 3_000_000 - FEE}", f"{OTHER_ADDR}+3000000"]
    assert value_of(final, "--tx-in") == ["1" * 64 + "#0"]  # largest ADA-only UTxO first
    assert not list(working_dir.glob("*.draft"))  # cleaned up


def min_utxo_queries(fake_cli):
    return [
        a[a.index("--tx-out") + 1] for a in fake_cli.argvs() if "calculate-min-required-utxo" in a
    ]


def test_build_raw_transaction_uses_exact_min_utxo(node, chain):
    """Change of 980 000 is valid (exact minimum 969 750) though below the old
    estimate (999 920): one UTxO is enough."""
    change = 980_000
    node.build_raw_transaction(
        ADDR, receive_addrs=[OTHER_ADDR], payments=[10_000_000 - FEE - change]
    )
    final = build_raws(chain)[-1]
    assert value_of(final, "--tx-in") == ["1" * 64 + "#0"]
    assert value_of(final)[0] == f"{ADDR}+{change}"
    assert min_utxo_queries(chain) == [f"{ADDR}+0"]


def test_build_raw_transaction_selects_more_utxos(node, chain):
    node.build_raw_transaction(ADDR, receive_addrs=[OTHER_ADDR], payments=[12_000_000])
    final = build_raws(chain)[-1]
    assert len(value_of(final, "--tx-in")) == 2


def test_build_raw_transaction_insufficient_funds(node, chain, working_dir):
    with pytest.raises(NodeCLIError, match="insufficient funds"):
        node.build_raw_transaction(ADDR, receive_addrs=[OTHER_ADDR], payments=[50_000_000])
    assert not list(working_dir.glob("*.draft"))  # cleaned up on the error path


def test_build_raw_transaction_empty_account(node, fake_cli):
    fake_cli.on("query", "utxo", fixture="query_utxo_empty")
    with pytest.raises(NodeCLIError, match="empty"):
        node.build_raw_transaction(ADDR)


def test_build_raw_transaction_cli_failure_raises(node, chain):
    chain.on("transaction", "build-raw", first=True, fixture="error_build_raw_bad_txin")
    with pytest.raises(NodeCLIError, match="exited with code 1"):
        node.build_raw_transaction(ADDR, receive_addrs=[OTHER_ADDR], payments=[1_000_000])


def test_build_raw_transaction_mismatched_payments(node):
    with pytest.raises(ValueError):
        node.build_raw_transaction(ADDR, receive_addrs=[OTHER_ADDR], payments=[])


def test_build_multisignature_scripts(node, working_dir):
    path = node.build_multisignature_scripts(
        "policy", ["aa", "bb", "cc"], "atLeast", required=2, end_slot=500
    )
    script = json.loads(Path(path).read_text())
    assert script["type"] == "atLeast" and script["required"] == 2
    assert {"slot": 500, "type": "before"} in script["scripts"]


def test_build_multisignature_scripts_all_required_allowed(node):
    path = node.build_multisignature_scripts("p", ["aa", "bb"], "atLeast", required=2)
    assert json.loads(Path(path).read_text())["required"] == 2
    with pytest.raises(ValueError):
        node.build_multisignature_scripts("p", ["aa", "bb"], "atLeast", required=3)


def test_sign_transaction_writes_next_to_tx(node, fake_cli, tmp_path):
    fake_cli.on("transaction", "sign", fixture="transaction_sign")
    tx = tmp_path / "some dir" / "tx.raw"
    signed = node.sign_transaction(tx, ["a.skey", "b.skey"])
    assert signed == str(tx.with_suffix(".signed"))
    assert fake_cli.argvs()[0].count("--signing-key-file") == 2


def test_sign_transaction_failure_raises(node, fake_cli):
    fake_cli.on("transaction", "sign", stderr="bad key", rc=1)
    with pytest.raises(NodeCLIError):
        node.sign_transaction("tx.raw", ["a.skey"])


def test_witness_transaction(node, fake_cli, tmp_path):
    fake_cli.on("transaction", "assemble", fixture="transaction_assemble")
    signed = node.witness_transaction(tmp_path / "tx.raw", ["w1.json", "w2.json"])
    assert signed == str(tmp_path / "tx.signed")
    assert fake_cli.argvs()[0].count("--witness-file") == 2


def test_get_txid(node, fake_cli):
    fake_cli.on("transaction", "txid", fixture="transaction_txid")
    assert node.get_txid("tx.signed") == TXID


def test_submit_transaction(node, chain, tmp_path):
    signed = tmp_path / "tx.signed"
    signed.write_text("{}")
    assert node.submit_transaction(signed, cleanup=True) == TXID
    assert not signed.exists()


def test_submit_transaction_failure_raises_and_keeps_file(node, chain, tmp_path):
    chain.on("transaction", "submit", first=True, stderr="BadInputsUTxO", rc=1)
    signed = tmp_path / "tx.signed"
    signed.write_text("{}")
    with pytest.raises(NodeCLIError, match="BadInputsUTxO"):
        node.submit_transaction(signed, cleanup=True)
    assert signed.exists()


def test_send_payment(node, chain):
    assert node.send_payment(3.1, OTHER_ADDR, ADDR, "pay.skey") == TXID
    final = build_raws(chain)[-1]
    assert f"{OTHER_ADDR}+3100000" in value_of(final)


def test_send_payment_offline(node, chain):
    signed = node.send_payment(1, OTHER_ADDR, ADDR, "pay.skey", offline=True)
    assert signed.endswith(".signed")
    assert not any("submit" in a for a in chain.argvs())


def test_register_stake_address(node, chain, working_dir):
    chain.on("stake-address", "registration-certificate")
    assert node.register_stake_address(ADDR, "s.vkey", "s.skey", "p.skey") == TXID
    cert = next(a for a in chain.argvs() if "registration-certificate" in a)
    assert cert[cert.index("--key-reg-deposit-amt") + 1] == str(PARAMS["stakeAddressDeposit"])
    final = build_raws(chain)[-1]
    deposit = PARAMS["stakeAddressDeposit"]
    assert value_of(final) == [f"{ADDR}+{10_000_000 - FEE - deposit}"]
    assert "--certificate-file" in final


def test_register_stake_pool(node, chain):
    rich = {"4" * 64 + "#0": {"address": ADDR, "value": {"lovelace": 1_000_000_000}}}
    chain.on("query", "utxo", first=True, stdout=json.dumps(rich))
    chain.on("stake-pool", "registration-certificate")
    txid = node.register_stake_pool(
        "POOL", 1_000_000, 340_000_000, 1, "cold.vkey", "cold.skey", "vrf.vkey", "r.vkey",
        ["o.vkey"], ["o.skey"], ADDR, "p.skey", pool_relays=[],
    )  # fmt: skip
    assert txid == TXID
    final = build_raws(chain)[-1]
    # The deposit comes from the protocol parameters, not the genesis file.
    deposit = PARAMS["stakePoolDeposit"]
    assert value_of(final) == [f"{ADDR}+{1_000_000_000 - FEE - deposit}"]
    assert len(value_of(final, "--certificate-file")) == 1
    sign = next(a for a in chain.argvs() if "sign" in a)
    assert sign.count("--signing-key-file") == 3


def test_register_stake_pool_can_delegate_owners(node, chain):
    rich = {"4" * 64 + "#0": {"address": ADDR, "value": {"lovelace": 1_000_000_000}}}
    chain.on("query", "utxo", first=True, stdout=json.dumps(rich))
    chain.on("stake-pool", "registration-certificate")
    chain.on("stake-address", "stake-delegation-certificate")
    node.register_stake_pool(
        "POOL", 1_000_000, 340_000_000, 1, "cold.vkey", "cold.skey", "vrf.vkey", "r.vkey",
        ["o1.vkey", "o2.vkey"], ["o1.skey", "o2.skey"], ADDR, "p.skey", pool_relays=[],
        delegate_owners=True,
    )  # fmt: skip
    certs = value_of(build_raws(chain)[-1], "--certificate-file")
    assert len(certs) == 3
    assert "POOL_registration" in certs[0]  # pool certificate first
    assert "o1_delegation" in certs[1] and "o2_delegation" in certs[2]
    delegations = [a for a in chain.argvs() if "stake-delegation-certificate" in a]
    assert [a[a.index("--cold-verification-key-file") + 1] for a in delegations] == [
        "cold.vkey",
        "cold.vkey",
    ]
    sign = next(a for a in chain.argvs() if "sign" in a)
    assert sign.count("--signing-key-file") == 4  # 2 owners + cold + payment


def test_update_stake_pool_registration(node, chain):
    chain.on("stake-pool", "registration-certificate")
    node.update_stake_pool_registration(
        "POOL", 1, 2, 1, "cold.vkey", "cold.skey", "vrf.vkey", "r.vkey",
        ["o.vkey"], ["o.skey"], ADDR, "p.skey",
    )  # fmt: skip
    final = build_raws(chain)[-1]
    assert value_of(final) == [f"{ADDR}+{10_000_000 - FEE}"]  # no deposit


def test_retire_stake_pool(node, chain):
    chain.on("stake-pool", "id", fixture="stake_pool_id")
    chain.on("stake-pool", "deregistration-certificate")
    assert node.retire_stake_pool(3, None, "c.vkey", "c.skey", "p.skey", ADDR) == TXID


def test_claim_staking_rewards(node, chain):
    chain.on(
        "query",
        "stake-address-info",
        stdout=json.dumps([{"address": STAKE_ADDR, "rewardAccountBalance": 5_000_000}]),
    )
    assert node.claim_staking_rewards(STAKE_ADDR, "s.skey", ADDR, "p.skey") == TXID
    final = build_raws(chain)[-1]
    assert value_of(final, "--withdrawal") == [f"{STAKE_ADDR}+5000000"]
    assert value_of(final) == [f"{ADDR}+{10_000_000 - FEE + 5_000_000}"]


def test_claim_staking_rewards_separate_fee_payer(node, chain):
    chain.on(
        "query",
        "stake-address-info",
        stdout=json.dumps([{"address": STAKE_ADDR, "rewardAccountBalance": 5_000_000}]),
    )
    node.claim_staking_rewards(STAKE_ADDR, "s.skey", OTHER_ADDR, "p.skey", payment_addr=ADDR)
    final = build_raws(chain)[-1]
    assert value_of(final) == [f"{ADDR}+{10_000_000 - FEE}", f"{OTHER_ADDR}+5000000"]


def test_claim_staking_rewards_none_available(node, fake_cli):
    fake_cli.on("query", "stake-address-info", fixture="stake_address_info_unregistered")
    with pytest.raises(NodeCLIError, match="No rewards"):
        node.claim_staking_rewards(STAKE_ADDR, "s.skey", ADDR, "p.skey")


def test_empty_account_moves_tokens_too(node, chain):
    assert node.empty_account(OTHER_ADDR, ADDR, "p.skey") == TXID
    final = build_raws(chain)[-1]
    assert len(value_of(final, "--tx-in")) == 3
    assert value_of(final) == [f"{OTHER_ADDR}+{16_000_000 - FEE} + 5 {POLICY}.4e4654 + 3 {POLICY}"]


def test_empty_account_empty(node, fake_cli):
    fake_cli.on("query", "utxo", fixture="query_utxo_empty")
    with pytest.raises(NodeCLIError, match="empty"):
        node.empty_account(OTHER_ADDR, ADDR, "p.skey")


# ---- time helpers -------------------------------------------------------------------
def test_days2slots(node):
    assert node.days2slots(1, GENESIS) == 86_400


def test_days2epochs(node):
    assert node.days2epochs(10, GENESIS) == pytest.approx(2.0)


# ---- native assets -----------------------------------------------------------------
def test_generate_policy(node, fake_cli):
    fake_cli.on("transaction", "policyid", fixture="transaction_policyid")
    assert node.generate_policy("policy.json") == POLICY


def test_build_mint_transaction_uses_exact_min_utxo(node, chain):
    node.build_mint_transaction(POLICY, ["NFT"], [1], ADDR, 1, "policy.json")
    queries = min_utxo_queries(chain)
    assert f"{ADDR}+0" in queries  # change output
    assert any(POLICY in q and q.startswith(f"{ADDR}+0") for q in queries)  # token output


def test_build_mint_transaction_keeps_names_and_quantities_aligned(node, chain):
    names = ["B", "A", "C"]
    raw = node.build_mint_transaction(POLICY, names, [2, 1, 3], ADDR, 1, "policy.json")
    final = build_raws(chain)[-1]
    assert final[final.index("--out-file") + 1] == raw
    assert value_of(final, "--mint") == [f"2 {POLICY}.42 + 1 {POLICY}.41 + 3 {POLICY}.43"]
    assert names == ["B", "A", "C"]  # caller's list not modified
    assert "--mint-script-file" in final


@pytest.mark.parametrize(
    "names, quantities",
    [(["A", "A"], [1, 1]), (["A"], [1, 2]), ([], [1, 2]), (["A"], [0])],
)
def test_build_mint_transaction_validation(node, names, quantities):
    with pytest.raises(ValueError):
        node.build_mint_transaction(POLICY, names, quantities, ADDR, 1, "policy.json")


def test_build_burn_transaction(node, chain):
    node.build_burn_transaction(POLICY, ["NFT"], [-2], ADDR, 1, "policy.json")
    final = build_raws(chain)[-1]
    assert value_of(final, "--mint") == [f"-2 {POLICY}.4e4654"]
    # The 3 remaining NFT tokens and the nameless token go back to the address.
    (out,) = value_of(final)
    assert out.endswith(f" + 3 {POLICY}.4e4654 + 3 {POLICY}")


def test_build_send_tx(node, chain):
    node.build_send_tx(OTHER_ADDR, ADDR, 2, POLICY, asset_name="NFT", ada=2)
    final = build_raws(chain)[-1]
    outs = value_of(final)
    assert outs[0] == f"{OTHER_ADDR}+2000000 + 2 {POLICY}.4e4654"
    assert any(o.endswith(f" + 3 {POLICY}.4e4654 + 3 {POLICY}") for o in outs[1:])


def test_build_send_tx_empty_asset_name(node, chain):
    node.build_send_tx(OTHER_ADDR, ADDR, 1, POLICY)  # asset_name=None
    final = build_raws(chain)[-1]
    assert value_of(final)[0].endswith(f" + 1 {POLICY}")


def test_build_send_tx_not_enough_tokens(node, chain):
    with pytest.raises(NodeCLIError, match="Not enough"):
        node.build_send_tx(OTHER_ADDR, ADDR, 99, POLICY, asset_name="NFT")


# ---- fee drafts ------------------------------------------------------------------
def _cbor_uint_size(n: int) -> int:
    return 1 if n < 24 else 2 if n < 2**8 else 3 if n < 2**16 else 5 if n < 2**32 else 9


def _lovelace_sizes(argv):
    """CBOR sizes of every output's lovelace, largest first."""
    sizes = [_cbor_uint_size(int(out.split("+")[1].split()[0])) for out in value_of(argv)]
    return sorted(sizes, reverse=True)


def _check_drafts_not_smaller(chain):
    """The fee comes from the last draft: it may not encode its outputs smaller
    than the final transaction (a smaller draft underpays: FeeTooSmallUTxO)."""
    builds = build_raws(chain)
    final = builds[-1]
    drafts = [b for b in builds[:-1] if b[b.index("--fee") + 1] == "999999"]
    assert drafts
    fee_draft = drafts[-1]
    assert len(value_of(fee_draft)) == len(value_of(final))
    sizes, final_sizes = _lovelace_sizes(fee_draft), _lovelace_sizes(final)
    assert all(d >= f for d, f in zip(sizes, final_sizes, strict=True)), (sizes, final_sizes)


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(
            lambda n: n.build_raw_transaction(
                ADDR, receive_addrs=[OTHER_ADDR], payments=[1_500_000]
            ),
            id="build_raw_transaction",
        ),
        pytest.param(
            lambda n: n.build_send_tx(OTHER_ADDR, ADDR, 2, POLICY, asset_name="NFT", ada=2),
            id="build_send_tx",
        ),
        pytest.param(
            lambda n: n.build_mint_transaction(POLICY, ["A"], [1], ADDR, 1, "policy.json"),
            id="build_mint_transaction",
        ),
        pytest.param(
            lambda n: n.build_burn_transaction(POLICY, ["NFT"], [-2], ADDR, 1, "policy.json"),
            id="build_burn_transaction",
        ),
        pytest.param(
            lambda n: n.claim_staking_rewards(
                STAKE_ADDR, "s.skey", OTHER_ADDR, "p.skey", payment_addr=ADDR
            ),
            id="claim_staking_rewards",
        ),
    ],
)
def test_fee_drafts_are_never_smaller_than_the_final_tx(node, chain, build):
    chain.on(
        "query",
        "stake-address-info",
        stdout=json.dumps([{"address": STAKE_ADDR, "rewardAccountBalance": 5_000_000}]),
    )
    build(node)
    _check_drafts_not_smaller(chain)


def test_get_utxos_real_multiasset_capture(node, fake_cli):
    """Real capture (preview) after minting 3 CTTEST tokens."""
    fake_cli.on("query", "utxo", fixture="query_utxo_multiasset")
    raw = json.loads(fixture_text("query_utxo_multiasset"))
    utxos = node.get_utxos(ADDR)
    assert len(utxos) == len(raw)
    (with_token,) = [u for u in utxos if len(u) > 3]
    ((asset, qty),) = [(k, v) for k, v in with_token.items() if "." in k]
    policy, name_hex = asset.split(".")
    assert bytes.fromhex(name_hex) == b"CTTEST" and qty == 3 and len(policy) == 56
    assert all(isinstance(u["Lovelace"], int) and isinstance(u["TxIx"], int) for u in utxos)
    assert sum(u["Lovelace"] for u in utxos) == sum(v["value"]["lovelace"] for v in raw.values())
    assert len(node.get_utxos(ADDR, filter="Lovelace")) == len(raw) - 1
    assert node.get_utxos(ADDR, filter=asset) == [with_token]


# ---- kes-period-info ---------------------------------------------------------------
def kes_rule(fake_cli, name, **overrides):
    """Replay a kes-period-info capture: stdout from the fixture, JSON to --out-file."""
    response = {"fixture": name, "write": {"--out-file": fixture_text(name, "json")}}
    fake_cli.on("query", "kes-period-info", **{**response, **overrides})


def kes_temp_files(working_dir):
    return list(working_dir.glob("kes-period-info-*"))


def test_kes_period_info_counter_ahead(node, fake_cli, working_dir):
    kes_rule(fake_cli, "query_kes_period_info_ahead")
    info = node.kes_period_info("op cert/node.cert")
    assert info == KesPeriodInfo(
        current_kes_period=1007,
        start_kes_period=1005,
        end_kes_period=1067,
        max_kes_evolutions=62,
        slots_per_kes_period=129600,
        on_disk_counter=1,
        node_state_counter=0,
        expiry=datetime(2027, 3, 13, 12, tzinfo=timezone.utc),
        slots_until_expiry=7709794,
    )
    assert info.expired is False
    assert info.counter_ok is True
    (argv,) = fake_cli.argvs()
    assert argv[:2] == ["query", "kes-period-info"]
    assert argv[2:4] == NETWORK
    assert argv[argv.index("--op-cert-file") + 1] == "op cert/node.cert"
    assert "--output-json" in argv
    out_file = Path(argv[argv.index("--out-file") + 1])
    assert out_file.parent == working_dir and out_file.name.startswith("kes-period-info-")
    assert kes_temp_files(working_dir) == []


def test_kes_period_info_no_blocks_yet(node, fake_cli, working_dir):
    """Real capture: a new pool; the chain has seen no counter."""
    kes_rule(fake_cli, "query_kes_period_info_no_blocks")
    info = node.kes_period_info("node.cert")
    assert info.node_state_counter is None
    assert info.on_disk_counter == 0
    assert info.counter_ok is True
    assert info.expired is False
    assert info.start_kes_period == 1007 and info.end_kes_period == 1069
    assert info.expiry == datetime(2027, 3, 16, 12, tzinfo=timezone.utc)
    assert info.slots_until_expiry == 7968756


def test_kes_period_info_expired_is_a_result(node, fake_cli, working_dir):
    """Real capture: cardano-cli exits 0 for an expired opcert."""
    kes_rule(fake_cli, "query_kes_period_info_expired")
    info = node.kes_period_info("node.cert")
    assert info.expired is True
    assert info.expiry is None
    assert info.slots_until_expiry is None
    assert (info.current_kes_period, info.end_kes_period) == (1007, 969)
    assert kes_temp_files(working_dir) == []


BASE_KES = json.loads(fixture_text("query_kes_period_info_ahead", "json"))


@pytest.mark.parametrize(
    ("on_disk", "chain", "ok"),
    [
        (5, 5, True),
        (6, 5, True),
        (7, 5, False),
        (4, 5, False),
        (0, None, True),
        (3, "absent", True),
    ],
)
def test_kes_counter_ok(on_disk, chain, ok):
    data = {**BASE_KES, "qKesOnDiskOperationalCertificateNumber": on_disk}
    if chain == "absent":
        del data["qKesNodeStateOperationalCertificateNumber"]
    else:
        data["qKesNodeStateOperationalCertificateNumber"] = chain
    info = KesPeriodInfo.from_json(data)
    assert info.counter_ok is ok
    if chain in (None, "absent"):
        assert info.node_state_counter is None


def test_kes_period_info_missing_required_key():
    data = dict(BASE_KES)
    del data["qKesCurrentKesPeriod"]
    with pytest.raises(NodeCLIError, match="qKesCurrentKesPeriod") as exc:
        KesPeriodInfo.from_json(data)
    assert exc.value.returncode is None


def test_kes_period_info_optional_keys_absent():
    data = {
        k: v
        for k, v in BASE_KES.items()
        if k not in ("qKesKesKeyExpiry", "qKesRemainingSlotsInKesPeriod")
    }
    info = KesPeriodInfo.from_json(data)
    assert info.expiry is None and info.slots_until_expiry is None


def test_kes_period_info_query_failure(node, fake_cli, working_dir):
    """Real capture: an unreadable opcert; the out-file is never written."""
    fake_cli.on("query", "kes-period-info", fixture="query_kes_period_info_bad_cert")
    with pytest.raises(NodeCLIError, match="TextEnvelope aeson decode error") as exc:
        node.kes_period_info("bad.cert")
    assert exc.value.returncode == 1
    assert kes_temp_files(working_dir) == []


def test_kes_period_info_failure_after_writing_removes_file(node, fake_cli, working_dir):
    kes_rule(fake_cli, "query_kes_period_info_ahead", rc=1, stderr="Error: boom")
    with pytest.raises(NodeCLIError, match="Error: boom"):
        node.kes_period_info("node.cert")
    assert kes_temp_files(working_dir) == []


@pytest.mark.parametrize("content", ["not json", "[1, 2]", ""])
def test_kes_period_info_bad_json(node, fake_cli, working_dir, content):
    kes_rule(fake_cli, "query_kes_period_info_ahead", write={"--out-file": content})
    with pytest.raises(NodeCLIError, match="kes-period-info output") as exc:
        node.kes_period_info("node.cert")
    assert "kes-period-info" in exc.value.cli_args
    assert kes_temp_files(working_dir) == []


def test_kes_period_info_no_out_file_written(node, fake_cli, working_dir):
    fake_cli.on("query", "kes-period-info", fixture="query_kes_period_info_ahead")
    with pytest.raises(NodeCLIError, match="Unparseable kes-period-info output"):
        node.kes_period_info("node.cert")


def test_kes_period_info_ignores_stdout(node, fake_cli, working_dir):
    """Stdout is check lines only (never JSON); only the out-file is parsed."""
    kes_rule(fake_cli, "query_kes_period_info_expired", stdout="✗ anything\n  at all\n{ not json")
    assert node.kes_period_info("node.cert").expired is True


def test_kes_period_info_concurrent_calls_use_distinct_files(node, fake_cli):
    kes_rule(fake_cli, "query_kes_period_info_ahead")
    node.kes_period_info("a.cert")
    node.kes_period_info("b.cert")
    files = [a[a.index("--out-file") + 1] for a in fake_cli.argvs()]
    assert files[0] != files[1]

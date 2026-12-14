"""Integration tests: real cardano-cli + synced testnet node."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from cardano_tools import LeadershipScheduleNotReady, NodeCLIError
from cardano_tools.cli_tools import LATEST_SUPPORTED_CLI_VERSION

pytestmark = pytest.mark.integration


# ---- read-only ---------------------------------------------------------------------
def test_version(cli):
    assert cli.check_node_version() == LATEST_SUPPORTED_CLI_VERSION


def test_tip(cli):
    tip = cli.tip()
    assert tip.slot > 0 and tip.epoch > 0 and tip.block > 0
    assert len(tip.hash) == 64
    assert 0 < tip.sync_progress <= 100
    assert tip.slot_in_epoch is not None and tip.slots_to_epoch_end is not None
    assert cli.get_slot() >= tip.slot
    assert cli.get_era() == tip.era


def test_protocol_parameters(cli):
    params = cli.get_protocol_parameters()
    for key in ("stakeAddressDeposit", "stakePoolDeposit", "poolRetireMaxEpoch", "utxoCostPerByte"):
        assert key in params
    assert cli.get_min_utxo() > 0


def test_mempool(cli):
    assert "capacityInBytes" in cli.get_mempool_info()
    assert "nextTx" in cli.get_mempool_next_tx()
    assert cli.tx_in_mempool("0" * 64) is False


def test_offline_key_and_address_commands(cli, tmp_path):
    addr = cli.make_address("it wallet", folder=tmp_path)
    assert addr.startswith("addr_test1")
    assert len(cli.get_key_hash(tmp_path / "it wallet.vkey")) == 56
    assert cli.get_utxos(addr) == []
    assert cli.query_balance(addr) == 0
    stake_addr = (tmp_path / "it wallet_stake.addr").read_text().strip()
    assert cli.get_rewards_balance(stake_addr) == 0
    assert cli.calc_min_utxo(addr) > 0


def test_offline_pool_commands(cli, tmp_path):
    cli.generate_kes_keys("it", tmp_path)
    cli._run(["node", "key-gen", "--cold-verification-key-file", tmp_path / "cold.vkey",
              "--cold-signing-key-file", tmp_path / "cold.skey",
              "--operational-certificate-issue-counter-file", tmp_path / "cold.counter"])  # fmt: skip
    cli._run(["node", "key-gen-VRF", "--verification-key-file", tmp_path / "vrf.vkey",
              "--signing-key-file", tmp_path / "vrf.skey"])  # fmt: skip
    cli.make_address("owner", folder=tmp_path)
    pool_id = cli.get_stake_pool_id(tmp_path / "cold.vkey")
    assert pool_id.startswith("pool1")
    meta = {"name": "IT", "description": "Integration", "ticker": "ITST", "homepage": "https://x"}
    assert len(cli.create_metadata_file(meta, tmp_path)) == 64
    cert = cli.generate_stake_pool_cert(
        "it", 1_000_000, 170_000_000, 1.5, tmp_path / "cold.vkey", tmp_path / "vrf.vkey",
        tmp_path / "owner_stake.vkey", [tmp_path / "owner_stake.vkey"],
        pool_relays=[{"host-type": "single", "host": "relay.example.com", "port": 3001},
                     {"host-type": "ipv6", "host": "2001:db8::1", "port": 3001}],
        pool_metadata_url="https://example.com/meta.json", pool_metadata_hash="00" * 32,
        folder=tmp_path,
    )  # fmt: skip
    assert json.loads(Path(cert).read_text())["type"].endswith("Certificate")
    (deleg,) = cli.generate_delegation_cert([tmp_path / "owner_stake.vkey"], tmp_path / "cold.vkey")
    assert json.loads(Path(deleg).read_text())["type"].endswith("Certificate")
    dereg = cli.generate_stake_pool_deregistration_cert(2, None, tmp_path / "cold.vkey", tmp_path)
    assert json.loads(Path(dereg).read_text())["type"].endswith("Certificate")
    key_hash = cli.get_key_hash(tmp_path / "owner.vkey")
    script = cli.build_multisignature_scripts("policy", [key_hash], "all", folder=tmp_path)
    assert len(cli.generate_policy(script)) == 56


def test_operational_certificate(cli, genesis, tmp_path):
    pool_id = cli.create_block_producing_keys(genesis, "it", tmp_path)
    assert pool_id.startswith("pool1")
    cert = cli.update_kes_keys(genesis, tmp_path / "it_cold.skey", tmp_path / "it_cold.counter",
                               "it", tmp_path)  # fmt: skip
    assert json.loads(Path(cert).read_text())["type"] == "NodeOperationalCertificate"

    # A fresh pool: valid now, no blocks, so the chain has no counter yet.
    info = cli.kes_period_info(cert)
    assert info.expired is False
    assert info.start_kes_period == info.current_kes_period
    assert info.end_kes_period == info.start_kes_period + info.max_kes_evolutions
    assert info.node_state_counter is None and info.counter_ok is True
    assert info.on_disk_counter == 1  # create_block_producing_keys issued number 0
    assert info.expiry is not None and info.expiry > datetime.now(timezone.utc)
    assert info.slots_until_expiry is not None and info.slots_until_expiry > 0

    # An opcert whose KES interval ended long ago: a result, not an exception.
    expired_cert = tmp_path / "expired.cert"
    start = max(info.current_kes_period - info.max_kes_evolutions - 10, 0)
    cli._run(["node", "issue-op-cert", "--kes-verification-key-file", tmp_path / "it_kes.vkey",
              "--cold-signing-key-file", tmp_path / "it_cold.skey",
              "--operational-certificate-issue-counter-file", tmp_path / "it_cold.counter",
              "--kes-period", str(start), "--out-file", expired_cert])  # fmt: skip
    expired = cli.kes_period_info(expired_cert)
    assert expired.expired is True
    assert expired.expiry is None and expired.slots_until_expiry is None
    assert list(cli.working_dir.glob("kes-period-info-*")) == []

    with pytest.raises(NodeCLIError):
        cli.kes_period_info(tmp_path / "it_kes.vkey")  # not an opcert


def test_days_conversions(cli, genesis):
    assert cli.days2slots(1, genesis) > 0
    assert cli.days2epochs(5, genesis) > 0


def test_leadership_schedule_current(cli, genesis, pool_id, vrf_skey):
    slots = cli.leadership_schedule(genesis, pool_id, "current", vrf_skey_file=vrf_skey)
    assert slots == sorted(slots, key=lambda s: s.slot)
    for slot in slots:
        assert slot.time.tzinfo is not None and slot.time.utcoffset().total_seconds() == 0
        assert slot.time.year >= 2022


def test_leadership_schedule_stdin_matches_file(cli, genesis, pool_id, vrf_skey):
    """§4.3: the key piped on stdin gives the same schedule as the key file."""
    from_file = cli.leadership_schedule(genesis, pool_id, "current", vrf_skey_file=vrf_skey)
    from_stdin = cli.leadership_schedule(
        genesis, pool_id, "current", vrf_skey_text=vrf_skey.read_text()
    )
    assert from_stdin == from_file


def test_leadership_schedule_next(cli, genesis, pool_id, vrf_skey):
    try:
        slots = cli.leadership_schedule(genesis, pool_id, "next", vrf_skey_file=vrf_skey)
    except LeadershipScheduleNotReady:
        tip = cli.tip()
        pytest.xfail(f"next epoch not ready yet (slot {tip.slot_in_epoch} of the epoch)")
    assert slots == sorted(slots, key=lambda s: s.slot)


def test_leadership_schedule_text_wrapper(cli, genesis, pool_id, vrf_skey):
    with pytest.warns(DeprecationWarning):
        text = cli.get_leadership_schedule(genesis, vrf_skey, pool_id, True, False)
    assert "SlotNo" in text


def test_cli_error_is_raised(cli):
    with pytest.raises(NodeCLIError) as exc_info:
        cli.get_utxos("not_an_address")
    assert exc_info.value.returncode == 1


def test_payment_address_readable(cli, payment_addr):
    utxos = cli.get_utxos(payment_addr)
    assert all(isinstance(u["Lovelace"], int) for u in utxos)
    assert cli.query_balance(payment_addr) == sum(u["Lovelace"] for u in utxos)


# ---- transactions (CT_ALLOW_TX=1) --------------------------------------------------
def test_send_payment_to_self(cli, allow_tx, payment_addr, payment_skey):
    before = {(u["TxHash"], u["TxIx"]) for u in cli.get_utxos(payment_addr)}
    txid = cli.send_payment(1.5, payment_addr, payment_addr, payment_skey)
    assert len(txid) == 64
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        utxos = cli.get_utxos(payment_addr)
        mine = [u for u in utxos if u["TxHash"] == txid]
        if mine:
            assert any(u["Lovelace"] == 1_500_000 for u in mine)
            assert {(u["TxHash"], u["TxIx"]) for u in utxos} != before
            print(f"tx {txid} in UTxO set at {datetime.now(timezone.utc).isoformat()}")
            return
        time.sleep(5)
    pytest.fail(f"Transaction {txid} did not appear in the UTxO set within 5 minutes")

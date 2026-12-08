"""cncli against a real node and a synced cncli database (testnet only)."""

from __future__ import annotations

import os

import pytest

from cardano_tools import LATEST_SUPPORTED_CNCLI_VERSION, CncliDbNotSynced, CncliError

pytestmark = pytest.mark.integration


def test_version(cncli):
    assert cncli.version() == LATEST_SUPPORTED_CNCLI_VERSION


def test_ping(cncli, cncli_node):
    host, port = cncli_node
    result = cncli.ping(host, port)
    assert result.network_protocol_version > 0


def test_ping_closed_port_raises(cncli):
    with pytest.raises(CncliError):
        cncli.ping("127.0.0.1", 1)


@pytest.fixture(scope="module")
def synced(cncli, cncli_node):
    """Bring the database to the tip (fast if it is already close)."""
    cncli.sync(*cncli_node)
    try:
        cncli.status()
    except CncliDbNotSynced as exc:
        pytest.skip(f"cncli database not at the tip: {exc}")


def test_nonce(cncli, synced):
    nonce = cncli.nonce("current")
    assert len(nonce) == 64


def test_leaderlog_matches_cardano_cli(cli, cncli, synced, genesis, pool_id, vrf_skey):
    """cncli and cardano-cli must assign the same slots for the current epoch."""
    pool_stake, active_stake = cli.stake_snapshot(pool_id).for_ledger_set("current")
    log = cncli.leaderlog(pool_id, pool_stake, active_stake, "current", vrf_skey_file=vrf_skey)
    assert log.epoch == cli.tip().epoch
    assert log.assigned_slots == sorted(log.assigned_slots, key=lambda s: s.slot)
    expected = cli.leadership_schedule(genesis, pool_id, "current", vrf_skey_file=vrf_skey)
    assert [s.slot for s in log.assigned_slots] == [s.slot for s in expected]
    assert [s.time for s in log.assigned_slots] == [s.time for s in expected]


def test_leaderlog_stdin_matches_file(cli, cncli, synced, pool_id, vrf_skey):
    pool_stake, active_stake = cli.stake_snapshot(pool_id).for_ledger_set("current")
    from_file = cncli.leaderlog(pool_id, pool_stake, active_stake, vrf_skey_file=vrf_skey)
    from_stdin = cncli.leaderlog(
        pool_id, pool_stake, active_stake, vrf_skey_text=vrf_skey.read_text()
    )
    assert from_stdin == from_file


def test_validate_recent_block(cli, cncli, synced):
    tip = cli.tip()
    result = cncli.validate(tip.hash)
    assert result["status"] == "ok"


def test_sign_and_verify(cncli, vrf_skey):
    vkey = vrf_skey.with_name(vrf_skey.name.replace(".skey", ".vkey"))
    vkey_hash = os.environ.get("CT_VRF_VKEY_HASH")
    if not vkey.exists() or not vkey_hash:
        pytest.skip("needs the .vkey next to CT_VRF_SKEY and CT_VRF_VKEY_HASH")
    nonce = cncli.challenge("pooltool.io")
    signature = cncli.sign("pooltool.io", nonce, vrf_skey_file=vrf_skey)
    assert cncli.verify("pooltool.io", nonce, signature, vkey, vkey_hash) is True

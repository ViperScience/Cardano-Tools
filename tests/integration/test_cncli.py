"""cncli against a real node and a synced cncli database (testnet only)."""

from __future__ import annotations

import os
import time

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
def synced(cncli):
    """Skip unless the cncli database is at the tip.

    The tests never sync it themselves: the database is usually owned by a
    running ``cncli sync`` service, and a second writer must not touch it.
    """
    try:
        cncli.status()
    except CncliDbNotSynced as exc:
        pytest.skip(f"cncli database not at the tip: {exc}")


def test_nonce(cncli, synced):
    nonce = cncli.nonce("current")
    assert len(nonce) == 64


def _stake(cli, cncli, socket, pool_id, ledger_set):
    """Stake from cncli pool-stake; falls back to cardano-cli where the released
    cncli cannot read it from cardano-node 11 ("Unexpected array length")."""
    try:
        return cncli.leaderlog_stake(socket, pool_id, ledger_set)
    except CncliError as exc:
        if "Unexpected array length" not in str(exc):
            raise
        return cli.stake_snapshot(pool_id).for_ledger_set(ledger_set)


def test_pool_stake_from_cncli(cli, cncli, socket_path, pool_id):
    """cncli pool-stake and cardano-cli stake-snapshot must agree."""
    try:
        from_cncli = cncli.leaderlog_stake(socket_path, pool_id, "current")
    except CncliError as exc:
        if "Unexpected array length" in str(exc):
            pytest.xfail(f"this cncli cannot read stake from the node: {exc}")
        raise
    assert from_cncli == cli.stake_snapshot(pool_id).for_ledger_set("current")


def test_leaderlog_matches_cardano_cli(cli, cncli, synced, socket_path, genesis, pool_id, vrf_skey):
    """cncli and cardano-cli must assign the same slots for the current epoch."""
    pool_stake, active_stake = _stake(cli, cncli, socket_path, pool_id, "current")
    log = cncli.leaderlog(pool_id, pool_stake, active_stake, "current", vrf_skey_file=vrf_skey)
    assert log.epoch == cli.tip().epoch
    assert log.assigned_slots == sorted(log.assigned_slots, key=lambda s: s.slot)
    expected = cli.leadership_schedule(genesis, pool_id, "current", vrf_skey_file=vrf_skey)
    assert [s.slot for s in log.assigned_slots] == [s.slot for s in expected]
    assert [s.time for s in log.assigned_slots] == [s.time for s in expected]


def test_leaderlog_stdin_matches_file(cli, cncli, synced, socket_path, pool_id, vrf_skey):
    pool_stake, active_stake = _stake(cli, cncli, socket_path, pool_id, "current")
    from_file = cncli.leaderlog(pool_id, pool_stake, active_stake, vrf_skey_file=vrf_skey)
    from_stdin = cncli.leaderlog(
        pool_id, pool_stake, active_stake, vrf_skey_text=vrf_skey.read_text()
    )
    assert from_stdin == from_file


def test_validate_and_dump_block(cli, cncli, synced, cncli_node):
    """Dumping from the block before the tip returns the tip block."""
    # The node's tip can be a few seconds ahead of the cncli database.
    tip = None
    for _ in range(30):
        try:
            tip = cncli.validate(cli.tip().hash)
            break
        except CncliError:
            time.sleep(2)
    assert tip is not None, "cncli database never caught up with the node tip"
    parent = cncli.validate(tip.prev_hash)
    block = cncli.dump_block(parent.slot, parent.hash, *cncli_node)
    assert block.prev_hash == parent.hash
    assert (block.slot, block.hash, block.block_number) == (tip.slot, tip.hash, tip.block_number)


def test_sign_and_verify(cncli, vrf_skey):
    vkey = vrf_skey.with_name(vrf_skey.name.replace(".skey", ".vkey"))
    vkey_hash = os.environ.get("CT_VRF_VKEY_HASH")
    if not vkey.exists() or not vkey_hash:
        pytest.skip("needs the .vkey next to CT_VRF_SKEY and CT_VRF_VKEY_HASH")
    nonce = cncli.challenge("pooltool.io")
    signature = cncli.sign("pooltool.io", nonce, vrf_skey_file=vrf_skey)
    assert cncli.verify("pooltool.io", nonce, signature, vkey, vkey_hash) is True

"""leadership_schedule(), its errors, and the deprecated text wrapper."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from cardano_tools import LeadershipScheduleNotReady, LeaderSlot, NodeCLIError
from cardano_tools.cli_tools import validate_pool_id

from .conftest import fixture_text

POOL_BECH32 = "pool1qp2xfc2eml6ut7xvy20rlvc7vwxej0a5c07emt4v3nr3xju7rw0"
POOL_HEX = "005464e159dff5c5f8cc229e3fb31e638d993fb4c3fd9daeac8cc713"
GENESIS = "/etc/cardano/preprod shelley-genesis.json"
VRF_TEXT = json.dumps(
    {
        "type": "VrfSigningKey_PraosVRF",
        "description": "VRF Signing Key",
        "cborHex": "5840" + "ab" * 64,
    }
)


def schedule_rule(fake_cli, **response):
    fake_cli.on("query", "leadership-schedule", **response)


def test_current_schedule_parsed_into_utc_leader_slots(node, fake_cli):
    schedule_rule(fake_cli, fixture="leadership_schedule_current")
    slots = node.leadership_schedule(GENESIS, POOL_BECH32, "current", vrf_skey_file="vrf.skey")
    expected = [
        LeaderSlot(e["slotNumber"], datetime.fromisoformat(e["slotTime"][:-1] + "+00:00"))
        for e in json.loads(fixture_text("leadership_schedule_current"))
    ]
    assert slots == expected
    assert slots and all(s.time.tzinfo is not None for s in slots)
    assert all(s.time.utcoffset().total_seconds() == 0 for s in slots)
    argv = fake_cli.argvs()[0]
    assert argv[-2:] == ["--current", "--output-json"]
    assert argv[argv.index("--genesis") + 1] == GENESIS  # spaces kept in one entry


def test_schedule_sorted_by_slot(node, fake_cli):
    out = [
        {"slotNumber": 30, "slotTime": "2026-12-07T10:00:30Z"},
        {"slotNumber": 10, "slotTime": "2026-12-07T10:00:10Z"},
        {"slotNumber": 20, "slotTime": "2026-12-07T10:00:20Z"},
    ]
    schedule_rule(fake_cli, stdout=json.dumps(out))
    slots = node.leadership_schedule(GENESIS, POOL_HEX, "next", vrf_skey_file="vrf.skey")
    assert [s.slot for s in slots] == [10, 20, 30]
    assert slots[0].time == datetime(2026, 12, 7, 10, 0, 10, tzinfo=timezone.utc)


def test_empty_schedule_with_exit_zero_is_empty_list(node, fake_cli):
    schedule_rule(fake_cli, fixture="leadership_schedule_next_empty")
    assert node.leadership_schedule(GENESIS, POOL_BECH32, "next", vrf_skey_file="v") == []


def test_empty_stdout_with_nonzero_exit_is_an_error_not_zero_blocks(node, fake_cli):
    schedule_rule(fake_cli, stdout="[]", stderr="something broke", rc=1)
    with pytest.raises(NodeCLIError):
        node.leadership_schedule(GENESIS, POOL_BECH32, "current", vrf_skey_file="v")


def test_next_not_ready(node, fake_cli):
    schedule_rule(fake_cli, fixture="leadership_schedule_next_not_ready")
    with pytest.raises(LeadershipScheduleNotReady) as exc_info:
        node.leadership_schedule(GENESIS, POOL_BECH32, "next", vrf_skey_file="v")
    assert isinstance(exc_info.value, NodeCLIError)
    assert exc_info.value.returncode == 1
    assert "PastHorizon" in exc_info.value.stderr


def test_same_stderr_for_current_is_plain_error(node, fake_cli):
    schedule_rule(fake_cli, fixture="leadership_schedule_next_not_ready")
    with pytest.raises(NodeCLIError) as exc_info:
        node.leadership_schedule(GENESIS, POOL_BECH32, "current", vrf_skey_file="v")
    assert not isinstance(exc_info.value, LeadershipScheduleNotReady)


def test_other_failure_on_next_is_node_cli_error(node, fake_cli):
    schedule_rule(fake_cli, fixture="error_no_socket")
    with pytest.raises(NodeCLIError) as exc_info:
        node.leadership_schedule(GENESIS, POOL_BECH32, "next", vrf_skey_file="v")
    assert not isinstance(exc_info.value, LeadershipScheduleNotReady)


def test_unparseable_output_raises(node, fake_cli):
    schedule_rule(fake_cli, stdout="SlotNo  UTC Time\n----")
    with pytest.raises(NodeCLIError, match="Unparseable"):
        node.leadership_schedule(GENESIS, POOL_BECH32, "current", vrf_skey_file="v")


@pytest.mark.parametrize(
    "pool_id",
    [
        "",
        "pool1",
        POOL_HEX.upper(),
        POOL_HEX[:-1],
        POOL_HEX + "0",
        POOL_BECH32[:-1] + "x",  # bad checksum
        "stake1" + POOL_BECH32[5:],
        "pool1abc; rm -rf /",
        "--current",
    ],
)
def test_invalid_pool_id_raises_before_running_cli(node, fake_cli, pool_id):
    schedule_rule(fake_cli, fixture="leadership_schedule_current")
    with pytest.raises(ValueError):
        node.leadership_schedule(GENESIS, pool_id, "current", vrf_skey_file="v")
    assert fake_cli.calls() == []


@pytest.mark.parametrize("pool_id", [POOL_BECH32, POOL_HEX])
def test_valid_pool_ids(pool_id):
    assert validate_pool_id(pool_id) == pool_id


def test_invalid_which_raises_before_running_cli(node, fake_cli):
    with pytest.raises(ValueError):
        node.leadership_schedule(GENESIS, POOL_HEX, "previous", vrf_skey_file="v")
    assert fake_cli.calls() == []


@pytest.mark.parametrize("kwargs", [{}, {"vrf_skey_file": "v", "vrf_skey_text": VRF_TEXT}])
def test_exactly_one_key_argument(node, fake_cli, kwargs):
    with pytest.raises(ValueError):
        node.leadership_schedule(GENESIS, POOL_HEX, "current", **kwargs)
    assert fake_cli.calls() == []


def test_vrf_key_text_goes_to_stdin_never_argv(node, fake_cli, caplog):
    schedule_rule(fake_cli, fixture="leadership_schedule_current")
    with caplog.at_level("DEBUG"):
        slots = node.leadership_schedule(GENESIS, POOL_HEX, "current", vrf_skey_text=VRF_TEXT)
    assert slots
    call = fake_cli.calls()[0]
    assert call["stdin"] == VRF_TEXT
    argv = call["argv"]
    assert argv[argv.index("--vrf-signing-key-file") + 1] == "/dev/stdin"
    cbor = json.loads(VRF_TEXT)["cborHex"]
    assert not any(cbor in a or "VrfSigningKey" in a for a in argv)
    assert cbor not in caplog.text


def test_vrf_key_text_not_in_error(node, fake_cli):
    schedule_rule(fake_cli, fixture="error_no_socket")
    with pytest.raises(NodeCLIError) as exc_info:
        node.leadership_schedule(GENESIS, POOL_HEX, "current", vrf_skey_text=VRF_TEXT)
    cbor = json.loads(VRF_TEXT)["cborHex"]
    assert cbor not in str(exc_info.value)
    assert not any(cbor in a for a in exc_info.value.cli_args)


def test_leadership_schedule_has_no_timeout(node, monkeypatch):
    import subprocess

    seen = {}
    real_run = subprocess.run

    def spy(*args, **kwargs):
        seen["timeout"] = kwargs.get("timeout", "missing")
        return real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    with pytest.raises(NodeCLIError):  # no rule configured -> fake exits 99
        node.leadership_schedule(GENESIS, POOL_HEX, "current", vrf_skey_file="v")
    assert seen["timeout"] is None


# ---- deprecated get_leadership_schedule ----------------------------------------
def test_deprecated_text_wrapper(node, fake_cli):
    schedule_rule(fake_cli, fixture="leadership_schedule_current_text")
    with pytest.warns(DeprecationWarning):
        text = node.get_leadership_schedule(GENESIS, "vrf.skey", POOL_HEX, True, False)
    assert "SlotNo" in text
    assert fake_cli.argvs()[0][-2:] == ["--current", "--output-text"]


def test_deprecated_text_wrapper_raises_on_failure(node, fake_cli):
    schedule_rule(fake_cli, fixture="leadership_schedule_next_not_ready")
    with pytest.warns(DeprecationWarning), pytest.raises(NodeCLIError):
        node.get_leadership_schedule(GENESIS, "vrf.skey", POOL_HEX, False, True)


@pytest.mark.parametrize("flags", [(False, False), (True, True)])
def test_deprecated_text_wrapper_needs_exactly_one_flag(node, flags):
    with pytest.warns(DeprecationWarning), pytest.raises(ValueError):
        node.get_leadership_schedule(GENESIS, "vrf.skey", POOL_HEX, *flags)

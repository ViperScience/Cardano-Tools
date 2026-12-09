"""cncli wrapper, replaying real cncli 6.8.3 output (tests/fixtures/cncli)."""

from __future__ import annotations

import json
import os
import signal
import socket
from pathlib import Path

import pytest

from cardano_tools import (
    Block,
    Cncli,
    CncliDbNotSynced,
    CncliError,
    LeaderLog,
    NodeCLI,
    StakeSnapshot,
)
from cardano_tools.cli_tools import pool_id_to_hex
from cardano_tools.cncli_tools import MAINNET_MAGIC, genesis_hash

from .conftest import FIXTURES, FakeCli, fixture_text

CNCLI_FIXTURES = FIXTURES / "cncli"
POOL_BECH32 = "pool1qp2xfc2eml6ut7xvy20rlvc7vwxej0a5c07emt4v3nr3xju7rw0"
POOL_HEX = "005464e159dff5c5f8cc229e3fb31e638d993fb4c3fd9daeac8cc713"
SHELLEY_GENESIS = FIXTURES / "preprod-shelley-genesis.json"
PREPROD_GENESIS_HASH = "162d29c4e1cf6b8a84f2d692e67a3ac6bc7851bc3e6e4afe64d15778bed8bd86"
VRF_SKEY_TEXT = '{"type": "VrfSigningKey_PraosVRF", "description": "", "cborHex": "5840aa"}'


def cncli_text(name: str, ext: str = "stdout") -> str:
    return (CNCLI_FIXTURES / f"{name}.{ext}").read_text()


@pytest.fixture
def fake_cncli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeCli:
    fake = FakeCli(tmp_path, monkeypatch, name="cncli", fixtures=CNCLI_FIXTURES)
    fake.on("--version", fixture="version")
    return fake


@pytest.fixture
def cncli(fake_cncli: FakeCli, tmp_path: Path) -> Cncli:
    db = tmp_path / "db dir" / "cncli.db"
    c = Cncli(
        fake_cncli.path,
        db,
        tmp_path / "byron-genesis.json",
        SHELLEY_GENESIS,
        network="--testnet-magic 1",
    )
    fake_cncli.clear_calls()
    return c


def arg(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


# ---- construction and version -------------------------------------------------
def test_version(cncli, fake_cncli):
    assert cncli.version() == "6.8.3"


def test_version_mismatch_warns(fake_cncli, tmp_path, caplog):
    fake_cncli.on("--version", first=True, stdout="cncli v5.0.0 <abc> (x86_64)\n")
    Cncli(fake_cncli.path, tmp_path / "db")
    assert "not the tested version" in caplog.text


def test_missing_binary_only_warns_then_raises(tmp_path, caplog):
    c = Cncli(tmp_path / "nope", tmp_path / "db")
    assert "Could not determine" in caplog.text
    with pytest.raises(CncliError) as exc_info:
        c.challenge("pooltool.io")
    assert exc_info.value.returncode == 127


@pytest.mark.parametrize(
    "network, magic",
    [("--mainnet", MAINNET_MAGIC), ("--testnet-magic 1", 1), (["--testnet-magic", "2"], 2)],
)
def test_network_magic(fake_cncli, tmp_path, network, magic):
    c = Cncli(fake_cncli.path, tmp_path / "db", network=network, check_version=False)
    assert c.network_magic == magic
    assert c.is_mainnet == (magic == MAINNET_MAGIC)


def test_os_environ_unchanged(cncli, fake_cncli):
    fake_cncli.on("challenge", fixture="challenge")
    before = dict(os.environ)
    cncli.challenge("pooltool.io")
    assert dict(os.environ) == before


# ---- error handling -----------------------------------------------------------
def test_json_error_raises_with_message(cncli, fake_cncli):
    fake_cncli.on("status", fixture="status_missing_db")
    with pytest.raises(CncliError) as exc_info:
        cncli.status()
    err = exc_info.value
    assert not isinstance(err, CncliDbNotSynced)
    assert err.returncode == 1
    assert err.error_message == "Leaderlog error: database not found!"
    assert "database not found" in str(err)


def test_not_synced_raises_specific_error(cncli, fake_cncli):
    fake_cncli.on("status", fixture="status_syncing")
    with pytest.raises(CncliDbNotSynced, match="db not fully synced"):
        cncli.status()
    assert cncli.is_synced() is False


def test_status_ok(cncli, fake_cncli):
    fake_cncli.on("status", stdout='{\n  "status": "ok"\n}\n')
    cncli.status()
    assert cncli.is_synced() is True
    argv = fake_cncli.argvs()[0]
    assert arg(argv, "--db") == str(cncli.db)
    assert arg(argv, "--shelley-genesis") == str(SHELLEY_GENESIS)


def test_is_synced_still_raises_other_errors(cncli, fake_cncli):
    fake_cncli.on("status", fixture="status_missing_db")
    with pytest.raises(CncliError):
        cncli.is_synced()


def test_argument_error_uses_stderr(cncli, fake_cncli):
    fake_cncli.on("status", fixture="clap_error")
    with pytest.raises(CncliError, match="required arguments were not provided"):
        cncli.status()


def test_crash_by_signal_raises(cncli, fake_cncli):
    fake_cncli.on("challenge", signal=signal.SIGSEGV)
    with pytest.raises(CncliError, match="killed by SIGSEGV") as exc_info:
        cncli.challenge("pooltool.io")
    assert exc_info.value.returncode == -signal.SIGSEGV


def test_status_error_with_exit_zero_still_raises(cncli, fake_cncli):
    fake_cncli.on("challenge", stdout='{"status": "error", "errorMessage": "nope"}', rc=0)
    with pytest.raises(CncliError, match="nope"):
        cncli.challenge("pooltool.io")


def test_unparseable_output_raises(cncli, fake_cncli):
    fake_cncli.on("challenge", stdout="not json")
    with pytest.raises(CncliError, match="Unparseable"):
        cncli.challenge("pooltool.io")


def test_timeout_raises(cncli, monkeypatch):
    import subprocess

    def boom(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", boom)
    with pytest.raises(CncliError, match="Timed out"):
        cncli.challenge("pooltool.io")


def test_genesis_required(fake_cncli, tmp_path):
    c = Cncli(fake_cncli.path, tmp_path / "db", check_version=False)
    with pytest.raises(ValueError, match="genesis"):
        c.status()
    assert fake_cncli.calls() == []


def test_shelley_transition_epoch_passed(fake_cncli, tmp_path):
    fake_cncli.on("status", stdout='{"status": "ok"}')
    c = Cncli(fake_cncli.path, tmp_path / "db", "b.json", "s.json",
              shelley_transition_epoch=4, check_version=False)  # fmt: skip
    c.status()
    assert arg(fake_cncli.argvs()[0], "--shelley-transition-epoch") == "4"


# ---- ping and sync ------------------------------------------------------------
def test_ping(cncli, fake_cncli):
    fake_cncli.on("ping", fixture="ping")
    result = cncli.ping("localhost", 4001)
    assert result.host == "localhost"
    assert result.port == 4001
    assert result.network_protocol_version == 14
    argv = fake_cncli.argvs()[0]
    assert arg(argv, "--network-magic") == "1"
    assert arg(argv, "--port") == "4001"


def test_ping_refused_raises(cncli, fake_cncli):
    fake_cncli.on("ping", fixture="ping_refused")
    with pytest.raises(CncliError, match="Connection refused"):
        cncli.ping("127.0.0.1", 1)


def test_host_names_resolved_in_python(cncli, fake_cncli, monkeypatch):
    """cncli 6.8.3 segfaults resolving remote names, so the wrapper resolves them."""
    fake_cncli.on("ping", fixture="ping")

    def fake_getaddrinfo(host, *args, **kwargs):
        assert host == "relay.example"
        return [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", 0, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.7", 0)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    cncli.ping("relay.example")
    assert arg(fake_cncli.argvs()[0], "--host") == "192.0.2.7"  # IPv4 preferred


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1"])
def test_ips_and_localhost_pass_through(host):
    assert Cncli.resolve_host(host) == host


def test_unresolvable_host_raises(monkeypatch):
    def fail(*args, **kwargs):
        raise socket.gaierror("Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    with pytest.raises(CncliError, match="Could not resolve"):
        Cncli.resolve_host("nope.invalid")


def test_genesis_hash_matches_node_config():
    assert genesis_hash(SHELLEY_GENESIS) == PREPROD_GENESIS_HASH


def test_sync_runs_to_tip_without_timeout(cncli, fake_cncli, monkeypatch):
    import subprocess

    seen = {}
    real_run = subprocess.run

    def spy(*args, **kwargs):
        seen["timeout"] = kwargs["timeout"]
        return real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    fake_cncli.on("sync")
    cncli.sync("127.0.0.1", 4001)
    argv = fake_cncli.argvs()[0]
    assert argv[0] == "sync" and "--no-service" in argv
    assert arg(argv, "--shelley-genesis-hash") == PREPROD_GENESIS_HASH
    assert arg(argv, "--db") == str(cncli.db)
    assert arg(argv, "--network-magic") == "1"
    assert "--use-redb" not in argv
    assert seen["timeout"] is None


def test_sync_redb(fake_cncli, tmp_path):
    fake_cncli.on("sync")
    c = Cncli(fake_cncli.path, tmp_path / "db", None, SHELLEY_GENESIS, use_redb=True,
              network="--testnet-magic 1", check_version=False)  # fmt: skip
    c.sync("127.0.0.1")
    assert "--use-redb" in fake_cncli.argvs()[0]


def test_sync_failure_raises(cncli, fake_cncli):
    fake_cncli.on(
        "sync",
        stdout='{"errorMessage": "blockstore error occurred: Sqlite error: Data integrity '
        'error: First block number must be positive", "status": "error"}',
        rc=1,
    )
    with pytest.raises(CncliError, match="First block number"):
        cncli.sync("127.0.0.1")


def test_start_sync_returns_process(cncli, fake_cncli, tmp_path):
    fake_cncli.on("sync", stdout="syncing\n")
    log = tmp_path / "sync.log"
    proc = cncli.start_sync("127.0.0.1", 4001, log_file=log)
    assert proc.wait(timeout=30) == 0
    argv = fake_cncli.argvs()[0]
    assert "--no-service" not in argv
    assert "syncing" in log.read_text()


@pytest.mark.parametrize("network, magic", [("--mainnet", "764824073"), ("--testnet-magic 1", "1")])
@pytest.mark.parametrize("use_redb", [False, True])
@pytest.mark.parametrize("resolve, host", [(True, "192.0.2.7"), (False, "relay.example")])
def test_sync_argv_is_what_start_sync_runs(monkeypatch, fake_cncli, tmp_path, network, magic, use_redb,
                                           resolve, host):  # fmt: skip
    fake_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.7", 0))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: fake_dns)
    fake_cncli.on("sync")
    c = Cncli(fake_cncli.path, tmp_path / "db", None, SHELLEY_GENESIS, network=network,
              use_redb=use_redb, check_version=False)  # fmt: skip
    argv = c.sync_argv("relay.example", 4001, resolve=resolve)
    assert argv[0] == c.cli
    assert arg(argv, "--host") == host
    assert arg(argv, "--network-magic") == magic
    assert arg(argv, "--shelley-genesis-hash") == PREPROD_GENESIS_HASH
    assert ("--use-redb" in argv) is use_redb
    assert "--no-service" not in argv
    assert c.start_sync("relay.example", 4001, resolve=resolve).wait(timeout=30) == 0
    assert fake_cncli.argvs()[0] == argv[1:]
    # sync() runs the same command with --no-service
    c.sync("relay.example", 4001, resolve=resolve)
    assert fake_cncli.argvs()[1] == [*argv[1:], "--no-service"]
    assert c.sync_argv("relay.example", 4001, resolve=resolve, service=False) == [
        *argv,
        "--no-service",
    ]


def test_start_sync_pipes_output(cncli, fake_cncli):
    import subprocess

    fake_cncli.on("sync", stdout="line one\nline two\n")
    proc = cncli.start_sync("127.0.0.1", 4001, stdout=subprocess.PIPE)
    lines = proc.stdout.read().decode().splitlines()
    proc.stdout.close()
    assert proc.wait(timeout=30) == 0
    assert lines == ["line one", "line two"]


def test_start_sync_env_is_added_to_the_environment(cncli, fake_cncli, monkeypatch):
    import subprocess

    seen = {}
    real_popen = subprocess.Popen

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy)
    monkeypatch.setenv("CT_TEST_KEEP", "yes")
    fake_cncli.on("sync")
    cncli.start_sync("127.0.0.1", 4001, env={"NO_COLOR": "1"}).wait(timeout=30)
    assert seen["env"]["NO_COLOR"] == "1"
    assert seen["env"]["CT_TEST_KEEP"] == "yes"  # the rest of the environment is kept
    assert seen["stderr"] == subprocess.STDOUT
    seen.clear()
    cncli.start_sync("127.0.0.1", 4001).wait(timeout=30)
    assert seen["env"] is None  # inherited unchanged


def test_start_sync_log_file_and_stdout_conflict(cncli, fake_cncli, tmp_path):
    import subprocess

    with pytest.raises(ValueError, match="not both"):
        cncli.start_sync("127.0.0.1", log_file=tmp_path / "x.log", stdout=subprocess.PIPE)
    assert fake_cncli.calls() == []


# ---- nonce, validate ----------------------------------------------------------
def test_nonce_not_synced(cncli, fake_cncli):
    fake_cncli.on("nonce", fixture="nonce_syncing")
    with pytest.raises(CncliDbNotSynced):
        cncli.nonce("next")
    assert arg(fake_cncli.argvs()[0], "--ledger-set") == "next"


def test_nonce_epoch_overrides_ledger_set(cncli, fake_cncli):
    fake_cncli.on("nonce", stdout="ab" * 32 + "\n")
    assert cncli.nonce(epoch=100) == "ab" * 32
    argv = fake_cncli.argvs()[0]
    assert arg(argv, "--epoch") == "100" and "--ledger-set" not in argv


@pytest.mark.parametrize("bad", ["later", "", None])
def test_invalid_ledger_set(cncli, bad):
    with pytest.raises(ValueError):
        cncli.nonce(bad)


def test_validate(cncli, fake_cncli):
    fake_cncli.on("validate", fixture="validate")  # real capture (preprod)
    block = cncli.validate(DUMP_POINT_HASH[:10])
    assert block.hash == DUMP_POINT_HASH
    assert (block.block_number, block.slot) == (1233840, DUMP_POINT_SLOT)
    assert block.orphaned is False
    assert len(block.prev_hash) == 64
    assert arg(fake_cncli.argvs()[0], "--hash") == DUMP_POINT_HASH[:10]


def test_validate_orphaned(cncli, fake_cncli):
    data = json.loads(cncli_text("validate"))
    data["status"] = "orphaned"
    fake_cncli.on("validate", stdout=json.dumps(data))
    assert cncli.validate(DUMP_POINT_HASH).orphaned is True


def test_validate_missing_block(cncli, fake_cncli):
    fake_cncli.on("validate", fixture="validate_missing")
    with pytest.raises(CncliError, match="Block not found"):
        cncli.validate("00112233")


def test_validate_rejects_non_hex(cncli):
    with pytest.raises(ValueError):
        cncli.validate("--db")


# ---- leaderlog ----------------------------------------------------------------
def test_leaderlog_not_synced(cncli, fake_cncli):
    fake_cncli.on("leaderlog", fixture="leaderlog_syncing")
    with pytest.raises(CncliDbNotSynced):
        cncli.leaderlog(POOL_HEX, 1, 2, vrf_skey_file="vrf.skey")


def test_leaderlog_args(cncli, fake_cncli):
    fake_cncli.on("leaderlog", fixture="leaderlog_syncing")
    with pytest.raises(CncliDbNotSynced):
        cncli.leaderlog(POOL_BECH32, 19_528_739_891, 1_590_576_856_992_563, "next",
                        vrf_skey_file="my keys/vrf.skey")  # fmt: skip
    argv = fake_cncli.argvs()[0]
    assert arg(argv, "--pool-id") == POOL_HEX  # bech32 converted to hex
    assert arg(argv, "--pool-vrf-skey") == "my keys/vrf.skey"
    assert arg(argv, "--pool-stake") == "19528739891"
    assert arg(argv, "--active-stake") == "1590576856992563"
    assert arg(argv, "--ledger-set") == "next"
    assert arg(argv, "--tz") == "UTC"


def test_leaderlog_key_text_goes_to_stdin_only(cncli, fake_cncli):
    fake_cncli.on("leaderlog", fixture="leaderlog_syncing")
    with pytest.raises(CncliDbNotSynced) as exc_info:
        cncli.leaderlog(POOL_HEX, 1, 2, vrf_skey_text=VRF_SKEY_TEXT)
    call = fake_cncli.calls()[0]
    assert arg(call["argv"], "--pool-vrf-skey") == "/dev/stdin"
    assert call["stdin"] == VRF_SKEY_TEXT
    assert "cborHex" not in " ".join(call["argv"])
    assert "cborHex" not in str(exc_info.value)


@pytest.mark.parametrize(
    "kwargs",
    [{}, {"vrf_skey_file": "a", "vrf_skey_text": "b"}],
)
def test_leaderlog_needs_exactly_one_key(cncli, fake_cncli, kwargs):
    with pytest.raises(ValueError):
        cncli.leaderlog(POOL_HEX, 1, 2, **kwargs)
    assert fake_cncli.calls() == []


@pytest.mark.parametrize("pool", ["pool1notvalid", "zz" * 28, "--db"])
def test_leaderlog_invalid_pool_id(cncli, fake_cncli, pool):
    with pytest.raises(ValueError):
        cncli.leaderlog(pool, 1, 2, vrf_skey_file="vrf.skey")
    assert fake_cncli.calls() == []


def test_leaderlog_invalid_stake(cncli):
    with pytest.raises(ValueError):
        cncli.leaderlog(POOL_HEX, 1, 0, vrf_skey_file="vrf.skey")


def test_pool_id_to_hex():
    assert pool_id_to_hex(POOL_BECH32) == POOL_HEX
    assert pool_id_to_hex(POOL_HEX) == POOL_HEX


# ---- stake snapshot (cardano-cli) ---------------------------------------------
def test_stake_snapshot(node: NodeCLI, fake_cli):
    fake_cli.on("query", "stake-snapshot", fixture="query_stake_snapshot")
    snap = node.stake_snapshot(POOL_BECH32)
    data = json.loads(fixture_text("query_stake_snapshot"))
    assert snap.pool_id == POOL_HEX
    assert snap.for_ledger_set("current") == (
        data["pools"][POOL_HEX]["stakeSet"],
        data["total"]["stakeSet"],
    )
    assert snap.for_ledger_set("next") == (
        data["pools"][POOL_HEX]["stakeMark"],
        data["total"]["stakeMark"],
    )
    assert snap.for_ledger_set("prev")[1] == data["total"]["stakeGo"]
    argv = fake_cli.argvs()[0]
    assert arg(argv, "--stake-pool-id") == POOL_BECH32
    with pytest.raises(ValueError):
        snap.for_ledger_set("later")


def test_stake_snapshot_invalid_pool(node, fake_cli):
    with pytest.raises(ValueError):
        node.stake_snapshot("nope")
    assert fake_cli.calls() == []


def test_stake_snapshot_expects_one_pool():
    with pytest.raises(ValueError):
        StakeSnapshot.from_json({"pools": {}, "total": {}})


# ---- pooltool signing ---------------------------------------------------------
def test_challenge(cncli, fake_cncli):
    fake_cncli.on("challenge", fixture="challenge")
    nonce = cncli.challenge("pooltool.io")
    assert nonce == json.loads(cncli_text("challenge"))["nonce"]


def test_sign_with_file_and_text(cncli, fake_cncli):
    fake_cncli.on("sign", fixture="sign")
    nonce = json.loads(cncli_text("challenge"))["nonce"]
    expected = json.loads(cncli_text("sign"))["signature"]
    assert cncli.sign("pooltool.io", nonce, vrf_skey_file="vrf.skey") == expected
    assert cncli.sign("pooltool.io", nonce, vrf_skey_text=VRF_SKEY_TEXT) == expected
    first, second = fake_cncli.calls()
    assert arg(first["argv"], "--pool-vrf-skey") == "vrf.skey"
    assert arg(second["argv"], "--pool-vrf-skey") == "/dev/stdin"
    assert second["stdin"] == VRF_SKEY_TEXT


def test_sign_missing_key_raises(cncli, fake_cncli):
    fake_cncli.on("sign", fixture="sign_missing")
    with pytest.raises(CncliError, match="No such file"):
        cncli.sign("pooltool.io", "ab", vrf_skey_file="nope.skey")


def _verify_args():
    return (
        "pooltool.io",
        json.loads(cncli_text("challenge"))["nonce"],
        json.loads(cncli_text("sign"))["signature"],
        "vrf.vkey",
        "3a22ab7014ed6ddc5587dd706795242d0df08b0a4de8789ea6e9b86d5ef2588b",
    )


def test_verify_ok(cncli, fake_cncli):
    fake_cncli.on("verify", fixture="verify")
    assert cncli.verify(*_verify_args()) is True


def test_verify_bad_signature_is_false(cncli, fake_cncli):
    fake_cncli.on("verify", fixture="verify_bad_sig")
    assert cncli.verify(*_verify_args()) is False


def test_verify_wrong_key_hash_raises(cncli, fake_cncli):
    fake_cncli.on("verify", fixture="verify_bad_hash")
    with pytest.raises(CncliError, match="did not match"):
        cncli.verify(*_verify_args())


def test_sendslots(cncli, fake_cncli):
    fake_cncli.on("sendslots", stdout='{"status": "ok"}')
    assert cncli.sendslots("pooltool.json") == {"status": "ok"}
    assert arg(fake_cncli.argvs()[0], "--config") == "pooltool.json"


def test_start_sendtip(cncli, fake_cncli):
    fake_cncli.on("sendtip")
    proc = cncli.start_sendtip("pooltool.json", "/usr/bin/cardano-node")
    assert proc.wait(timeout=30) == 0
    assert arg(fake_cncli.argvs()[0], "--cardano-node") == "/usr/bin/cardano-node"


# ---- stake (cncli pool-stake) -------------------------------------------------
# Output format of cncli main (ba38163+, writes "<pool hex>,<stake>,<total>,"),
# taken from its tests/cli_outcomes.rs. SYNTHETIC: the released 6.8.3 cannot
# produce it against cardano-node 11.1.3 (see test_pool_stake_node11_fails).
POOL_STAKE_CSV = f"{'01' * 28},600,1020,\n{POOL_HEX},420,1020,\n"


def test_pool_stake_parses_csv(cncli, fake_cncli):
    fake_cncli.on("pool-stake", write={"--output-file": POOL_STAKE_CSV})
    stakes = cncli.pool_stake("/sock dir/node.socket", "set")
    assert stakes.name == "set" and stakes.total == 1020
    assert stakes.stake_of(POOL_BECH32) == 420
    assert stakes.stake_of("ab" * 28) == 0  # no stake in this snapshot
    argv = fake_cncli.argvs()[0]
    assert arg(argv, "--socket-path") == "/sock dir/node.socket"
    assert arg(argv, "--name") == "set"
    assert arg(argv, "--network-id") == "0"
    assert arg(argv, "--network-magic") == "1"
    assert not Path(arg(argv, "--output-file")).exists()  # temporary file removed


def test_pool_stake_keeps_requested_output_file(cncli, fake_cncli, tmp_path):
    fake_cncli.on("pool-stake", write={"--output-file": POOL_STAKE_CSV})
    out = tmp_path / "mark.csv"
    cncli.pool_stake("/sock", output_file=out)
    assert out.read_text() == POOL_STAKE_CSV


def test_pool_stake_node11_fails(cncli, fake_cncli):
    """Real capture: cncli 6.8.3 against cardano-node 11.1.3."""
    fake_cncli.on("pool-stake", fixture="pool_stake_node11")
    with pytest.raises(CncliError, match="Unexpected array length"):
        cncli.pool_stake("/sock")


def test_pool_stake_inconsistent_totals(cncli, fake_cncli):
    fake_cncli.on("pool-stake", write={"--output-file": f"{'01' * 28},1,5,\n{'02' * 28},1,6,\n"})
    with pytest.raises(CncliError, match="inconsistent totals"):
        cncli.pool_stake("/sock")


def test_pool_stake_invalid_name(cncli):
    with pytest.raises(ValueError):
        cncli.pool_stake("/sock", "today")


def test_pool_stake_mainnet_args(fake_cncli, tmp_path):
    fake_cncli.on("pool-stake", write={"--output-file": ""})
    c = Cncli(fake_cncli.path, tmp_path / "db", check_version=False)
    assert c.pool_stake("/sock").total == 0
    argv = fake_cncli.argvs()[0]
    assert arg(argv, "--network-id") == "1"
    assert arg(argv, "--network-magic") == str(MAINNET_MAGIC)


@pytest.mark.parametrize(
    "ledger_set, snapshot", [("next", "mark"), ("current", "set"), ("prev", "go")]
)
def test_leaderlog_stake_uses_matching_snapshot(cncli, fake_cncli, ledger_set, snapshot):
    fake_cncli.on("pool-stake", write={"--output-file": POOL_STAKE_CSV})
    assert cncli.leaderlog_stake("/sock", POOL_BECH32, ledger_set) == (420, 1020)
    assert arg(fake_cncli.argvs()[0], "--name") == snapshot


def test_leaderlog_fetches_stake_with_socket_path(cncli, fake_cncli):
    fake_cncli.on("pool-stake", write={"--output-file": POOL_STAKE_CSV})
    fake_cncli.on("leaderlog", fixture="leaderlog_syncing")
    with pytest.raises(CncliDbNotSynced):
        cncli.leaderlog(POOL_BECH32, ledger_set="next", socket_path="/sock",
                        vrf_skey_file="vrf.skey")  # fmt: skip
    stake_call, log_call = fake_cncli.argvs()
    assert arg(stake_call, "--name") == "mark"
    assert arg(log_call, "--pool-stake") == "420"
    assert arg(log_call, "--active-stake") == "1020"


@pytest.mark.parametrize(
    "kwargs",
    [
        {},  # neither stake nor socket
        {"pool_stake": 1},  # only one of the two
        {"socket_path": "/sock", "epoch": 7},  # epoch needs explicit stake
    ],
)
def test_leaderlog_stake_arguments_validated(cncli, fake_cncli, kwargs):
    with pytest.raises(ValueError):
        cncli.leaderlog(POOL_HEX, vrf_skey_file="vrf.skey", **kwargs)
    assert fake_cncli.calls() == []


# ---- snapshot (cncli, per stake address) ---------------------------------------
def test_snapshot_args(cncli, fake_cncli, tmp_path):
    fake_cncli.on("snapshot", write={"--output-file": "address,stake\n"})
    out = cncli.snapshot("/sock/node.socket", tmp_path / "mark.csv", "set")
    assert out.read_text().startswith("address")
    argv = fake_cncli.argvs()[0]
    assert arg(argv, "--network-id") == "0"
    assert arg(argv, "--stake-prefix") == "stake_test"
    assert arg(argv, "--name") == "set"


def test_snapshot_incompatible_node_raises(cncli, fake_cncli, tmp_path):
    """cncli 6.8.3 against cardano-node 11.1.3 (real capture)."""
    fake_cncli.on("snapshot", fixture="snapshot")
    with pytest.raises(CncliError, match="Unexpected array length"):
        cncli.snapshot("/sock", tmp_path / "mark.csv")


# ---- dump-block ----------------------------------------------------------------
# Real capture from a preprod node: the point is block 35415242/6ae276..., and
# the next block (35415298/a02a14...) was read independently from the cncli DB.
DUMP_POINT_SLOT = 35415242
DUMP_POINT_HASH = "6ae276a55ce409f1d52ca9bbe8fa089f288a90c2e18076ae121bf9d373595142"
NEXT_SLOT = 35415298
NEXT_HASH = "a02a14251ce94d3e122ce30543e9b254c6bec4995d394325a4e00678937440b9"


def test_dump_block_returns_the_next_block(cncli, fake_cncli):
    fake_cncli.on("dump-block", fixture="dump_block")
    block = cncli.dump_block(DUMP_POINT_SLOT, DUMP_POINT_HASH, "127.0.0.1", 4001)
    assert block.era == 6  # Babbage
    assert block.slot == NEXT_SLOT
    assert block.prev_hash == DUMP_POINT_HASH
    assert block.hash == NEXT_HASH  # blake2b-256 of the header we located
    assert block.block_number == 1233841
    assert block.cbor_hex == cncli_text("dump_block").strip()
    argv = fake_cncli.argvs()[0]
    assert arg(argv, "--intersect-slot") == str(DUMP_POINT_SLOT)
    assert arg(argv, "--intersect-hash") == DUMP_POINT_HASH
    assert arg(argv, "--network-magic") == "1"
    assert arg(argv, "--port") == "4001"


@pytest.mark.parametrize(
    "fixture, message",
    [
        ("dump_block_not_found", "Intersection not found"),
        ("dump_block_refused", "Connection refused"),
    ],
)
def test_dump_block_errors(cncli, fake_cncli, fixture, message):
    fake_cncli.on("dump-block", fixture=fixture)
    with pytest.raises(CncliError, match=message):
        cncli.dump_block(DUMP_POINT_SLOT, DUMP_POINT_HASH, "127.0.0.1", 4001)


def test_dump_block_rejects_bad_hash_before_running(cncli, fake_cncli):
    with pytest.raises(ValueError):
        cncli.dump_block(1, "xyz", "127.0.0.1")
    assert fake_cncli.calls() == []


def test_dump_block_unparseable_output(cncli, fake_cncli):
    fake_cncli.on("dump-block", stdout="zz")
    with pytest.raises(CncliError, match="Unexpected dump-block output"):
        cncli.dump_block(1, "ab", "127.0.0.1")
    fake_cncli.on("dump-block", first=True, stdout="8206")  # Babbage tag, block missing
    with pytest.raises(CncliError, match="Could not parse block"):
        cncli.dump_block(1, "ab", "127.0.0.1")


def test_block_byron_is_not_parsed():
    block = Block.from_cbor(bytes.fromhex("820180"))  # [1, []]
    assert block.era == 1 and block.slot is None and block.hash is None


# Real capture: preview, epoch 1504 ("prev" ledger set), a small pool with no
# assigned slots. Stake values came from cardano-cli query stake-snapshot (go).
REAL_POOL_HEX = "5ee16c01ff8b53dd44b3fc590205decb463f5edd2c73b62aa3b44fe3"
REAL_NONCE = "08025012054f9b64c3a7bce8737aa918e026caac6ebe96181c90aa6ded66726f"


def test_leaderlog_real_capture(cncli, fake_cncli):
    fake_cncli.on("leaderlog", fixture="leaderlog")
    log = cncli.leaderlog(REAL_POOL_HEX, 20_553_681_077, 1_827_648_890_041_489, "prev",
                          vrf_skey_file="vrf.skey")  # fmt: skip
    assert log.epoch == 1504
    assert log.epoch_nonce == REAL_NONCE
    assert log.consensus == "cpraos"
    assert log.pool_id == REAL_POOL_HEX
    assert log.active_stake == 20_553_681_077
    assert log.total_active_stake == 1_827_648_890_041_489
    assert log.sigma == pytest.approx(20_553_681_077 / 1_827_648_890_041_489)
    assert log.epoch_slots == 0
    assert log.assigned_slots == []
    assert log.epoch_slots_ideal == pytest.approx(0.05)


def test_nonce_real_capture(cncli, fake_cncli):
    fake_cncli.on("nonce", fixture="nonce")
    assert cncli.nonce("prev") == REAL_NONCE
    assert arg(fake_cncli.argvs()[0], "--ledger-set") == "prev"


def test_leaderlog_parsing_fields_are_typed():
    # Synthetic: the real capture above has no assigned slots.
    data = {
        "status": "ok",
        "epoch": 5,
        "epochNonce": "ab",
        "consensus": "cpraos",
        "epochSlots": 2,
        "epochSlotsIdeal": 1.5,
        "maxPerformance": 133.33,
        "poolId": POOL_HEX,
        "sigma": 0.001,
        "activeStake": 10,
        "totalActiveStake": 1000,
        "d": 0.0,
        "f": 0.05,
        "assignedSlots": [
            {"no": 2, "slot": 20, "slotInEpoch": 2, "at": "2026-12-08T00:00:20+00:00"},
            {"no": 1, "slot": 10, "slotInEpoch": 1, "at": "2026-12-08T00:00:10+00:00"},
        ],
    }
    log = LeaderLog.from_json(data)
    assert [s.slot for s in log.assigned_slots] == [10, 20]
    assert log.assigned_slots[0].time.tzinfo is not None

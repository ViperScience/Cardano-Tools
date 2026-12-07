"""Execution core: argv lists, per-call environment, errors, deprecated wrapper."""

from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from cardano_tools import NodeCLI, NodeCLIError
from cardano_tools.cli_tools import CliResult, _normalize_network

from .conftest import SOCKET, fixture_text


def test_nonzero_exit_raises_with_code_and_first_stderr_line(node, fake_cli):
    fake_cli.on("query", "tip", fixture="error_no_socket")
    with pytest.raises(NodeCLIError) as exc_info:
        node.tip()
    err = exc_info.value
    assert err.returncode == 1
    assert err.stderr == fixture_text("error_no_socket", "stderr").strip()
    assert "exited with code 1" in str(err)
    assert "Network.Socket.connect" in str(err)
    assert err.cli_args[1:4] == ["query", "tip", "--testnet-magic"]


def test_error_message_includes_error_line_after_generic_first_line(node, fake_cli):
    fake_cli.on("query", "tip", stderr="Command failed: query tip\nError: boom\nmore", rc=1)
    with pytest.raises(NodeCLIError, match=r"Command failed: query tip Error: boom"):
        node.tip()


def test_os_environ_unchanged_and_child_sees_socket(node, fake_cli):
    fake_cli.on("query", "tip", fixture="query_tip")
    before = dict(os.environ)
    node.tip()
    assert dict(os.environ) == before
    assert "CARDANO_NODE_SOCKET_PATH" not in os.environ or (
        os.environ["CARDANO_NODE_SOCKET_PATH"] == before.get("CARDANO_NODE_SOCKET_PATH")
    )
    assert fake_cli.calls()[0]["socket"] == SOCKET


def test_two_instances_in_threads_use_their_own_sockets(fake_cli, working_dir):
    fake_cli.on("query", "tip", fixture="query_tip")
    a = NodeCLI(fake_cli.path, "/sock/a", working_dir, network="--testnet-magic 1")
    b = NodeCLI(fake_cli.path, "/sock/b", working_dir, network="--testnet-magic 1")
    fake_cli.clear_calls()
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda cli: cli.tip(), [a, b] * 8))
    sockets = [c["socket"] for c in fake_cli.calls()]
    assert sorted(sockets) == ["/sock/a"] * 8 + ["/sock/b"] * 8


def test_paths_with_spaces_are_single_argv_entries(node, fake_cli, working_dir):
    fake_cli.on("address", "key-gen")
    fake_cli.on("stake-address", "key-gen")
    fake_cli.on("address", "build", write={"--out-file": "addr_test1xyz"})
    fake_cli.on("stake-address", "build", write={"--out-file": "stake_test1xyz"})
    assert node.make_address("my wallet") == "addr_test1xyz"
    keygen = fake_cli.argvs()[0]
    assert str(working_dir / "my wallet.vkey") in keygen
    assert str(working_dir / "my wallet.skey") in keygen
    # The binary itself lives in "bin dir" and still ran.
    assert " " in str(fake_cli.path)


def test_cli_result_fields(node, fake_cli):
    fake_cli.on("query", "tip", stdout="  out  \n", stderr=" err ", rc=0)
    result = node._run(["query", "tip"])
    assert result == CliResult([str(fake_cli.path), "query", "tip"], 0, "out", "err")


def test_check_false_returns_failures(node, fake_cli):
    fake_cli.on("query", "tip", fixture="error_no_socket")
    result = node._run(["query", "tip"], check=False)
    assert result.returncode == 1


def test_timeout_raises_node_cli_error(node, monkeypatch):
    import subprocess

    def boom(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", boom)
    with pytest.raises(NodeCLIError, match="Timed out"):
        node._run(["query", "tip"], timeout=0.01)


@pytest.mark.parametrize(
    "network, expected",
    [
        ("--mainnet", ["--mainnet"]),
        ("--testnet-magic 1", ["--testnet-magic", "1"]),
        (["--testnet-magic", "2"], ["--testnet-magic", "2"]),
        (("--testnet-magic", 42), ["--testnet-magic", "42"]),
    ],
)
def test_network_normalization(network, expected):
    assert _normalize_network(network) == expected


@pytest.mark.parametrize("bad", ["", "--testnet", "--testnet-magic", "--testnet-magic x", "1"])
def test_invalid_network_rejected(bad):
    with pytest.raises(ValueError):
        _normalize_network(bad)


def test_network_flag_is_passed_as_two_entries(node, fake_cli):
    fake_cli.on("query", "tip", fixture="query_tip")
    node.tip()
    argv = fake_cli.argvs()[0]
    i = argv.index("--testnet-magic")
    assert argv[i + 1] == "1"


def test_version_check_warns_on_mismatch(fake_cli, working_dir, caplog):
    fake_cli.on("--version", first=True, stdout="cardano-cli 9.0.0.0 - linux\n")
    with caplog.at_level(logging.WARNING):
        NodeCLI(fake_cli.path, SOCKET, working_dir)
    assert "not the tested version" in caplog.text


def test_version_check_matching_version_is_quiet(fake_cli, working_dir, caplog):
    with caplog.at_level(logging.WARNING):
        cli = NodeCLI(fake_cli.path, SOCKET, working_dir)
    assert caplog.text == ""
    assert cli.check_node_version() == "11.2.3.0"


def test_version_check_failure_only_warns(fake_cli, working_dir, caplog):
    fake_cli.on("--version", first=True, stderr="broken", rc=3)
    with caplog.at_level(logging.WARNING):
        NodeCLI(fake_cli.path, SOCKET, working_dir)
    assert "Could not determine" in caplog.text


def test_version_check_missing_binary_only_warns(working_dir, caplog):
    with caplog.at_level(logging.WARNING):
        NodeCLI("/nonexistent/cardano-cli", SOCKET, working_dir)
    assert "Could not determine" in caplog.text


def test_check_version_false_skips_the_call(fake_cli, working_dir):
    NodeCLI(fake_cli.path, SOCKET, working_dir, check_version=False)
    assert fake_cli.calls() == []


def test_pathlike_arguments_accepted(fake_cli, working_dir):
    cli = NodeCLI(fake_cli.path, SOCKET, working_dir)  # Path objects throughout
    assert cli.cli == str(fake_cli.path)
    assert cli.working_dir == working_dir


def test_legacy_era_flag_is_deprecated(fake_cli, working_dir):
    with pytest.warns(DeprecationWarning, match="era"):
        cli = NodeCLI(fake_cli.path, SOCKET, working_dir, era="--babbage-era")
    assert cli.era == "latest"


def test_explicit_era_group_used(fake_cli, working_dir):
    fake_cli.on("conway", "stake-pool", "id", fixture="stake_pool_id")
    cli = NodeCLI(fake_cli.path, SOCKET, working_dir, era="conway")
    assert cli.get_stake_pool_id("cold.vkey").startswith("pool1")


# ---- deprecated run_cli -----------------------------------------------------
def test_run_cli_is_deprecated_but_works(node, fake_cli):
    fake_cli.on("query", "tip", fixture="query_tip")
    with pytest.warns(DeprecationWarning):
        stdout, stderr = node.run_cli(f"'{fake_cli.path}' query tip --testnet-magic 1")
    assert '"epoch"' in stdout
    assert stderr == ""
    assert fake_cli.calls()[0]["socket"] == SOCKET


def test_run_cli_raises_on_failure(node, fake_cli):
    fake_cli.on("query", "tip", fixture="error_no_socket")
    with pytest.warns(DeprecationWarning), pytest.raises(NodeCLIError):
        node.run_cli(f"'{fake_cli.path}' query tip --testnet-magic 1")


def test_no_module_mutates_os_environ():
    """Static guard: nothing in the package assigns to os.environ."""
    import pathlib

    import cardano_tools

    pkg = pathlib.Path(cardano_tools.__file__).parent
    for src in pkg.rglob("*.py"):
        text = src.read_text()
        assert "os.environ[" not in text, src
        assert "os.putenv" not in text, src
        assert "os.environ.update" not in text, src


def test_missing_binary_raises_node_cli_error(working_dir):
    cli = NodeCLI("/nonexistent/cardano-cli", SOCKET, working_dir, check_version=False)
    with pytest.raises(NodeCLIError) as exc_info:
        cli.tip()
    assert exc_info.value.returncode == 127


def test_timeout_attribute_is_default_and_overridable(node, monkeypatch):
    import subprocess

    seen = []
    real_run = subprocess.run

    def spy(*args, **kwargs):
        seen.append(kwargs["timeout"])
        return real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    for _ in range(2):
        with pytest.raises(NodeCLIError):  # no rule configured
            node.tip()
        node.timeout = 300
    assert seen == [60.0, 300]

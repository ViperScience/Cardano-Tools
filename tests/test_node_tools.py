"""CardanoNode: command line and process lifecycle."""

from __future__ import annotations

import sys

import pytest

from cardano_tools import CardanoNode, CardanoNodeError


def make_node(**kwargs):
    defaults = dict(
        binary="/opt/cardano/bin/cardano-node",
        topology="/etc/cardano/my topology.json",
        database_path="/var/lib/cardano/db",
        socket_path="/run/cardano/node.socket",
        config="/etc/cardano/config.json",
    )
    return CardanoNode(**{**defaults, **kwargs})


def test_relay_command_is_argv_list():
    args = make_node(host_addr="0.0.0.0").command()
    assert args[:2] == ["/opt/cardano/bin/cardano-node", "run"]
    assert args[args.index("--topology") + 1] == "/etc/cardano/my topology.json"
    assert args[args.index("--port") + 1] == "3001"
    assert args[args.index("--host-addr") + 1] == "0.0.0.0"
    assert "--shelley-kes-key" not in args


def test_pool_command():
    args = make_node(kes_key="kes.skey", vrf_key="vrf.skey", cert="op.cert").command("pool")
    assert args[-6:] == [
        "--shelley-kes-key", "kes.skey",
        "--shelley-vrf-key", "vrf.skey",
        "--shelley-operational-certificate", "op.cert",
    ]  # fmt: skip


def test_pool_mode_requires_keys():
    with pytest.raises(CardanoNodeError):
        make_node().command("pool")


def test_unknown_mode():
    with pytest.raises(CardanoNodeError):
        make_node().command("producer")


def test_start_and_stop(tmp_path):
    # A stand-in "node" that waits for SIGINT and exits 0.
    script = tmp_path / "node.py"
    script.write_text(
        "import signal, sys, time\n"
        "signal.signal(signal.SIGINT, lambda *a: sys.exit(0))\n"
        "time.sleep(30)\n"
    )
    binary = tmp_path / "cardano-node"
    binary.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    binary.chmod(0o755)
    node = make_node(binary=binary)
    assert node.stop() is None  # not started yet
    node.start()
    with pytest.raises(CardanoNodeError):
        node.start()  # already running
    import time

    time.sleep(0.5)  # let the handler install
    assert node.stop(timeout=10) == 0

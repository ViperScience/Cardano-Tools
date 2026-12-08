"""Integration tests against a real, synced node on a testnet.

Run with scripts/integration-test.sh (never in CI). Configuration comes from the
CT_* environment variables documented in that script; tests whose variables are
missing are skipped with the reason.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from cardano_tools import NodeCLI


def env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is not set")
    return value


@pytest.fixture(scope="session")
def network() -> str:
    network = os.environ.get("CT_NETWORK", "--testnet-magic 1")
    if "mainnet" in network:
        pytest.exit("Refusing to run integration tests against mainnet.", returncode=2)
    return network


@pytest.fixture(scope="session")
def cli(network, tmp_path_factory) -> NodeCLI:
    binary = env("CT_CARDANO_CLI")
    socket = env("CT_NODE_SOCKET")
    working_dir = tmp_path_factory.mktemp("cardano tools work")
    return NodeCLI(binary, socket, working_dir, network=network)


@pytest.fixture(scope="session")
def genesis() -> Path:
    return Path(env("CT_SHELLEY_GENESIS"))


@pytest.fixture(scope="session")
def pool_id() -> str:
    return env("CT_POOL_ID")


@pytest.fixture(scope="session")
def vrf_skey() -> Path:
    return Path(env("CT_VRF_SKEY"))


@pytest.fixture(scope="session")
def payment_addr() -> str:
    return env("CT_TEST_PAYMENT_ADDR")


@pytest.fixture(scope="session")
def payment_skey() -> Path:
    return Path(env("CT_TEST_PAYMENT_SKEY"))


@pytest.fixture(scope="session")
def allow_tx() -> None:
    if os.environ.get("CT_ALLOW_TX") != "1":
        pytest.skip("CT_ALLOW_TX=1 is not set (transaction tests submit to the testnet)")


# ---- cncli -------------------------------------------------------------------------
@pytest.fixture(scope="session")
def cncli(network, genesis):
    from cardano_tools import Cncli

    return Cncli(
        env("CT_CNCLI"),
        env("CT_CNCLI_DB"),
        env("CT_BYRON_GENESIS"),
        genesis,
        network=network,
    )


@pytest.fixture(scope="session")
def cncli_node() -> tuple[str, int]:
    """A node-to-node endpoint (host, port) of a node on the same network."""
    return env("CT_CNCLI_HOST"), int(os.environ.get("CT_CNCLI_PORT", "3001"))


@pytest.fixture(scope="session")
def socket_path() -> str:
    return env("CT_NODE_SOCKET")

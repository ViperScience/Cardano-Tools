# Getting started

## Install

```sh
pip install cardano-tools
# or
uv add cardano-tools
```

cardano-tools supports Python 3.10 – 3.13. It drives the Cardano binaries, so
install the ones you need (see [Compatibility](compatibility.md) for tested
versions):

- [cardano-node and cardano-cli](https://github.com/IntersectMBO/cardano-node)
- [cncli](https://github.com/cardano-community/cncli) (leader logs, PoolTool)
- [cardano-wallet](https://github.com/cardano-foundation/cardano-wallet)
  (wallet server)

## Connect to a node

Most commands need a running, synced node and its socket. Create a
{class}`~cardano_tools.NodeCLI` with the path to `cardano-cli`, the node socket,
and a working directory where generated files (keys, certificates,
transactions) are written:

```python
from cardano_tools import NodeCLI

cli = NodeCLI(
    "/usr/local/bin/cardano-cli",
    "/run/cardano/node.socket",
    "/var/lib/cardano-tools",
    network="--testnet-magic 1",  # preprod; "--testnet-magic 2" is preview
)

tip = cli.tip()
print(f"epoch {tip.epoch}, slot {tip.slot}, {tip.sync_progress:.2f}% synced")
```

`network` defaults to `"--mainnet"`. On creation, `NodeCLI` checks the
`cardano-cli` version and logs a warning if it is not the tested one
(`check_version=False` skips this).

## Running the node in Docker

The node can run natively or in the official Docker image. With Docker, two
things matter to cardano-tools:

1. **The socket.** Mount the directory holding `node.socket` on the host, and
   make sure your user can read and write it. The container creates it as root
   by default, and then every query fails with
   `Network.Socket.connect: ... permission denied`.
2. **Files passed to cardano-cli.** `NodeCLI` runs `cardano-cli` on the host,
   so the paths it passes (genesis files, keys, transactions) are host paths;
   nothing needs to be shared with the container except the socket.

For node-to-node connections (cncli `sync`, `ping`, `dump-block`), publish the
port the node listens on: `-p 3001:3001` with the node configured for port
3001. If the published port and the node's port differ, connections are
accepted by Docker and then dropped, which cncli reports as
"error while sending or receiving data through the channel".

## Next steps

- [Queries and keys](guides/node-cli.md)
- [Payments and transactions](guides/payments.md)
- [Stake pool operations](guides/stake-pool.md)
- [Leader schedules](guides/leadership.md)
- [Errors and logging](guides/errors-logging.md)

More scripts are in the repository's
[examples](https://gitlab.com/viperscience/cardano-tools/-/tree/main/examples)
folder.

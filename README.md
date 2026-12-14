# Cardano Tools

A Python library for running and scripting the [Cardano](https://www.cardano.org/)
node tools: `cardano-node`, `cardano-cli`, `cncli` and `cardano-wallet`. Use it
to operate stake pools, automate payments and native assets, and compute leader
schedules.

**Documentation: <https://cardano-tools.readthedocs.io>**

## Installation

```
pip install cardano-tools
```

Cardano Tools supports Python 3.10 – 3.13 and needs the Cardano binaries you
want to drive.

## Compatibility

Each release is tested against the versions in its row.

<!-- compatibility-table-start -->
| cardano-tools | cardano-node | cardano-cli | cncli | cardano-wallet | Python |
|---|---|---|---|---|---|
| 3.2.0 | 11.1.3 | 11.2.3.0 | 6.8.3 ¹ | v2026-10-07 | 3.10 – 3.13 |
| 3.1.0 | 11.1.3 | 11.2.3.0 | 6.8.3 ¹ | v2026-10-07 | 3.10 – 3.13 |
| 3.0.0 | 11.1.3 | 11.2.3.0 | 6.8.3 ¹ | v2026-10-07 | 3.10 – 3.13 |

¹ cncli 6.8.3 `pool-stake` and `snapshot` fail against cardano-node 11.1.3,
and its `sync` cannot start a new preview database. The cncli guide in the
documentation has the workarounds.
<!-- compatibility-table-end -->

Upgrading from 2.x? 3.0 raises on every failure; read the
[upgrade guide](https://cardano-tools.readthedocs.io/en/latest/upgrading.html)
and the [changelog](CHANGELOG.md).

## Quick start

```python
from cardano_tools import NodeCLI, NodeCLIError

cli = NodeCLI(
    "/usr/local/bin/cardano-cli",
    "/run/cardano/node.socket",
    "/var/lib/cardano-tools",  # working directory for generated files
    network="--testnet-magic 1",
)

tip = cli.tip()
print(tip.epoch, tip.slot, tip.sync_progress)

try:
    txid = cli.send_payment(10, to_addr, from_addr, "payment.skey")  # 10 ADA
except NodeCLIError as err:
    print("failed:", err.returncode, err.stderr)
```

Commands run as argument lists (never through a shell), `os.environ` is never
changed, and every failure raises.

The [guides](https://cardano-tools.readthedocs.io) cover queries and keys,
payments, stake pool operations, leader schedules (cardano-cli and cncli),
native assets, cncli, cardano-wallet, and running the node. More scripts are in
[examples](examples).

## Contributing

```
git clone https://gitlab.com/viperscience/cardano-tools.git
cd cardano-tools
uv sync
uv run pytest
```

See [Contributing](https://cardano-tools.readthedocs.io/en/latest/development/contributing.html)
and [Testing](https://cardano-tools.readthedocs.io/en/latest/development/testing.html).
Integration tests run locally against testnet services (never in CI) and are
the gate for every release; see
[Releasing](https://cardano-tools.readthedocs.io/en/latest/development/releasing.html).

## Contributors

This project is developed and maintained by the team at [Viper Science](https://gitlab.com/viperscience).

## Related Projects

The Cardano-Tools library is also used in the official [Viper Science Docker containers](https://gitlab.com/viperscience/docker-containers).

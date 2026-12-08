# cardano-tools

A Python library for running and scripting the Cardano node tools: the node
itself, `cardano-cli`, `cncli` and `cardano-wallet`. It is used to operate stake
pools, automate payments and native assets, and compute leader schedules.

```python
from cardano_tools import NodeCLI

cli = NodeCLI(
    "/usr/local/bin/cardano-cli",
    "/run/cardano/node.socket",
    "/var/lib/cardano-tools",
    network="--testnet-magic 1",
)
print(cli.tip())
```

Every command runs as an argument list (never through a shell), nothing in
`os.environ` is changed, and **every failure raises** an exception.

## Compatibility

```{include} ../README.md
:start-after: <!-- compatibility-table-start -->
:end-before: <!-- compatibility-table-end -->
```

See [Compatibility](compatibility.md) for what each column means and how
versions are chosen.

```{toctree}
:caption: Getting started
:maxdepth: 2

getting-started
compatibility
upgrading
```

```{toctree}
:caption: Guides
:maxdepth: 2

guides/node-cli
guides/payments
guides/stake-pool
guides/leadership
guides/native-assets
guides/cncli
guides/wallet
guides/node
guides/errors-logging
```

```{toctree}
:caption: Reference
:maxdepth: 2

api/index
reference/cli-coverage
changelog
```

```{toctree}
:caption: Development
:maxdepth: 2

development/contributing
development/testing
development/releasing
```

# Running the node

{class}`~cardano_tools.CardanoNode` starts and stops a `cardano-node run`
process, for scripts that manage their own node (tests, restarts, upgrades).

```python
from cardano_tools import CardanoNode

node = CardanoNode(
    "/usr/local/bin/cardano-node",
    topology="topology.json",
    database_path="db",
    socket_path="db/node.socket",
    config="config.json",
    port=3001,
    # host_addr="0.0.0.0",
    show_output=True,          # print the node's output (default: discarded)
)
node.start()                   # relay mode
...
exit_code = node.stop()        # SIGINT, then waits for the process to exit
```

`stop()` sends `SIGINT`, which lets the node close its database cleanly so the
next start is fast. It returns the exit code (`None` if the node was never
started); `stop(timeout=60)` limits the wait.

## Block producer

```python
node = CardanoNode(
    "/usr/local/bin/cardano-node",
    topology="topology.json",
    database_path="db",
    socket_path="db/node.socket",
    config="config.json",
    kes_key="POOL_kes.skey",
    vrf_key="POOL_vrf.skey",
    cert="POOL.cert",
)
node.start("pool")
```

`start("pool")` raises {class}`~cardano_tools.CardanoNodeError` if any of the
three files is missing, and `start()` raises if the node is already running.
`node.command("pool")` returns the argument list without starting anything.

See the [cardano-node repository](https://github.com/IntersectMBO/cardano-node)
for the configuration and topology files of each network.

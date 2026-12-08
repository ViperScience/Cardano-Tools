# Errors and logging

## Exceptions

Every failure raises; nothing returns empty output to signal an error.

| Exception | Raised by | Useful attributes |
|---|---|---|
| {class}`~cardano_tools.NodeCLIError` | `NodeCLI`: non-zero exit, missing binary (`returncode` 127), timeout (`-1`), unparseable output, insufficient funds | `returncode`, `stderr`, `cli_args` |
| {class}`~cardano_tools.LeadershipScheduleNotReady` | `NodeCLI.leadership_schedule("next")` too early in the epoch | as `NodeCLIError` (subclass) |
| {class}`~cardano_tools.CncliError` | `Cncli`: non-zero exit, cncli's JSON errors, crashes (negative `returncode` = signal), timeouts | `returncode`, `error_message`, `stderr`, `cli_args` |
| {class}`~cardano_tools.CncliDbNotSynced` | `Cncli`: the database is behind the tip | as `CncliError` (subclass) |
| {class}`~cardano_tools.WalletError` | `WalletHTTP`, `WalletCLI`: HTTP errors, connection errors, timeouts | `status_code`, `code` |
| {class}`~cardano_tools.CardanoNodeError` | `CardanoNode` | |
| `ValueError` | invalid arguments, checked before running anything (pool IDs, networks, asset names, ...) | |

The message includes the first line of the tool's error output, so logs are
useful without the full `stderr`:

```text
cardano-cli exited with code 1: Command failed: transaction submit Error: ...
```

```python
from cardano_tools import NodeCLIError

try:
    txid = cli.send_payment(10, to_addr, from_addr, "payment.skey")
except NodeCLIError as err:
    log.error("payment failed (exit %s): %s", err.returncode, err.stderr)
    raise
```

No exception message contains key material: keys are passed by path, or on
standard input with `vrf_skey_text=`, and wallet passphrases never appear in
messages or logs.

## Logging

Each module logs to its own logger (`cardano_tools.cli_tools`,
`cardano_tools.cncli_tools`, `cardano_tools.wallet_tools`,
`cardano_tools.node_tools`). At `DEBUG` they log every command line and exit
code:

```python
import logging

logging.basicConfig(level=logging.INFO)
logging.getLogger("cardano_tools").setLevel(logging.DEBUG)
```

Warnings are logged for an untested `cardano-cli` or `cncli` version and for a
node that is not fully synced when a transaction is built.

# Testing

## Unit tests

```sh
uv run pytest --cov=cardano_tools --cov-report=term-missing
```

The unit tests need no node. They run against a fake `cardano-cli`
(`tests/fixtures/bin/fake_cardano_cli.py`) that replays recorded output by
matching argument lists, and logs every call (arguments, socket, standard
input) so tests can check exactly what was run. The same fake stands in for
cncli. The fake lives in a directory with a space in its name, so every test
also checks that paths are passed as single arguments.

### Fixtures

`tests/fixtures/cli` and `tests/fixtures/cncli` hold real output (stdout,
stderr, exit code) captured from the tested versions in the
[compatibility table](../compatibility.md). The few synthetic fixtures are
marked as such in `tests/fixtures/cli/README.md` and in the tests that use
them.

`scripts/capture-fixtures.sh` regenerates the cardano-cli fixtures from a real
CLI and a testnet node (it refuses mainnet). The integration token test writes
a real multi-asset UTxO capture when run with `CT_CAPTURE_FIXTURES=1`.

## Integration tests

Integration tests run the real binaries against synced **testnet** services.
They live in `tests/integration`, are marked `integration`, and are never run
in CI. Run them with:

```sh
scripts/integration-test.sh            # all
scripts/integration-test.sh -k wallet  # a subset (pytest arguments pass through)
```

The script prints the binary versions against `tests/integration/VERSIONS`,
refuses to run on mainnet, and writes JUnit XML to
`reports/integration.xml`.

Configuration comes from environment variables, or from a `.env` file at the
repository root (gitignored; copy `.env.example`). Variables set in the
environment win over `.env`. Put paths in it, never key contents. Tests whose
variables are missing are skipped with the reason.

| Variable | Used for |
|---|---|
| `CT_CARDANO_CLI`, `CT_NODE_SOCKET` | **required**: cardano-cli and the node socket |
| `CT_CARDANO_NODE` | version report |
| `CT_NETWORK` | `--testnet-magic 1` (preprod, default) or `--testnet-magic 2` (preview) |
| `CT_SHELLEY_GENESIS`, `CT_BYRON_GENESIS` | the network's genesis files |
| `CT_POOL_ID`, `CT_VRF_SKEY`, `CT_VRF_VKEY_HASH` | leader schedules, VRF signing |
| `CT_TEST_PAYMENT_ADDR`, `CT_TEST_PAYMENT_SKEY` | a funded testnet address |
| `CT_ALLOW_TX=1` | allow tests that submit transactions (spends test ADA) |
| `CT_CNCLI`, `CT_CNCLI_DB`, `CT_CNCLI_HOST`, `CT_CNCLI_PORT` | cncli, its (synced) database, and a node-to-node endpoint |
| `CT_WALLET_URL`, `CT_WALLET_PORT`, `CT_CARDANO_WALLET` | the cardano-wallet server and binary |
| `CT_WALLET_PHRASE_1`, `CT_WALLET_PHRASE_2`, `CT_WALLET_PASSPHRASE` | the public test wallets |
| `CT_CAPTURE_FIXTURES=1` | write real captures from the token test |
| `CT_PYTHON` | Python version to run with (default 3.13) |

What the suites cover:

- `test_node.py`: queries, offline key/address/pool commands, leader schedules
  (file and standard-input keys), errors, a payment to self.
- `test_tokens.py`: mint with a throwaway policy, send to self, send to the
  test wallet and back, burn.
- `test_wallet.py`: `WalletHTTP` and `WalletCLI` against the server and binary:
  lookups, errors, minimum coins (checked against cardano-cli), fee estimates,
  payments, batches, vote and stake delegation, interactive wallet creation.
- `test_cncli.py`: ping, sync status, nonce, leader logs (checked against
  cardano-cli), `validate` + `dump_block`, VRF sign/verify. The database is
  only read: run `cncli sync` yourself, the tests skip until it is at the tip.

### Test wallets

`CT_WALLET_PHRASE_1` and `CT_WALLET_PHRASE_2` are recovery phrases that were
committed to the repository's history in 2.x. They are public: use them only
as test wallets on testnets. The tests restore wallet 1 ("cardano-tools test
1") from the chain tip, fund it from `CT_TEST_PAYMENT_ADDR` when it holds less
than 20 ADA, and send ADA back. Wallet 2 is created and deleted through the
command line.

# Cardano Tools
A python module for interacting with the [Cardano](https://www.cardano.org/) 
blockchain.

## Installation

You can install Cardano Tools from PyPI:

```
pip install cardano-tools
```

Cardano Tools supports Python 3.10 – 3.13.

### Compatibility

Each cardano-tools release is tested against the versions in its row. Other
versions may work, but are not tested.

| cardano-tools | cardano-node | cardano-cli | cncli | cardano-wallet | Python |
|---|---|---|---|---|---|
| 3.0.0 | 11.1.3 | 11.2.3.0 | 6.8.3 ¹ | v2026-10-07 (API) | 3.10 – 3.13 |

¹ cncli 6.8.3 `pool-stake` and `snapshot` fail against cardano-node 11.1.3,
and its `sync` cannot start a new preview database; see [cncli](#cncli).

`NodeCLI` and `Cncli` log a warning when they find a different cardano-cli or
cncli version (`check_version=False` skips the check).

When a release moves to new versions, add a row at the top of this table and
update, in the same change: `LATEST_SUPPORTED_NODE_VERSION` /
`LATEST_SUPPORTED_CLI_VERSION` (`cardano_tools/cli_tools.py`),
`LATEST_SUPPORTED_CNCLI_VERSION` (`cardano_tools/cncli_tools.py`),
`tests/integration/VERSIONS`, the fixtures (`scripts/capture-fixtures.sh`), and
the "Tested versions" table in `CHANGELOG.md`. Upgrading from 2.x? Read the
[changelog](CHANGELOG.md): 3.0 raises on every failure.

## Usage

The library provides objects for interfacing with different parts of the Cardano ecosystem: the node, the node CLI, and the wallet server. The basic usage is outlined below. For more help see the [example scripts](https://gitlab.com/viperscience/cardano-tools/-/tree/main/examples) and browse through the code.

The cardano-node and cardano-wallet applications can be run natively, by installing them on your local machine, or via Docker. 

### Native Cardano Binaries

To run the Cardano node and wallet binaries on your local machine, follow the installation instructions in the respective GitHub README: [cardano-node](https://github.com/IntersectMBO/cardano-node), [cardano-wallet](https://github.com/cardano-foundation/cardano-wallet).

### Docker Cardano Binaries

To avoid building and installing the Cardano node and wallet binaries on your local machine, IOG provides prebuilt Docker containers with a corresponding Docker [Compose](https://github.com/cardano-foundation/cardano-wallet/blob/master/run/docker-compose.yml) file. Download this file somewhere on your local machine.

**NOTE**: Some cardano-cli commands require files to be provided. This poses a problem, as Cardano Tools runs from the local filesystem and the CLI runs within Docker. In order to share files between the two environments, we must setup a bind volume in the cardano-node docker container, which will link a local directory to a directory within the docker container. To do this, we must edit the docker-compose.yml file. The cardano-node section will look like this:

```
services:
  cardano-node:
    image: <image_name>
    environment:
      NETWORK:
    volumes:
      - node-${NETWORK}-db:/data
      - node-ipc:/ipc
    restart: on-failure
    ...
```

Setup a bind volume in this container by adding the following lines below the `node-ipc` definition:
```
      - type: bind
        source: ${CARDANO_TOOLS_PATH}/config
        target: /config
```

Now set the CARDANO_TOOLS_PATH environment variable to the location where Cardano Tools in installed, e.g.:

`export CARDANO_TOOLS_PATH=${HOME}/cardano-tools`

Finally run the applications via docker compose: 

`NETWORK=preview docker compose up -d`

This will start up the Cardano node and wallet applications and connect to the specified network (mainnet, preview, preprod)

### The Cardano-Node

A cardano-node may be started in passive mode from a Python script using the code:

    node = CardanoNode(
        binary="/usr/local/bin/cardano-node",
        topology=base_path / "mainnet-topology.json",
        database=base_path / "db",
        socket=base_path / "db" / "node.socket",
        config=base_path / "mainnet-config.json",
        show_output=True,  # Optionally print node output to the terminal.
    )
    node.start()

To run the node as a block producer, supply the additional parameters to the `CardanoNode` object constructor before starting.

    node = CardanoNode(
        binary="/usr/local/bin/cardano-node",
        topology="mainnet-topology.json",
        database="db",
        socket="node.socket",
        config="mainnet-config.json",
        kes_key="pool_kes.skey",
        vrf_key="pool_vrf.skey",
        cert="pool.cert",
        port=3002,  # defaults to 3001
    )
    node.start()

A running node may then be later stopped by calling `node.stop()` which sends the `SIGINT` signal to the node process. This allows the node to shutdown gracefully by closing the database files and results in faster startup times during the next run. This feature may be useful for using Python to automate node restarts.

See the [official cardano-node GitHub repository](https://github.com/IntersectMBO/cardano-node) for details on the necessary arguments and files needed for operating the node as well as how to install the binary.

### The Cardano-Node CLI
The `NodeCLI` object wraps `cardano-cli`. Simple queries return Python values, and common multi-step tasks (payments, pool registration, minting) are single method calls.

```python
from cardano_tools import NodeCLI, NodeCLIError

cli = NodeCLI(
    "/usr/local/bin/cardano-cli",
    "/run/cardano/node.socket",
    "/var/lib/cardano-tools",  # working directory for generated files
    network="--testnet-magic 1",  # default "--mainnet"; a list also works
    # check_version=True, ttl_buffer=1000, era="latest", timeout=60
)

tip = cli.tip()  # Tip(slot, epoch, era, block, hash, sync_progress, ...)
print(tip.epoch, tip.slot, tip.sync_progress)
```

Commands run as argument lists, never through a shell. The node socket goes
into each child process's environment (`os.environ` is never changed), so
several `NodeCLI` objects and threads can be used at once.

**Every failure raises.** A non-zero cardano-cli exit, a missing binary or a
timeout raises `NodeCLIError`, which carries `.returncode`, `.stderr` and
`.cli_args`:

```python
try:
    utxos = cli.get_utxos(addr)
except NodeCLIError as err:
    log.error("query failed (%s): %s", err.returncode, err.stderr)
```

#### Leadership schedule

```python
from cardano_tools import LeadershipScheduleNotReady

slots = cli.leadership_schedule(
    "/etc/cardano/shelley-genesis.json",
    "pool1...",  # bech32 or 56-char hex; validated first
    "current",  # or "next"
    vrf_skey_file="/keys/vrf.skey",
)
for s in slots:  # sorted LeaderSlot(slot, time) in UTC
    print(s.slot, s.time.isoformat())

try:
    nxt = cli.leadership_schedule(genesis, pool_id, "next", vrf_skey_text=vrf_json)
except LeadershipScheduleNotReady:
    pass  # retry later in the epoch
```

An empty list means zero blocks and is only returned when cardano-cli succeeds.
`vrf_skey_text` passes the key envelope on stdin (`/dev/stdin`), so the
plaintext key never touches the disk, the command line or the logs. The query
takes minutes and has no timeout. For `"next"`, cardano-cli can only compute
the schedule late in the epoch (about the last 30%); before that you get
`LeadershipScheduleNotReady`.

#### Managing Wallets
Many common tasks like checking balances and sending ADA are provided.

    # Get and print the balance (lovelace) of an address
    addr = (working_dir / "mywallet.addr").read_text().strip()
    print(cli.query_balance(addr))

    # Get and display all the UTxOs currently at an address. Each is a dict with
    # "TxHash", "TxIx", "Lovelace" and one "<policy>.<name>" key per native asset.
    print(json.dumps(cli.get_utxos(addr), indent=4, sort_keys=True))

    # Send ADA
    key_file = "/home/lovelace/cardano-node/owner.skey"
    to_addr = "addr_test1qpzft..."
    from_addr = "addr_test1qrjpd..."
    amt_ada = 10
    txid = cli.send_payment(amt_ada, to_addr, from_addr, key_file)

#### Stake Pool Management
The Cardano-Tools library provides tools to help Cardano Stake-Pool Operators (SPOs) setup and maintain pools.

    # Generate a new set of pool keys.
    pool_id = cli.create_block_producing_keys(
        "/home/lovelace/cardano-node/mainnet-shelley-genesis.json",
        pool_name="TESTS"
    )

Remember to keep your cold keys in a secure, off-line, location!

    # Stakepool registration inputs
    pledges = {
        "owner1": 110_000,
        "owner2": 340_000,
    } # ADA
    pmt_addr = "addr1..."
    args = {
        "pool_name": "TESTS",
        "pool_pledge": sum(pledges.values())*1_000_000,
        "pool_cost": 340*1_000_000,
        "pool_margin": 1.0,
        "pool_cold_vkey":   "keys/TESTS_cold.vkey",
        "pool_vrf_key":     "keys/TESTS_vrf.vkey",
        "pool_reward_vkey": "owner1_pledge_stake.vkey",
        "owner_stake_vkeys": [
            "owner1_pledge_stake.vkey",
            "owner2_pledge_stake.vkey",
        ],
        "pool_relays": [
            {
                "port": "3001",
                "host": "myrelay.testspool.io",
                "host-type": "single"
            }
        ],
        "pool_metadata_url": "https://testspool.io/files/TESTS_metadata.json",
        "folder": working_dir
    }

    # Signatures required (must be present during signing).
    witness_files = [
        working_dir / "cold_witness.json",
        working_dir / "fees_witness.json",
        working_dir / "owner1_witness.json",
        working_dir / "owner2_witness.json",
    ]

    # Create the stake pool registration certificate and the transaction to be 
    # signed.
    raw_tx = cli.build_raw_transaction(
        pool_addr, 
        witness_count=len(witness_files),
        certs=[
            cli.generate_stake_pool_cert(**args)
        ]
    )

After the registration transaction is successfully signed by all the required keys (hardware wallets and cold keys), collect the witness files and then sign and send the stake pool registration transaction. 

    # Apply witness signatures
    signed_tx = cli.witness_transaction(raw_tx, witness_files)

    # Send the transaction
    cli.submit_transaction(signed_tx)

#### Minting and Burning Non-Fungible Tokens (NFTs)

The first step in minting an NFT, other than the art work 😉, is to create a policy ID. 

    # Get hashes of the verification keys from the signing keys.
    vkey_hash = cli.get_key_hash("./payment.vkey")

    # Time until policy ID closes
    genesis = "/home/lovelace/cardano-node/mainnet-shelley-genesis.json"
    slots_till_close = cli.days2slots(365, genesis)  # 1 yr
    closing_slot = cli.get_tip() + slots_till_close

    # Create the minting script
    multi_script = cli.build_multisignature_scripts(
        "policyid-name-multisig",
        [vkey_hash],  # Supports multiple signing keys
        "all",
        end_slot=closing_slot,
    )

    # Generate the policy ID
    policy_id = cli.generate_policy(multi_script)

Next, we must create the asset metadata and then store it in a JSON file.
This is not specific to the Cardano-Tools library.

    metadata = {
        "721": {
            policy_id: policy_id,
            "version": "1.0"
            "COOL_NFT_00": {
                "image": "ipfs://...",
                ...
            }
        }
    }

    with open("my_nft_metadata.json", 'w') as outfile:
        json.dump(metadata, outfile, indent=4)

Then all we have to do is simply build and send the minting transaction.

    # Address that will own the NFT when it is minted. 
    addr = "addr1..."

    # You can mint more than one NFT at a time but we will do just one here.
    asset_names = ["COOL_NFT_00",]

    # Since we are minting NFTs and not FTs, set the amounts to 1.
    asset_amounts = [1 for i in asset_names]

    # Build the minting transaction
    tx_file = cli.build_mint_transaction(
        policy_id,
        asset_names, 
        asset_amounts,
        addr,
        n_wit := 1,  # Number of signing keys in multi-sig script
        tx_metadata="my_nft_metadata.json",
        minting_script="policyid-name-multisig.json",
        ada=3  # Optionally specify some ADA to exist in the UTxO with the NFT
    )

    # Sign the transaction
    skey = "payment.skey"
    signed_tx = cli.sign_transaction(tx_file, [skey,])

    # Send the transaction
    cli.submit_transaction(signed_tx)

If you need to burn an NFT, the process is similar.

    tx_file = cli.build_burn_transaction(
        policy_id, 
        asset_names, 
        asset_amounts,
        addr, 
        n_wit := 1,
        minting_script="policyid-name-multisig.json",
    )

Sending an NFT is also covered.


    # Address that currently owns the UTxOs 
    from_addr = open("payment.addr", 'r').read().strip()

    # Address to receive the token
    to_addr = "addr1..."

    # Asset name to send
    asset_name = "COOL_NFT_00"

    # Build the sending transaction
    tx_file = cli.build_send_tx(
        to_addr,
        from_addr,
        quantity := 1,
        policy_id,
        asset_name=asset_name,
    )

    # Sign the transaction
    skey1 = "payment.skey"
    signed_tx = cli.sign_transaction(tx_file, [skey1])

    # Send the transaction
    txid = cli.submit_transaction(signed_tx)

### cncli

`Cncli` wraps [cncli](https://github.com/cardano-community/cncli): sync, ping,
status, nonce, leaderlog, validate, pool-stake, snapshot, dump-block, and the
PoolTool commands (challenge/sign/verify, sendslots, sendtip). Every failure
raises `CncliError`; a database behind the tip raises its subclass
`CncliDbNotSynced`.

```python
from cardano_tools import Cncli

cncli = Cncli(
    "/usr/local/bin/cncli",
    "/var/lib/cncli/cncli.db",
    "/etc/cardano/byron-genesis.json",
    "/etc/cardano/shelley-genesis.json",
    network="--testnet-magic 1",
)
cncli.sync("127.0.0.1", 3001)  # returns at the tip; start_sync() keeps following

# The stake comes from `cncli pool-stake` (the snapshot matching the ledger set).
log = cncli.leaderlog(
    "pool1...",
    ledger_set="next",
    socket_path="/run/cardano/node.socket",
    vrf_skey_file="/keys/vrf.skey",
)
for s in log.assigned_slots:  # sorted AssignedSlot(no, slot, slot_in_epoch, time)
    print(s.slot, s.time.isoformat())

# Debugging: the block that follows a point, with its header parsed.
block = cncli.dump_block(slot, block_hash, "127.0.0.1", 3001)
print(block.block_number, block.slot, block.hash, len(block.cbor))
```

Notes:

- Pool IDs may be bech32 or hex (cncli needs hex; the wrapper converts).
- `vrf_skey_text=` (leaderlog, sign) passes the key on stdin, never in argv or
  a file.
- Leader-log times are in UTC by default (cncli's own default is
  America/Los_Angeles); pass `tz=` to change.
- The `--shelley-genesis-hash` for `sync` is computed from the Shelley genesis
  file.
- cncli 6.8.3 crashes resolving remote host names, so the wrapper resolves them
  in Python first (`resolve=False` turns this off).

Known problems with the released cncli 6.8.3 and cardano-node 11.1.3:

- `pool-stake` and `snapshot` fail ("Unexpected array length: expected 3, got
  2"). cncli's main branch fixed `pool-stake` (commit `ba38163`, not yet
  released); `snapshot` is still affected there. Until a release, pass the
  stake to `leaderlog` from cardano-cli instead:

  ```python
  pool_stake, active_stake = node.stake_snapshot("pool1...").for_ledger_set("next")
  log = cncli.leaderlog("pool1...", pool_stake, active_stake, "next", vrf_skey_file="/keys/vrf.skey")
  ```

- Syncing **preview** from genesis into a new database failed in our tests
  ("First block number must be positive").

### The Cardano Wallet
The Cardano-Tools library contains an interface to the [Cardano wallet back end](https://github.com/cardano-foundation/cardano-wallet), which may be accessed via either the CLI or through HTTP requests.

All wallet methods raise `WalletError` (with `.status_code` and the wallet's
error `.code`) on failure. HTTP requests time out after 30 s by default
(`WalletHTTP(..., timeout=...)`).

#### CLI

    cw_cli = WalletCLI(
        path_to_cli="/usr/local/bin/cardano-wallet"
    )

    logging.basicConfig(level=logging.DEBUG)

    # Find the wallet
    wallet = cw_cli.get_wallet_by_name("ADDER_Rewards")
  
    # Print the balance (ADA)
    print(int(wallet["balance"]["total"]["quantity"])/1_000_000)

    # Use the built-in method
    print(cw_cli.get_wallet_balance(wallet["id"]))

#### HTTP Server

    cw_http = WalletHTTP(
        wallet_server="http://127.0.0.1",
        wallet_server_port=8090
    )

    ada_amt = 100.5
    rx_address = "addr1...."

    wallet = cw_http.get_wallet_by_name("ExampleWallet")

    # Get the passphrase from an env variable. DO NOT store in script.
    # Example ZSH shell command to save the password in a local variable
    # without it being stored in the command history:
    #
    #     $ read "?Enter password: " WALLET_PASS
    #     $ export WALLET_PASS
    #
    passphrase = os.getenv('WALLET_PASS')

    cw_http.send_ada(
        wallet.get("id"),
        rx_address,
        ada_amt,
        passphrase,
        wait=True
    )

## Logging

The modules include detailed logging for debugging. To enable most log messages, import the logging module and include the following at the beginning of your scripts.

    logging.basicConfig(level=logging.DEBUG)

The [example scripts](https://gitlab.com/viperscience/cardano-tools/-/tree/main/examples) illustrate how to enable logging.

## Contributing

This repository uses [uv](https://docs.astral.sh/uv/) for environments, dependencies and builds, and [ruff](https://docs.astral.sh/ruff/) for linting and formatting. To get started, clone the repository and install the dependencies.

    git clone https://gitlab.com/viperscience/cardano-tools.git
    cd cardano-tools
    uv sync

Run the unit tests (they use a fake `cardano-cli`, no node required):

    uv run pytest --cov=cardano_tools --cov-report term-missing

Unit tests replay real cardano-cli output stored in `tests/fixtures/cli`.
`scripts/capture-fixtures.sh` regenerates those fixtures from a real CLI and a
testnet node.

Integration tests use the installed binaries and a synced **testnet** node.
They are not run in CI, and the script refuses to run against mainnet:

    CT_CARDANO_CLI=~/.local/bin/cardano-cli \
    CT_CARDANO_NODE=~/.local/bin/cardano-node \
    CT_NODE_SOCKET=/path/to/preprod/node.socket \
    CT_SHELLEY_GENESIS=/path/to/preprod/shelley-genesis.json \
    CT_POOL_ID=pool1... CT_VRF_SKEY=/path/to/vrf.skey \
    CT_TEST_PAYMENT_ADDR=addr_test1... CT_TEST_PAYMENT_SKEY=/path/to/payment.skey \
    CT_ALLOW_TX=1 \
    scripts/integration-test.sh

Or copy `.env.example` to `.env` (gitignored), fill it in and run
`scripts/integration-test.sh`; variables already set in the environment win.
Put paths there, never key contents.

Only `CT_CARDANO_CLI` and `CT_NODE_SOCKET` are required. Tests whose variables
are unset are skipped, `CT_NETWORK` defaults to preprod (`--testnet-magic 1`;
use `--testnet-magic 2` for preview, with that network's Shelley genesis),
and results are written to `reports/integration.xml`.

Releases: bump the version in `pyproject.toml`, update `CHANGELOG.md`, then push
a `vX.Y.Z` tag. CI builds the package and publishes it to PyPI with trusted
publishing.

Lint, format and build:

    uv run ruff check
    uv run ruff format
    uv build

## Contributors

This project is developed and maintained by the team at [Viper Science](https://gitlab.com/viperscience).

## Related Projects

The Cardano-Tools library is also used in the official [Viper Science Docker containers](https://gitlab.com/viperscience/docker-containers).

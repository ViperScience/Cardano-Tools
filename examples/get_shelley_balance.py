from pathlib import Path

from cardano_tools import NodeCLI

# Test Inputs
path_to_cli = "/home/cardano/.cabal/bin/cardano-cli"
path_to_socket = "/home/cardano/relay-node/db/node.socket"
working_dir = Path("/home/cardano/.cardano-tools/")

cli = NodeCLI(path_to_cli, path_to_socket, working_dir)

# Get the addresses
addr = (working_dir / "mywallet.addr").read_text().strip()

# Get and print the balances
print(cli.query_balance(addr))

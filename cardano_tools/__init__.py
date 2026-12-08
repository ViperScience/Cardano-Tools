from importlib.metadata import PackageNotFoundError, version

from . import utils
from .cli_tools import (
    LATEST_SUPPORTED_CLI_VERSION,
    LATEST_SUPPORTED_NODE_VERSION,
    CliResult,
    LeadershipScheduleNotReady,
    LeaderSlot,
    NodeCLI,
    NodeCLIError,
    StakeSnapshot,
    Tip,
)
from .cncli_tools import (
    LATEST_SUPPORTED_CNCLI_VERSION,
    AssignedSlot,
    Cncli,
    CncliDbNotSynced,
    CncliError,
    LeaderLog,
    PingResult,
)
from .node_tools import CardanoNode, CardanoNodeError
from .wallet_tools import WalletCLI, WalletError, WalletHTTP

try:
    __version__ = version("cardano-tools")
except PackageNotFoundError:  # pragma: no cover - running from a source tree
    __version__ = "0.0.0"

__all__ = [
    "LATEST_SUPPORTED_CLI_VERSION",
    "LATEST_SUPPORTED_CNCLI_VERSION",
    "LATEST_SUPPORTED_NODE_VERSION",
    "AssignedSlot",
    "CardanoNode",
    "CardanoNodeError",
    "CliResult",
    "Cncli",
    "CncliDbNotSynced",
    "CncliError",
    "LeaderLog",
    "LeaderSlot",
    "LeadershipScheduleNotReady",
    "NodeCLI",
    "NodeCLIError",
    "PingResult",
    "StakeSnapshot",
    "Tip",
    "WalletCLI",
    "WalletError",
    "WalletHTTP",
    "utils",
]

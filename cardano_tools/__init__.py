from importlib.metadata import PackageNotFoundError, version

from . import utils
from .cli_tools import (
    LATEST_SUPPORTED_CLI_VERSION,
    LATEST_SUPPORTED_NODE_VERSION,
    CliResult,
    KesPeriodInfo,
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
    Block,
    Cncli,
    CncliDbNotSynced,
    CncliError,
    LeaderLog,
    PingResult,
    PoolStakes,
    ValidatedBlock,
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
    "Block",
    "CardanoNode",
    "CardanoNodeError",
    "CliResult",
    "Cncli",
    "CncliDbNotSynced",
    "CncliError",
    "KesPeriodInfo",
    "LeaderLog",
    "LeaderSlot",
    "LeadershipScheduleNotReady",
    "NodeCLI",
    "NodeCLIError",
    "PingResult",
    "PoolStakes",
    "StakeSnapshot",
    "Tip",
    "ValidatedBlock",
    "WalletCLI",
    "WalletError",
    "WalletHTTP",
    "utils",
]

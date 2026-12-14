"""Wrapper around ``cardano-cli``.

Every command is executed as an argument list (never through a shell), with the
node socket passed in the child's environment only, and every non-zero exit of
``cardano-cli`` raises :class:`NodeCLIError`.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shlex
import subprocess
import warnings
from collections import namedtuple
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import EllipsisType
from typing import Any, Literal

from . import utils

PathLike = str | os.PathLike[str]

#: The cardano-node release this package is tested against.
LATEST_SUPPORTED_NODE_VERSION = "11.1.3"
#: The cardano-cli version shipped with :data:`LATEST_SUPPORTED_NODE_VERSION`.
LATEST_SUPPORTED_CLI_VERSION = "11.2.3.0"
#: Era command group used for era-based commands (``cardano-cli <era> ...``).
DEFAULT_ERA = "latest"
#: Default subprocess timeout in seconds.
DEFAULT_TIMEOUT = 60.0

#: Lovelace written into draft transactions where the final amount is not known
#: yet: the smallest value with the largest (9-byte) CBOR encoding, so a draft is
#: never smaller than the final transaction and its fee is never too low.
_DRAFT_LOVELACE = 2**32

_HEX56 = re.compile(r"[0-9a-f]{56}")
_TXID = re.compile(r"[0-9a-f]{64}")

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Results and errors
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class CliResult:
    """The outcome of one ``cardano-cli`` invocation."""

    args: list[str]
    returncode: int
    stdout: str
    stderr: str


class NodeCLIError(Exception):
    """``cardano-cli`` failed, or an operation could not be completed.

    For CLI failures ``returncode`` and ``stderr`` are set and ``cli_args`` holds
    the argument list (which never contains key material). Errors raised by the
    package itself (for example insufficient funds) carry only a message and
    have ``returncode`` set to ``None``.
    """

    def __init__(
        self, args: Sequence[str] | str, returncode: int | None = None, stderr: str = ""
    ) -> None:
        if isinstance(args, str):
            message = args
            self.cli_args: list[str] = []
        else:
            self.cli_args = list(args)
            message = f"cardano-cli exited with code {returncode}"
            summary = _stderr_summary(stderr)
            if summary:
                message += f": {summary}"
        self.returncode = returncode
        self.stderr = stderr
        super().__init__(message)


class LeadershipScheduleNotReady(NodeCLIError):
    """The next epoch's leadership schedule cannot be computed yet.

    ``query leadership-schedule --next`` fails until the node's ledger tip is
    within the forecast horizon of the next epoch (in practice, until roughly
    the last 30% of the current epoch). Retry later.
    """


def _stderr_summary(stderr: str) -> str:
    """First non-empty stderr line, plus the ``Error:`` line if it is a later one."""
    lines = [ln.strip() for ln in stderr.splitlines() if ln.strip()]
    if not lines:
        return ""
    summary = lines[0]
    error_line = next((ln for ln in lines[1:] if ln.startswith("Error:")), None)
    if error_line:
        summary += " " + (error_line[:1000] + "..." if len(error_line) > 1000 else error_line)
    return summary


# Stable markers in the stderr of ``query leadership-schedule --next`` when it is
# asked too early in the epoch (captured from cardano-cli 11.2.3.0, see
# tests/fixtures/cli/leadership_schedule_next_not_ready.stderr).
_NOT_READY_MARKERS = ("PastHorizon",)


# --------------------------------------------------------------------------- #
# Typed results
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Tip:
    """The node's current tip (``cardano-cli query tip``)."""

    slot: int
    epoch: int
    era: str
    block: int
    hash: str
    sync_progress: float  # 0..100
    slot_in_epoch: int | None
    slots_to_epoch_end: int | None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Tip:
        def opt_int(key: str) -> int | None:
            return int(data[key]) if data.get(key) is not None else None

        return cls(
            slot=int(data["slot"]),
            epoch=int(data["epoch"]),
            era=str(data["era"]),
            block=int(data["block"]),
            hash=str(data["hash"]),
            sync_progress=float(data["syncProgress"]),
            slot_in_epoch=opt_int("slotInEpoch"),
            slots_to_epoch_end=opt_int("slotsToEpochEnd"),
        )


@dataclass(frozen=True)
class LeaderSlot:
    """A slot in which the pool is elected to forge a block."""

    slot: int
    time: datetime  # timezone-aware UTC


@dataclass(frozen=True)
class StakeSnapshot:
    """One pool's stake and the total active stake in the three ledger snapshots (lovelace).

    ``mark`` is taken at the end of the last epoch and used for the next epoch's
    leader schedule, ``set`` for the current epoch's, ``go`` for the previous one's.
    """

    pool_id: str  # hex
    pool_mark: int
    pool_set: int
    pool_go: int
    total_mark: int
    total_set: int
    total_go: int

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> StakeSnapshot:
        pools = data["pools"]
        if len(pools) != 1:
            raise ValueError(f"Expected one pool in the stake snapshot, got {len(pools)}")
        ((pool_id, pool),) = pools.items()
        total = data["total"]
        return cls(
            pool_id=pool_id,
            pool_mark=int(pool["stakeMark"]),
            pool_set=int(pool["stakeSet"]),
            pool_go=int(pool["stakeGo"]),
            total_mark=int(total["stakeMark"]),
            total_set=int(total["stakeSet"]),
            total_go=int(total["stakeGo"]),
        )

    def for_ledger_set(self, ledger_set: str) -> tuple[int, int]:
        """(pool stake, total active stake) for ``"prev"``, ``"current"`` or ``"next"``."""
        if ledger_set == "current":
            return self.pool_set, self.total_set
        if ledger_set == "next":
            return self.pool_mark, self.total_mark
        if ledger_set == "prev":
            return self.pool_go, self.total_go
        raise ValueError(f"ledger_set must be 'prev', 'current' or 'next', not {ledger_set!r}")


def pool_id_to_hex(pool_id: str) -> str:
    """Return the 56-char hex form of a hex or bech32 (``pool1...``) pool ID."""
    validate_pool_id(pool_id)
    if _HEX56.fullmatch(pool_id):
        return pool_id
    _, data = utils.bech32_decode(pool_id)
    return bytes(data).hex()


def _parse_utc(text: str) -> datetime:
    # Python 3.10's fromisoformat does not accept a trailing "Z".
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def validate_pool_id(pool_id: str) -> str:
    """Return ``pool_id`` if it is 56 lowercase hex chars or a valid bech32 ``pool1...``.

    Raises
    ------
    ValueError
        If the pool ID is in neither format.
    """
    if not isinstance(pool_id, str):
        raise ValueError(f"Invalid pool ID: {pool_id!r}")
    if _HEX56.fullmatch(pool_id):
        return pool_id
    if pool_id.startswith("pool1"):
        hrp, data = utils.bech32_decode(pool_id)
        if hrp == "pool" and data is not None and len(data) == 28:
            return pool_id
    raise ValueError(f"Invalid pool ID: {pool_id!r} (expected 56 hex chars or bech32 pool1...)")


def _normalize_network(network: str | Sequence[str]) -> list[str]:
    parts = network.split() if isinstance(network, str) else [str(p) for p in network]
    if parts == ["--mainnet"]:
        return parts
    if len(parts) == 2 and parts[0] == "--testnet-magic" and parts[1].isdigit():
        return parts
    raise ValueError(
        f"Invalid network {network!r}: use '--mainnet' or '--testnet-magic <N>' "
        "(as a string or a list)."
    )


def _ada_to_lovelace(ada: float | int | str | Decimal) -> int:
    return int(Decimal(str(ada)) * 1_000_000)


def _hex_name(name: str | None) -> str:
    return (name or "").encode("utf-8").hex()


def _value_str(lovelace: int, tokens: dict[str, int] | None = None) -> str:
    """Build a CLI multi-asset value: ``"<lovelace> + <n> <policy>.<name> + ..."``."""
    value = str(int(lovelace))
    for asset, amount in (tokens or {}).items():
        value += f" + {int(amount)} {asset}"
    return value


def _tx_out(addr: str, lovelace: int, tokens: dict[str, int] | None = None) -> list[str]:
    return ["--tx-out", f"{addr}+{_value_str(lovelace, tokens)}"]


def _tx_ins(utxos: Iterable[dict[str, Any]]) -> list[str]:
    args: list[str] = []
    for utxo in utxos:
        args += ["--tx-in", f"{utxo['TxHash']}#{utxo['TxIx']}"]
    return args


LegacyResult = namedtuple("LegacyResult", "stdout, stderr")


# --------------------------------------------------------------------------- #
# NodeCLI
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class KesPeriodInfo:
    """``cardano-cli query kes-period-info`` for one operational certificate.

    An expired certificate or an issue counter the chain will not accept are
    results, not errors: check :attr:`expired` and :attr:`counter_ok`.
    """

    current_kes_period: int
    start_kes_period: int  # the opcert's first KES period
    end_kes_period: int  # the first KES period in which the opcert is no longer valid
    max_kes_evolutions: int
    slots_per_kes_period: int
    on_disk_counter: int  # the opcert's issue number
    node_state_counter: int | None  # the last one the chain saw; None: no blocks yet
    expiry: datetime | None  # timezone-aware UTC; None once expired
    #: Slots until the opcert expires (cardano-cli calls it
    #: ``qKesRemainingSlotsInKesPeriod``, but it is not about the current KES
    #: period); None once expired.
    slots_until_expiry: int | None

    @property
    def expired(self) -> bool:
        """The opcert is no longer valid (the current KES period is past its interval)."""
        return self.current_kes_period >= self.end_kes_period

    @property
    def counter_ok(self) -> bool:
        """The chain accepts this opcert's issue number.

        It must equal the last number the chain saw, or be one more. True when
        the chain has not seen any (no blocks yet).
        """
        if self.node_state_counter is None:
            return True
        return self.on_disk_counter in (self.node_state_counter, self.node_state_counter + 1)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> KesPeriodInfo:
        def req(key: str) -> int:
            if data.get(key) is None:
                raise NodeCLIError(f"kes-period-info output has no {key}")
            return int(data[key])

        def opt(key: str) -> int | None:
            return int(data[key]) if data.get(key) is not None else None

        expiry_text = data.get("qKesKesKeyExpiry")
        expiry = None
        if expiry_text is not None:
            expiry = datetime.fromisoformat(str(expiry_text).replace("Z", "+00:00"))
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            expiry = expiry.astimezone(timezone.utc)
        return cls(
            current_kes_period=req("qKesCurrentKesPeriod"),
            start_kes_period=req("qKesStartKesInterval"),
            end_kes_period=req("qKesEndKesInterval"),
            max_kes_evolutions=req("qKesMaxKESEvolutions"),
            slots_per_kes_period=req("qKesSlotsPerKesPeriod"),
            on_disk_counter=req("qKesOnDiskOperationalCertificateNumber"),
            node_state_counter=opt("qKesNodeStateOperationalCertificateNumber"),
            expiry=expiry,
            slots_until_expiry=opt("qKesRemainingSlotsInKesPeriod"),
        )


class NodeCLI:
    """Run ``cardano-cli`` commands against one node socket and network.

    Parameters
    ----------
    binary_path : str or PathLike
        Path to the ``cardano-cli`` executable.
    socket_path : str or PathLike
        Path to the node socket. Passed to each child process through its own
        environment; ``os.environ`` is never modified.
    working_dir : str or PathLike
        Directory for generated files (created if missing).
    network : str or list of str, optional
        ``"--mainnet"`` (default), ``"--testnet-magic 1"`` or
        ``["--testnet-magic", "1"]``.
    check_version : bool, optional
        Compare the CLI version with :data:`LATEST_SUPPORTED_CLI_VERSION` and log
        a warning on mismatch or failure (never raises). Default True.
    ttl_buffer : int, optional
        Slots added to the tip to compute a transaction's validity upper bound.
    era : str, optional
        Era command group for era-based commands: ``"latest"`` (default) or an
        explicit era such as ``"conway"``. Legacy ``"--<era>-era"`` flags are
        accepted with a ``DeprecationWarning`` and mapped to ``"latest"``.
    timeout : float or None, optional
        Seconds before a cardano-cli call is aborted with :class:`NodeCLIError`
        (default 60; None waits forever). The ``timeout`` attribute can be
        changed between calls. ``leadership_schedule`` never times out.
    """

    def __init__(
        self,
        binary_path: PathLike,
        socket_path: PathLike,
        working_dir: PathLike,
        *,
        network: str | Sequence[str] = "--mainnet",
        check_version: bool = True,
        ttl_buffer: int = 1000,
        era: str = DEFAULT_ERA,
        timeout: float | None = DEFAULT_TIMEOUT,
    ) -> None:
        self.logger = logger
        self.timeout = timeout
        self.cli = str(binary_path)
        self.socket = str(socket_path)
        self.working_dir = Path(working_dir)
        self.working_dir.mkdir(parents=True, exist_ok=True)
        self.network = _normalize_network(network)
        self.ttl_buffer = int(ttl_buffer)
        if era.startswith("--"):
            warnings.warn(
                f"era={era!r}: era flags are no longer used by cardano-cli; "
                f"using the {DEFAULT_ERA!r} era command group instead.",
                DeprecationWarning,
                stacklevel=2,
            )
            era = DEFAULT_ERA
        self.era = era
        self.protocol_parameters: dict[str, Any] | None = None
        if check_version:
            self.check_node_version()

    # ----------------------------------------------------------------- core
    def _exec(
        self,
        argv: list[str],
        *,
        check: bool,
        timeout: float | None,
        input: str | None,
    ) -> CliResult:
        env = {**os.environ, "CARDANO_NODE_SOCKET_PATH": self.socket}
        self.logger.debug("CMD: %s", argv)
        try:
            proc = subprocess.run(
                argv,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                input=input,
            )
        except subprocess.TimeoutExpired as exc:
            raise NodeCLIError(argv, -1, f"Timed out after {timeout} s") from exc
        except OSError as exc:  # e.g. the binary does not exist
            raise NodeCLIError(argv, 127, f"Could not run {argv[0]}: {exc}") from exc
        result = CliResult(argv, proc.returncode, proc.stdout.strip(), proc.stderr.strip())
        self.logger.debug("rc=%s stderr=%r", result.returncode, result.stderr[:500])
        if check and proc.returncode != 0:
            raise NodeCLIError(result.args, proc.returncode, result.stderr)
        return result

    def _run(
        self,
        args: Sequence[str | os.PathLike[str]],
        *,
        check: bool = True,
        timeout: float | EllipsisType | None = ...,
        input: str | None = None,
    ) -> CliResult:
        """Run ``cardano-cli *args``.

        Raises :class:`NodeCLIError` on a non-zero exit when ``check`` is true.
        ``timeout`` defaults to ``self.timeout``.
        Anything passed as ``input`` (for example key material) goes to stdin
        only and is never logged.
        """
        if timeout is ...:
            timeout = self.timeout
        argv = [self.cli, *(str(a) for a in args)]
        return self._exec(argv, check=check, timeout=timeout, input=input)

    def _run_json(self, args: Sequence[str | os.PathLike[str]], **kwargs: Any) -> Any:
        result = self._run(args, **kwargs)
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise NodeCLIError(
                result.args, result.returncode, f"Unparseable output: {result.stdout[:200]}"
            ) from exc

    def run_cli(self, cmd: str) -> LegacyResult:
        """Deprecated: run a command given as one string (including the binary).

        Use the typed methods instead. The string is split with shell rules and
        executed without a shell; the socket is passed per call. Raises
        :class:`NodeCLIError` on failure (unlike 2.x).
        """
        warnings.warn(
            "NodeCLI.run_cli(str) is deprecated; use the NodeCLI methods instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        # The only place a command string is parsed: kept for external callers.
        argv = shlex.split(cmd)
        result = self._exec(argv, check=True, timeout=self.timeout, input=None)
        return LegacyResult(result.stdout, result.stderr)

    def _era(self, *args: str | os.PathLike[str]) -> list[str | os.PathLike[str]]:
        return [self.era, *args]

    def _folder(self, folder: PathLike | None) -> Path:
        if folder is None:
            return self.working_dir
        path = Path(folder)
        path.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    def _cleanup_file(fpath: PathLike) -> None:
        Path(fpath).unlink(missing_ok=True)

    def check_node_version(self) -> str | None:
        """Return the CLI version string; log a warning if it is not the tested one."""
        try:
            version = self._run(["--version"]).stdout.split()[1]
        except (NodeCLIError, OSError, IndexError) as exc:
            self.logger.warning("Could not determine the cardano-cli version: %s", exc)
            return None
        if version != LATEST_SUPPORTED_CLI_VERSION:
            self.logger.warning(
                "cardano-cli %s is not the tested version %s (cardano-node %s).",
                version,
                LATEST_SUPPORTED_CLI_VERSION,
                LATEST_SUPPORTED_NODE_VERSION,
            )
        return version

    # -------------------------------------------------------------- queries
    def get_protocol_parameters(self, refresh: bool = False) -> dict[str, Any]:
        """Return (and cache) the current protocol parameters."""
        if self.protocol_parameters is None or refresh:
            self.protocol_parameters = self._run_json(
                ["query", "protocol-parameters", *self.network, "--output-json"]
            )
        return self.protocol_parameters

    def save_protocol_parameters(self, outfile: PathLike) -> str:
        """Save the protocol parameters (JSON) to ``outfile`` and return its path."""
        Path(outfile).write_text(json.dumps(self.get_protocol_parameters(), indent=4))
        return str(outfile)

    def _protocol_params_file(self) -> str:
        return self.save_protocol_parameters(self.working_dir / "protocol-parameters.json")

    def get_mempool_info(self) -> dict[str, Any]:
        """Return the node's mempool info (capacity, size, number of txs, slot)."""
        return self._run_json(["query", "tx-mempool", *self.network, "info", "--output-json"])

    def get_mempool_next_tx(self) -> dict[str, Any]:
        """Return the next transaction in the mempool (``nextTx`` is None if empty)."""
        return self._run_json(["query", "tx-mempool", *self.network, "next-tx", "--output-json"])

    def tx_in_mempool(self, transaction_id: str) -> bool:
        """Return True if the transaction is in the node's mempool."""
        if not _TXID.fullmatch(transaction_id):
            raise ValueError(f"Invalid transaction ID: {transaction_id!r}")
        data = self._run_json(
            ["query", "tx-mempool", *self.network, "tx-exists", transaction_id, "--output-json"]
        )
        return bool(data["exists"])

    def get_min_utxo(self) -> int:
        """Approximate minimum ADA-only UTxO (lovelace), computed offline.

        This errs high. Use :meth:`calc_min_utxo` for the exact value of a
        specific output.
        """
        return utils.minimum_utxo(self.get_protocol_parameters())

    def calc_min_utxo(self, addr: str, tokens: dict[str, int] | None = None) -> int:
        """Exact minimum lovelace for an output to ``addr`` holding ``tokens``.

        ``tokens`` maps ``"<policy_id>.<asset_name_hex>"`` to quantities.
        """
        result = self._run(
            self._era(
                "transaction", "calculate-min-required-utxo",
                "--protocol-params-file", self._protocol_params_file(),
                "--tx-out", f"{addr}+{_value_str(0, tokens)}",
            )
        )  # fmt: skip
        parts = result.stdout.split()
        if len(parts) != 2 or parts[0] != "Coin" or not parts[1].isdigit():
            raise NodeCLIError(result.args, result.returncode, f"Unparseable: {result.stdout}")
        return int(parts[1])

    def tip(self) -> Tip:
        """Query the node's current tip."""
        return Tip.from_json(self._run_json(["query", "tip", *self.network, "--output-json"]))

    def cli_tip_query(self) -> dict[str, Any]:
        """Deprecated: raw ``query tip`` JSON. Use :meth:`tip`."""
        warnings.warn("cli_tip_query() is deprecated; use tip().", DeprecationWarning, stacklevel=2)
        return self._run_json(["query", "tip", *self.network, "--output-json"])

    def _synced_tip(self) -> Tip:
        tip = self.tip()
        if tip.sync_progress < 100.0:
            self.logger.warning("Node not fully synced (%.2f%%)!", tip.sync_progress)
        return tip

    def get_sync_progress(self) -> float:
        """Query the node for the sync progress (0..100)."""
        return self.tip().sync_progress

    def get_epoch(self) -> int:
        """Query the node for the current epoch."""
        return self._synced_tip().epoch

    def get_slot(self) -> int:
        """Query the node for the current slot."""
        return self._synced_tip().slot

    def get_era(self) -> str:
        """Query the node for the current era name (e.g. ``"Conway"``)."""
        return self._synced_tip().era

    def get_tip(self) -> int:
        """Query the node for the slot number of the current tip."""
        return self._synced_tip().slot

    # ------------------------------------------------------- keys/addresses
    def make_address(self, name: str, folder: PathLike | None = None) -> str:
        """Create payment and stake key pairs plus their addresses; return the payment address."""
        folder = self._folder(folder)
        payment_vkey = folder / f"{name}.vkey"
        payment_skey = folder / f"{name}.skey"
        stake_vkey = folder / f"{name}_stake.vkey"
        stake_skey = folder / f"{name}_stake.skey"
        payment_addr = folder / f"{name}.addr"
        stake_addr = folder / f"{name}_stake.addr"

        self._run(
            ["address", "key-gen", "--verification-key-file", payment_vkey,
             "--signing-key-file", payment_skey]
        )  # fmt: skip
        self._run(
            self._era("stake-address", "key-gen", "--verification-key-file", stake_vkey,
                      "--signing-key-file", stake_skey)
        )  # fmt: skip
        self._run(
            ["address", "build", "--payment-verification-key-file", payment_vkey,
             "--stake-verification-key-file", stake_vkey, "--out-file", payment_addr,
             *self.network]
        )  # fmt: skip
        self._run(
            self._era("stake-address", "build", "--stake-verification-key-file", stake_vkey,
                      "--out-file", stake_addr, *self.network)
        )  # fmt: skip
        return payment_addr.read_text().strip()

    def get_key_hash(self, vkey_path: PathLike) -> str:
        """Return the hash of a payment verification key file."""
        return self._run(
            ["address", "key-hash", "--payment-verification-key-file", vkey_path]
        ).stdout

    # ----------------------------------------------------------------- UTxO
    def get_utxos(self, addr: str, filter: str | None = None) -> list[dict[str, Any]]:
        """Return the UTxOs at ``addr`` as a list of dicts.

        Each dict has ``"TxHash"`` (str), ``"TxIx"`` (int), ``"Lovelace"`` (int)
        and one ``"<policy_id>.<asset_name_hex>"`` (or ``"<policy_id>"`` for an
        empty asset name) key per native asset with its quantity (int).

        Parameters
        ----------
        addr : str
            Address for which to find the UTxOs.
        filter : str, optional
            ``"Lovelace"`` returns only ADA-only UTxOs; any other value returns
            only UTxOs containing that asset key.
        """
        data = self._run_json(["query", "utxo", "--address", addr, *self.network, "--output-json"])
        utxos = [self._parse_utxo(ref, entry) for ref, entry in data.items()]
        if filter == "Lovelace":
            utxos = [u for u in utxos if len(u) == 3]
        elif filter is not None:
            utxos = [u for u in utxos if filter in u]
        return utxos

    @staticmethod
    def _parse_utxo(ref: str, entry: dict[str, Any]) -> dict[str, Any]:
        tx_hash, tx_ix = ref.split("#")
        utxo: dict[str, Any] = {"TxHash": tx_hash, "TxIx": int(tx_ix), "Lovelace": 0}
        for policy, assets in entry.get("value", {}).items():
            if policy == "lovelace":
                utxo["Lovelace"] = int(assets)
                continue
            for name, qty in assets.items():
                key = f"{policy}.{name}" if name else policy
                utxo[key] = utxo.get(key, 0) + int(qty)
        return utxo

    def query_balance(self, addr: str) -> int:
        """Query an address balance in lovelace."""
        return sum(utxo["Lovelace"] for utxo in self.get_utxos(addr))

    # ----------------------------------------------------------------- fees
    def calc_min_fee(
        self,
        tx_draft: PathLike,
        tx_in_count: int | None = None,
        tx_out_count: int | None = None,
        witness_count: int = 1,
        byron_witness_count: int = 0,
    ) -> int:
        """Calculate the minimum fee (lovelace) for a draft transaction.

        ``tx_in_count`` and ``tx_out_count`` are accepted for compatibility but
        ignored: cardano-cli derives them from the transaction body.
        """
        data = self._run_json(
            self._era(
                "transaction", "calculate-min-fee", "--tx-body-file", tx_draft,
                "--protocol-params-file", self._protocol_params_file(),
                "--witness-count", str(witness_count),
                "--byron-witness-count", str(byron_witness_count),
                "--output-json",
            )
        )  # fmt: skip
        return int(data["fee"])

    def _build_raw(self, args: list[str], ttl: int, fee: int, out_file: PathLike) -> None:
        self._run(
            self._era("transaction", "build-raw", *args, "--invalid-hereafter", str(ttl),
                      "--fee", str(fee), "--out-file", out_file)
        )  # fmt: skip

    def _ttl(self) -> int:
        return self.get_tip() + self.ttl_buffer

    @staticmethod
    def _tx_name(prefix: str) -> str:
        return datetime.now().strftime(f"{prefix}_%Y-%m-%d_%Hh%Mm%Ss_%f")

    def _insufficient(self, addr: str, cost: int, available: int) -> NodeCLIError:
        return NodeCLIError(
            f"Transaction failed due to insufficient funds. Account {addr} cannot pay "
            f"transaction costs of {cost / 1_000_000} ADA because it only contains "
            f"{available / 1_000_000} ADA."
        )

    def _submit_or_keep(self, tx_signed_file: PathLike, offline: bool, cleanup: bool) -> str:
        if offline:
            self.logger.info("Signed transaction file saved to: %s", tx_signed_file)
            return str(tx_signed_file)
        return self.submit_transaction(tx_signed_file, cleanup)

    # ------------------------------------------------------- payments
    def send_payment(
        self,
        amt: float,
        to_addr: str,
        from_addr: str,
        key_file: PathLike,
        offline: bool = False,
        cleanup: bool = True,
    ) -> str:
        """Send ``amt`` ADA from ``from_addr`` to ``to_addr``.

        Returns the transaction ID if submitted, otherwise the signed tx file path.
        """
        tx_raw_file = self.build_raw_transaction(
            from_addr,
            witness_count=1,
            receive_addrs=[to_addr],
            payments=[_ada_to_lovelace(amt)],
            cleanup=cleanup,
        )
        try:
            tx_signed_file = self.sign_transaction(tx_raw_file, [key_file])
        finally:
            if cleanup:
                self._cleanup_file(tx_raw_file)
        return self._submit_or_keep(tx_signed_file, offline, cleanup)

    def register_stake_address(
        self,
        addr: str,
        stake_vkey_file: PathLike,
        stake_skey_file: PathLike,
        pmt_skey_file: PathLike,
        offline: bool = False,
        cleanup: bool = True,
    ) -> str:
        """Register a stake address (deposit from the current protocol parameters).

        Returns the transaction ID if submitted, otherwise the signed tx file path.
        """
        tx_name = self._tx_name("reg_stake_key")
        deposit = int(self.get_protocol_parameters()["stakeAddressDeposit"])
        stake_cert_path = self.working_dir / f"{Path(stake_vkey_file).stem}.cert"
        self._run(
            self._era("stake-address", "registration-certificate",
                      "--stake-verification-key-file", stake_vkey_file,
                      "--key-reg-deposit-amt", str(deposit), "--out-file", stake_cert_path)
        )  # fmt: skip
        ttl = self._ttl()
        utxos = sorted(
            self.get_utxos(addr, filter="Lovelace"), key=lambda u: u["Lovelace"], reverse=True
        )
        if not utxos:
            raise NodeCLIError(
                f"Transaction failed due to insufficient funds. Account {addr} cannot pay "
                "transaction costs because it does not contain any ADA-only UTxO."
            )
        cert = ["--certificate-file", str(stake_cert_path)]
        tx_draft_file = self.working_dir / f"{tx_name}.draft"
        tx_raw_file = self.working_dir / f"{tx_name}.raw"
        try:
            selected: list[dict[str, Any]] = []
            utxo_total = cost = min_fee = 0
            for utxo in utxos:
                selected.append(utxo)
                utxo_total += utxo["Lovelace"]
                self._build_raw(
                    [*_tx_ins(selected), *_tx_out(addr, utxo_total), *cert],
                    ttl, 999_999, tx_draft_file,
                )  # fmt: skip
                min_fee = self.calc_min_fee(tx_draft_file, witness_count=2)
                cost = min_fee + deposit
                if utxo_total > cost:
                    break
            if utxo_total < cost:
                raise self._insufficient(addr, cost, utxo_total)
            self._build_raw(
                [*_tx_ins(selected), *_tx_out(addr, utxo_total - cost), *cert],
                ttl, min_fee, tx_raw_file,
            )  # fmt: skip
            tx_signed_file = self.sign_transaction(tx_raw_file, [pmt_skey_file, stake_skey_file])
        finally:
            if cleanup:
                self._cleanup_file(tx_draft_file)
                self._cleanup_file(tx_raw_file)
        return self._submit_or_keep(tx_signed_file, offline, cleanup)

    # ------------------------------------------------------- pool keys
    def generate_kes_keys(
        self, pool_name: str = "pool", folder: PathLike | None = None
    ) -> tuple[str, str]:
        """Generate a KES key pair; return (vkey path, skey path)."""
        folder = self._folder(folder)
        kes_vkey = folder / f"{pool_name}_kes.vkey"
        kes_skey = folder / f"{pool_name}_kes.skey"
        self._run(
            ["node", "key-gen-KES", "--verification-key-file", kes_vkey,
             "--signing-key-file", kes_skey]
        )  # fmt: skip
        return (str(kes_vkey), str(kes_skey))

    def _issue_op_cert(
        self,
        genesis_file: PathLike,
        kes_vkey: PathLike,
        cold_skey: PathLike,
        cold_counter: PathLike,
        cert_file: PathLike,
    ) -> None:
        genesis = json.loads(Path(genesis_file).read_text())
        kes_period = self.get_tip() // int(genesis["slotsPerKESPeriod"])
        self._run(
            ["node", "issue-op-cert", "--kes-verification-key-file", kes_vkey,
             "--cold-signing-key-file", cold_skey,
             "--operational-certificate-issue-counter-file", cold_counter,
             "--kes-period", str(kes_period), "--out-file", cert_file]
        )  # fmt: skip

    def create_block_producing_keys(
        self, genesis_file: PathLike, pool_name: str = "pool", folder: PathLike | None = None
    ) -> str:
        """Create cold, VRF and KES keys plus an operational certificate; return the pool ID.

        WARNING: create cold keys on an offline machine and move them to secure
        storage. Requires a running node (for the current KES period).
        """
        folder = self._folder(folder)
        cold_vkey = folder / f"{pool_name}_cold.vkey"
        cold_skey = folder / f"{pool_name}_cold.skey"
        cold_counter = folder / f"{pool_name}_cold.counter"
        self._run(
            ["node", "key-gen", "--cold-verification-key-file", cold_vkey,
             "--cold-signing-key-file", cold_skey,
             "--operational-certificate-issue-counter-file", cold_counter]
        )  # fmt: skip
        self._run(
            ["node", "key-gen-VRF", "--verification-key-file", folder / f"{pool_name}_vrf.vkey",
             "--signing-key-file", folder / f"{pool_name}_vrf.skey"]
        )  # fmt: skip
        kes_vkey, _ = self.generate_kes_keys(pool_name, folder)
        self._issue_op_cert(
            genesis_file, kes_vkey, cold_skey, cold_counter, folder / f"{pool_name}.cert"
        )
        pool_id = self.get_stake_pool_id(cold_vkey)
        (folder / f"{pool_name}.id").write_text(pool_id)
        return pool_id

    def update_kes_keys(
        self,
        genesis_file: PathLike,
        cold_skey: PathLike,
        cold_counter: PathLike,
        pool_name: str = "pool",
        folder: PathLike | None = None,
    ) -> str:
        """Rotate KES keys and issue a new operational certificate; return its path."""
        folder = self._folder(folder)
        kes_vkey, _ = self.generate_kes_keys(pool_name, folder)
        cert_file = folder / f"{pool_name}.cert"
        self._issue_op_cert(genesis_file, kes_vkey, cold_skey, cold_counter, cert_file)
        return str(cert_file)

    def create_metadata_file(
        self, pool_metadata: dict[str, Any], folder: PathLike | None = None
    ) -> str:
        """Write the pool metadata JSON (``<ticker>_metadata.json``) and return its hash."""
        folder = self._folder(folder)
        metadata_file_path = folder / f"{pool_metadata['ticker']}_metadata.json"
        metadata_file_path.write_text(json.dumps(pool_metadata).strip())
        return self._run(
            self._era("stake-pool", "metadata-hash", "--pool-metadata-file", metadata_file_path)
        ).stdout.strip()

    # ------------------------------------------------------- certificates
    @staticmethod
    def _relay_args(pool_relays: Iterable[dict[str, Any]] | None) -> list[str]:
        """Relay arguments. Each relay is a dict with "host-type" (ipv4, ipv6,
        single, multi), "host" and, except for multi, "port"."""
        args: list[str] = []
        for relay in pool_relays or []:
            host_type = str(relay["host-type"]).lower()
            if "ipv4" in host_type:
                args += ["--pool-relay-ipv4", str(relay["host"])]
            elif "ipv6" in host_type:
                args += ["--pool-relay-ipv6", str(relay["host"])]
            elif "single" in host_type:
                args += ["--single-host-pool-relay", str(relay["host"])]
            elif "multi" in host_type:
                args += ["--multi-host-pool-relay", str(relay["host"])]
                continue  # no port for SRV relays
            else:
                raise ValueError(f"Invalid relay host-type: {relay['host-type']!r}")
            args += ["--pool-relay-port", str(relay["port"])]
        return args

    def generate_stake_pool_cert(
        self,
        pool_name: str,
        pool_pledge: int,
        pool_cost: int,
        pool_margin: float,
        pool_cold_vkey: PathLike,
        pool_vrf_key: PathLike,
        pool_reward_vkey: PathLike,
        owner_stake_vkeys: Sequence[PathLike],
        pool_relays: Sequence[dict[str, Any]] | None = None,
        pool_metadata_url: str | None = None,
        pool_metadata_hash: str | None = None,
        folder: PathLike | None = None,
    ) -> str:
        """Generate a stake pool registration certificate; return its path.

        Works offline. ``pool_pledge`` and ``pool_cost`` are lovelace;
        ``pool_margin`` is a percentage (1.5 means 1.5%). If
        ``pool_metadata_url`` is given without ``pool_metadata_hash``, cardano-cli
        downloads the metadata and computes the hash (requires network access).
        """
        folder = self._folder(folder)
        metadata_args: list[str] = []
        if pool_metadata_url is not None:
            if pool_metadata_hash is None:
                pool_metadata_hash = self._run(
                    self._era("stake-pool", "metadata-hash", "--pool-metadata-url",
                              pool_metadata_url)
                ).stdout.strip()  # fmt: skip
            metadata_args = [
                "--metadata-url", pool_metadata_url, "--metadata-hash", pool_metadata_hash,
            ]  # fmt: skip
        owner_args: list[str] = []
        for key_path in owner_stake_vkeys:
            owner_args += ["--pool-owner-stake-verification-key-file", str(key_path)]
        margin = Decimal(str(pool_margin)) / 100
        pool_cert_path = folder / f"{pool_name}_registration_{self._tx_name('tx')}.cert"
        self._run(
            self._era(
                "stake-pool", "registration-certificate",
                "--cold-verification-key-file", pool_cold_vkey,
                "--vrf-verification-key-file", pool_vrf_key,
                "--pool-pledge", str(int(pool_pledge)),
                "--pool-cost", str(int(pool_cost)),
                "--pool-margin", str(margin),
                "--pool-reward-account-verification-key-file", pool_reward_vkey,
                *owner_args, *self._relay_args(pool_relays), *metadata_args,
                *self.network, "--out-file", pool_cert_path,
            )
        )  # fmt: skip
        return str(pool_cert_path)

    def generate_delegation_cert(
        self,
        owner_stake_vkeys: Sequence[PathLike],
        pool_cold_vkey: PathLike,
        folder: PathLike | None = None,
    ) -> list[str]:
        """Generate a stake delegation certificate per owner key; return their paths."""
        folder = self._folder(folder)
        ts = self._tx_name("tx")
        certs = []
        for key_path in owner_stake_vkeys:
            cert_path = folder / f"{Path(key_path).stem}_delegation_{ts}.cert"
            self._run(
                self._era("stake-address", "stake-delegation-certificate",
                          "--stake-verification-key-file", key_path,
                          "--cold-verification-key-file", pool_cold_vkey,
                          "--out-file", cert_path)
            )  # fmt: skip
            certs.append(str(cert_path))
        return certs

    def generate_stake_pool_deregistration_cert(
        self,
        remaining_epochs: int,
        genesis_file: PathLike | None,
        cold_vkey: PathLike,
        folder: PathLike | None = None,
    ) -> str:
        """Generate a pool retirement certificate for ``current epoch + remaining_epochs``.

        The allowed range (1..``poolRetireMaxEpoch``) comes from the current
        protocol parameters; ``genesis_file`` is no longer used. Requires a node.
        """
        folder = self._folder(folder)
        e_max = int(self.get_protocol_parameters()["poolRetireMaxEpoch"])
        if remaining_epochs < 1 or remaining_epochs > e_max:
            raise ValueError(
                f"Invalid number of remaining epochs: {remaining_epochs} "
                f"(min = 1 and max = {e_max})."
            )
        pool_id = self.get_stake_pool_id(cold_vkey)
        ts = datetime.now().strftime("%Y-%m-%d_%Hh%Mm%Ss")
        pool_cert_path = folder / f"{pool_id}_deregistration_{ts}.cert"
        self._run(
            self._era("stake-pool", "deregistration-certificate",
                      "--cold-verification-key-file", cold_vkey,
                      "--epoch", str(self.get_epoch() + remaining_epochs),
                      "--out-file", pool_cert_path)
        )  # fmt: skip
        return str(pool_cert_path)

    # ------------------------------------------------------- transactions
    def build_raw_transaction(
        self,
        payment_addr: str,
        witness_count: int = 1,
        receive_addrs: Sequence[str] | None = None,
        payments: Sequence[int] | None = None,
        certs: Sequence[PathLike] | None = None,
        deposits: int = 0,
        folder: PathLike | None = None,
        cleanup: bool = True,
    ) -> str:
        """Build a raw (unsigned) transaction paid from ``payment_addr``.

        ``payments`` are lovelace amounts matching ``receive_addrs``. Only
        ADA-only UTxOs are spent. Returns the raw transaction file path.
        Requires a running and synced node.
        """
        folder = self._folder(folder)
        receive_addrs = list(receive_addrs or [])
        payments = [int(p) for p in (payments or [])]
        if len(receive_addrs) != len(payments):
            raise ValueError("receive_addrs and payments must have the same length.")
        cert_args: list[str] = []
        for cert_path in certs or []:
            cert_args += ["--certificate-file", str(cert_path)]
        total_payments = sum(payments)
        pymt_args: list[str] = []
        for addr, amt in zip(receive_addrs, payments, strict=True):
            pymt_args += _tx_out(addr, amt)

        utxos = sorted(
            self.get_utxos(payment_addr, filter="Lovelace"),
            key=lambda u: u["Lovelace"],
            reverse=True,
        )
        if not utxos:
            raise NodeCLIError(
                f"Transaction failed due to insufficient funds. Account {payment_addr} is empty."
            )
        ttl = self._ttl()
        min_utxo = self.calc_min_utxo(payment_addr)

        tx_name = self._tx_name("tx")
        tx_draft_file = folder / f"{tx_name}.draft"
        tx_raw_file = folder / f"{tx_name}.raw"
        try:
            selected: list[dict[str, Any]] = []
            utxo_total = lovelace_out = change = min_fee = 0
            for utxo in utxos:
                selected.append(utxo)
                utxo_total += utxo["Lovelace"]
                self._build_raw(
                    [*_tx_ins(selected), *_tx_out(payment_addr, utxo_total), *pymt_args,
                     *cert_args],
                    ttl, 999_999, tx_draft_file,
                )  # fmt: skip
                min_fee = self.calc_min_fee(tx_draft_file, witness_count=witness_count)
                lovelace_out = min_fee + deposits + total_payments
                change = utxo_total - lovelace_out
                if change == 0 or change >= min_utxo:
                    break
            if change < 0:
                raise self._insufficient(payment_addr, lovelace_out, utxo_total)
            if 0 < change < min_utxo:
                raise NodeCLIError(
                    f"Transaction failed due to insufficient funds. Account {payment_addr} "
                    f"cannot pay transaction costs of {lovelace_out / 1_000_000} ADA because "
                    f"it only contains {utxo_total / 1_000_000} ADA, leaving change of "
                    f"{change / 1_000_000} ADA which is less than the minimum UTxO of "
                    f"{min_utxo / 1_000_000} ADA."
                )
            change_args = _tx_out(payment_addr, change) if change > 0 else []
            self._build_raw(
                [*_tx_ins(selected), *change_args, *pymt_args, *cert_args],
                ttl, min_fee, tx_raw_file,
            )  # fmt: skip
        finally:
            if cleanup:
                self._cleanup_file(tx_draft_file)
        return str(tx_raw_file)

    def build_multisignature_scripts(
        self,
        script_name: str,
        key_hashes: Sequence[str],
        sig_type: str,
        required: int | None = None,
        start_slot: int | None = None,
        end_slot: int | None = None,
        folder: PathLike | None = None,
    ) -> str:
        """Write a native multi-signature script and return its path.

        ``sig_type`` is "all" (default), "any" or "atLeast" (with ``required``).
        ``start_slot``/``end_slot`` add "after"/"before" time locks.
        """
        folder = self._folder(folder)
        script: dict[str, Any] = {"scripts": [{"keyHash": h, "type": "sig"} for h in key_hashes]}
        sig_type = sig_type.lower()
        if sig_type == "any":
            script["type"] = "any"
        elif sig_type == "atleast" and required is not None:
            script["type"] = "atLeast"
            script["required"] = int(required)
            if script["required"] < 1 or script["required"] > len(key_hashes):
                raise ValueError("Invalid number of required signatures.")
        else:
            script["type"] = "all"
        if start_slot is not None:
            script["scripts"].append({"slot": start_slot, "type": "after"})
        if end_slot is not None:
            script["scripts"].append({"slot": end_slot, "type": "before"})
        file_path = folder / f"{script_name}.json"
        file_path.write_text(json.dumps(script, indent=4))
        return str(file_path)

    def witness_transaction(self, tx_file: PathLike, witnesses: Sequence[PathLike]) -> str:
        """Assemble a transaction body and witness files; return the signed tx path.

        The signed file is written next to ``tx_file``.
        """
        witness_args: list[str] = []
        for witness in witnesses:
            witness_args += ["--witness-file", str(witness)]
        tx_signed_file = Path(tx_file).with_suffix(".signed")
        self._run(
            self._era("transaction", "assemble", "--tx-body-file", tx_file, *witness_args,
                      "--out-file", tx_signed_file)
        )  # fmt: skip
        return str(tx_signed_file)

    def sign_transaction(self, tx_file: PathLike, skeys: Sequence[PathLike]) -> str:
        """Sign a transaction body with signing key files; return the signed tx path.

        The signed file is written next to ``tx_file``.
        """
        key_args: list[str] = []
        for key_path in skeys:
            key_args += ["--signing-key-file", str(key_path)]
        tx_signed_file = Path(tx_file).with_suffix(".signed")
        self._run(
            self._era("transaction", "sign", "--tx-body-file", tx_file, *key_args,
                      *self.network, "--out-file", tx_signed_file)
        )  # fmt: skip
        return str(tx_signed_file)

    def get_txid(self, tx_file: PathLike) -> str:
        """Return the ID of a signed transaction file."""
        data = self._run_json(
            self._era("transaction", "txid", "--tx-file", tx_file, "--output-json")
        )
        return str(data["txhash"])

    def submit_transaction(self, signed_tx_file: PathLike, cleanup: bool = False) -> str:
        """Submit a signed transaction; return its transaction ID."""
        txid = self.get_txid(signed_tx_file)
        self._run(self._era("transaction", "submit", "--tx-file", signed_tx_file, *self.network))
        if cleanup:
            self._cleanup_file(signed_tx_file)
        return txid

    def _pool_registration_tx(
        self,
        deposit: int,
        payment_addr: str,
        pool_cold_skey: PathLike,
        owner_stake_skeys: Sequence[PathLike],
        payment_skey: PathLike,
        offline: bool,
        cleanup: bool,
        delegate_owners: bool,
        **cert_kwargs: Any,
    ) -> str:
        pool_cert_path = self.generate_stake_pool_cert(**cert_kwargs)
        certs = [pool_cert_path]
        if delegate_owners:
            # After the pool certificate: certificates apply in order, so the
            # pool is registered by the time the owners delegate to it.
            certs += self.generate_delegation_cert(
                cert_kwargs["owner_stake_vkeys"],
                cert_kwargs["pool_cold_vkey"],
                cert_kwargs.get("folder"),
            )
        raw_tx = self.build_raw_transaction(
            payment_addr,
            witness_count=len(owner_stake_skeys) + 2,
            certs=certs,
            deposits=deposit,
            cleanup=cleanup,
        )
        try:
            tx_signed_file = self.sign_transaction(
                raw_tx, [*owner_stake_skeys, pool_cold_skey, payment_skey]
            )
        finally:
            if cleanup:
                self._cleanup_file(raw_tx)
        return self._submit_or_keep(tx_signed_file, offline, cleanup)

    def register_stake_pool(
        self,
        pool_name: str,
        pool_pledge: int,
        pool_cost: int,
        pool_margin: float,
        pool_cold_vkey: PathLike,
        pool_cold_skey: PathLike,
        pool_vrf_key: PathLike,
        pool_reward_vkey: PathLike,
        owner_stake_vkeys: Sequence[PathLike],
        owner_stake_skeys: Sequence[PathLike],
        payment_addr: str,
        payment_skey: PathLike,
        genesis_file: PathLike | None = None,
        pool_relays: Sequence[dict[str, Any]] | None = None,
        pool_metadata_url: str | None = None,
        pool_metadata_hash: str | None = None,
        folder: PathLike | None = None,
        offline: bool = False,
        cleanup: bool = True,
        delegate_owners: bool = False,
    ) -> str:
        """Register a new stake pool (pays the ``stakePoolDeposit``).

        The deposit comes from the current protocol parameters; ``genesis_file``
        is no longer used. Owner stake addresses must already be registered.
        With ``delegate_owners=True`` the transaction also delegates every
        owner's stake to the pool (the owner keys already sign it); otherwise
        delegate separately with :meth:`generate_delegation_cert`. Returns the
        transaction ID if submitted, otherwise the signed tx file path.
        """
        deposit = int(self.get_protocol_parameters()["stakePoolDeposit"])
        return self._pool_registration_tx(
            deposit, payment_addr, pool_cold_skey, owner_stake_skeys, payment_skey,
            offline, cleanup, delegate_owners,
            pool_name=pool_name, pool_pledge=pool_pledge, pool_cost=pool_cost,
            pool_margin=pool_margin, pool_cold_vkey=pool_cold_vkey, pool_vrf_key=pool_vrf_key,
            pool_reward_vkey=pool_reward_vkey, owner_stake_vkeys=owner_stake_vkeys,
            pool_relays=pool_relays, pool_metadata_url=pool_metadata_url,
            pool_metadata_hash=pool_metadata_hash, folder=folder,
        )  # fmt: skip

    def update_stake_pool_registration(
        self,
        pool_name: str,
        pool_pledge: int,
        pool_cost: int,
        pool_margin: float,
        pool_cold_vkey: PathLike,
        pool_cold_skey: PathLike,
        pool_vrf_key: PathLike,
        pool_reward_vkey: PathLike,
        owner_stake_vkeys: Sequence[PathLike],
        owner_stake_skeys: Sequence[PathLike],
        payment_addr: str,
        payment_skey: PathLike,
        pool_relays: Sequence[dict[str, Any]] | None = None,
        pool_metadata_url: str | None = None,
        pool_metadata_hash: str | None = None,
        folder: PathLike | None = None,
        offline: bool = False,
        cleanup: bool = True,
        delegate_owners: bool = False,
    ) -> str:
        """Update an existing pool registration (no deposit).

        ``delegate_owners=True`` also delegates every owner's stake to the pool
        (useful when adding owners). Returns the transaction ID if submitted,
        otherwise the signed tx file path.
        """
        return self._pool_registration_tx(
            0, payment_addr, pool_cold_skey, owner_stake_skeys, payment_skey,
            offline, cleanup, delegate_owners,
            pool_name=pool_name, pool_pledge=pool_pledge, pool_cost=pool_cost,
            pool_margin=pool_margin, pool_cold_vkey=pool_cold_vkey, pool_vrf_key=pool_vrf_key,
            pool_reward_vkey=pool_reward_vkey, owner_stake_vkeys=owner_stake_vkeys,
            pool_relays=pool_relays, pool_metadata_url=pool_metadata_url,
            pool_metadata_hash=pool_metadata_hash, folder=folder,
        )  # fmt: skip

    def retire_stake_pool(
        self,
        remaining_epochs: int,
        genesis_file: PathLike | None,
        cold_vkey: PathLike,
        cold_skey: PathLike,
        payment_skey: PathLike,
        payment_addr: str,
        folder: PathLike | None = None,
        cleanup: bool = False,
    ) -> str:
        """Retire a stake pool after ``remaining_epochs``; return the transaction ID."""
        pool_cert = self.generate_stake_pool_deregistration_cert(
            remaining_epochs, genesis_file, cold_vkey, folder
        )
        raw_tx = None
        try:
            raw_tx = self.build_raw_transaction(
                payment_addr, witness_count=2, certs=[pool_cert], folder=folder, cleanup=cleanup
            )
            signed_tx = self.sign_transaction(raw_tx, [cold_skey, payment_skey])
            return self.submit_transaction(signed_tx, cleanup=cleanup)
        finally:
            if cleanup:
                self._cleanup_file(pool_cert)
                if raw_tx:
                    self._cleanup_file(raw_tx)

    def stake_snapshot(self, pool_id: str) -> StakeSnapshot:
        """Query the mark/set/go stake snapshots for one pool (``query stake-snapshot``).

        ``pool_id`` may be hex or bech32. :meth:`StakeSnapshot.for_ledger_set`
        gives the values ``cncli leaderlog`` needs. Prefer
        :meth:`cardano_tools.Cncli.leaderlog_stake`; this is the workaround while
        the released cncli (6.8.3) cannot read stake from cardano-node 11.
        """
        validate_pool_id(pool_id)
        data = self._run_json(
            ["query", "stake-snapshot", *self.network, "--stake-pool-id", pool_id, "--output-json"]
        )
        return StakeSnapshot.from_json(data)

    def kes_period_info(self, opcert_file: PathLike) -> KesPeriodInfo:
        """Query the node for the opcert's KES validity and issue counter.

        Does not raise for an expired opcert or a counter the chain will not
        accept: check :attr:`KesPeriodInfo.expired` and
        :attr:`KesPeriodInfo.counter_ok`. Raises :class:`NodeCLIError` only if the
        query fails (no socket, unreadable opcert, ...).

        cardano-cli prints its check lines (``✓``/``✗``) on stdout even with
        ``--output-json`` and exits 0 for an expired opcert, so the JSON is read
        from a temporary ``--out-file`` in the working directory (always
        deleted) and stdout is only logged.
        """
        out_file = self.working_dir / f"kes-period-info-{secrets.token_hex(8)}.json"
        try:
            result = self._run(
                ["query", "kes-period-info", *self.network, "--op-cert-file", opcert_file,
                 "--output-json", "--out-file", out_file]
            )  # fmt: skip
            if result.stdout:
                self.logger.debug("kes-period-info: %s", result.stdout)
            try:
                data = json.loads(out_file.read_text())
            except (OSError, json.JSONDecodeError) as exc:
                raise NodeCLIError(
                    result.args, result.returncode, f"Unparseable kes-period-info output: {exc}"
                ) from exc
            if not isinstance(data, dict):
                raise NodeCLIError(
                    result.args, result.returncode, f"Unexpected kes-period-info output: {data!r}"
                )
            return KesPeriodInfo.from_json(data)
        finally:
            out_file.unlink(missing_ok=True)

    def get_stake_pool_id(self, cold_vkey: PathLike) -> str:
        """Return the bech32 stake pool ID for a cold verification key."""
        return self._run(
            self._era("stake-pool", "id", "--cold-verification-key-file", cold_vkey)
        ).stdout

    # ------------------------------------------------------- leadership
    def leadership_schedule(
        self,
        genesis_file: PathLike,
        pool_id: str,
        which: Literal["current", "next"],
        *,
        vrf_skey_file: PathLike | None = None,
        vrf_skey_text: str | None = None,
    ) -> list[LeaderSlot]:
        """Return the pool's leader slots for the current or next epoch, sorted by slot.

        This takes minutes and has no timeout. An empty list means the pool is
        not elected in any slot (only returned when cardano-cli exits 0).

        Parameters
        ----------
        genesis_file : str or PathLike
            Shelley genesis file of the network.
        pool_id : str
            56 lowercase hex chars or bech32 ``pool1...``.
        which : "current" or "next"
        vrf_skey_file : str or PathLike, optional
            Path to the pool's VRF signing key.
        vrf_skey_text : str, optional
            The VRF signing key envelope (JSON text). Passed to cardano-cli on
            stdin (``--vrf-signing-key-file /dev/stdin``), never on the command
            line, in a file or in logs. Exactly one of the two key arguments is
            required.

        Raises
        ------
        ValueError
            Invalid ``pool_id``/``which``/key arguments (the CLI is not run).
        LeadershipScheduleNotReady
            ``which="next"`` before the next epoch's schedule can be computed.
        NodeCLIError
            Any other failure.
        """
        validate_pool_id(pool_id)
        if which not in ("current", "next"):
            raise ValueError(f"which must be 'current' or 'next', not {which!r}")
        if (vrf_skey_file is None) == (vrf_skey_text is None):
            raise ValueError("Give exactly one of vrf_skey_file or vrf_skey_text.")
        key_path = "/dev/stdin" if vrf_skey_text is not None else str(vrf_skey_file)
        result = self._run(
            ["query", "leadership-schedule", *self.network, "--genesis", genesis_file,
             "--stake-pool-id", pool_id, "--vrf-signing-key-file", key_path, f"--{which}",
             "--output-json"],
            check=False,
            timeout=None,
            input=vrf_skey_text,
        )  # fmt: skip
        if result.returncode != 0:
            if which == "next" and any(m in result.stderr for m in _NOT_READY_MARKERS):
                raise LeadershipScheduleNotReady(result.args, result.returncode, result.stderr)
            raise NodeCLIError(result.args, result.returncode, result.stderr)
        try:
            slots = [
                LeaderSlot(slot=int(e["slotNumber"]), time=_parse_utc(e["slotTime"]))
                for e in json.loads(result.stdout)
            ]
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise NodeCLIError(
                result.args, result.returncode, f"Unparseable output: {result.stdout[:200]}"
            ) from exc
        return sorted(slots, key=lambda s: s.slot)

    def get_leadership_schedule(
        self,
        genesis_file: PathLike,
        pool_vrf_key: PathLike,
        pool_id: str,
        current_epoch: bool,
        next_epoch: bool,
    ) -> str:
        """Deprecated: the schedule as cardano-cli's text table. Use :meth:`leadership_schedule`.

        Raises :class:`NodeCLIError` on failure.
        """
        warnings.warn(
            "get_leadership_schedule() is deprecated; use leadership_schedule().",
            DeprecationWarning,
            stacklevel=2,
        )
        if current_epoch == next_epoch:
            raise ValueError("Set exactly one of current_epoch or next_epoch to True.")
        validate_pool_id(pool_id)
        flag = "--current" if current_epoch else "--next"
        return self._run(
            ["query", "leadership-schedule", *self.network, "--genesis", genesis_file,
             "--vrf-signing-key-file", pool_vrf_key, "--stake-pool-id", pool_id, flag,
             "--output-text"],
            timeout=None,
        ).stdout  # fmt: skip

    # ------------------------------------------------------- rewards
    def get_rewards_balance(self, stake_addr: str) -> int:
        """Return the rewards balance (lovelace) of a stake address (0 if unregistered)."""
        info = self._run_json(
            ["query", "stake-address-info", "--address", stake_addr, *self.network, "--output-json"]
        )
        return sum(int(b["rewardAccountBalance"]) for b in info)

    def claim_staking_rewards(
        self,
        stake_addr: str,
        stake_skey: PathLike,
        receive_addr: str,
        payment_skey: PathLike,
        payment_addr: str | None = None,
        offline: bool = False,
        cleanup: bool = True,
    ) -> str:
        """Withdraw all rewards of ``stake_addr`` to ``receive_addr``.

        Fees are paid by ``payment_addr`` (defaults to ``receive_addr``).
        Returns the transaction ID if submitted, otherwise the signed tx file path.
        """
        rewards = self.get_rewards_balance(stake_addr)
        if rewards <= 0:
            raise NodeCLIError(f"No rewards available in stake address {stake_addr}.")
        withdrawal = ["--withdrawal", f"{stake_addr}+{rewards}"]
        if payment_addr is None:
            payment_addr = receive_addr
        same = payment_addr == receive_addr
        utxos = sorted(
            self.get_utxos(payment_addr, filter="Lovelace"),
            key=lambda u: u["Lovelace"],
            reverse=True,
        )
        if not utxos:
            raise NodeCLIError(
                f"Transaction failed due to insufficient funds. Account {payment_addr} cannot "
                "pay transaction costs because it does not contain any ADA-only UTxO."
            )
        tx_name = self._tx_name("claim_rewards")
        ttl = self._ttl()
        tx_draft_file = self.working_dir / f"{tx_name}.draft"
        tx_raw_file = self.working_dir / f"{tx_name}.raw"
        draft_outs = _tx_out(receive_addr, _DRAFT_LOVELACE)
        if not same:
            draft_outs += _tx_out(payment_addr, _DRAFT_LOVELACE)
        try:
            selected: list[dict[str, Any]] = []
            utxo_total = min_fee = 0
            for utxo in utxos:
                selected.append(utxo)
                utxo_total += utxo["Lovelace"]
                self._build_raw(
                    [*_tx_ins(selected), *draft_outs, *withdrawal], ttl, 999_999, tx_draft_file
                )
                min_fee = self.calc_min_fee(tx_draft_file, witness_count=2)
                if utxo_total > min_fee:
                    break
            if utxo_total < min_fee:
                raise self._insufficient(payment_addr, min_fee, utxo_total)
            if same:
                outs = _tx_out(receive_addr, utxo_total - min_fee + rewards)
            else:
                outs = [
                    *_tx_out(payment_addr, utxo_total - min_fee),
                    *_tx_out(receive_addr, rewards),
                ]
            self._build_raw([*_tx_ins(selected), *outs, *withdrawal], ttl, min_fee, tx_raw_file)
            tx_signed_file = self.sign_transaction(tx_raw_file, [payment_skey, stake_skey])
        finally:
            if cleanup:
                self._cleanup_file(tx_draft_file)
                self._cleanup_file(tx_raw_file)
        return self._submit_or_keep(tx_signed_file, offline, cleanup)

    def empty_account(
        self,
        to_addr: str,
        from_addr: str,
        key_file: PathLike,
        offline: bool = False,
        cleanup: bool = True,
    ) -> str:
        """Send everything at ``from_addr`` (ADA and native assets) to ``to_addr``.

        Returns the transaction ID if submitted, otherwise the signed tx file path.
        """
        utxos = self.get_utxos(from_addr)
        if not utxos:
            raise NodeCLIError(f"Account {from_addr} is empty.")
        bal = sum(u["Lovelace"] for u in utxos)
        tokens: dict[str, int] = {}
        for utxo in utxos:
            for key, qty in utxo.items():
                if key not in ("TxHash", "TxIx", "Lovelace"):
                    tokens[key] = tokens.get(key, 0) + qty
        tx_name = self._tx_name("empty_acct")
        ttl = self._ttl()
        tx_draft_file = self.working_dir / f"{tx_name}.draft"
        tx_raw_file = self.working_dir / f"{tx_name}.raw"
        try:
            self._build_raw(
                [*_tx_ins(utxos), *_tx_out(to_addr, bal, tokens)], ttl, 999_999, tx_draft_file
            )
            min_fee = self.calc_min_fee(tx_draft_file, witness_count=1)
            if min_fee > bal:
                raise NodeCLIError(
                    f"Transaction failed due to insufficient funds. Account {from_addr} cannot "
                    f"pay fees of {min_fee / 1_000_000} ADA because it only contains "
                    f"{bal / 1_000_000} ADA."
                )
            self._build_raw(
                [*_tx_ins(utxos), *_tx_out(to_addr, bal - min_fee, tokens)],
                ttl, min_fee, tx_raw_file,
            )  # fmt: skip
            tx_signed_file = self.sign_transaction(tx_raw_file, [key_file])
        finally:
            if cleanup:
                self._cleanup_file(tx_draft_file)
                self._cleanup_file(tx_raw_file)
        return self._submit_or_keep(tx_signed_file, offline, cleanup)

    # ------------------------------------------------------- time helpers
    @staticmethod
    def days2slots(days: float, genesis_file: PathLike) -> int:
        """Convert a duration in days to slots (using the Shelley genesis slot length)."""
        slot_dur_secs = json.loads(Path(genesis_file).read_text())["slotLength"]
        return int(days * 24 * 60 * 60 / slot_dur_secs)

    def days2epochs(self, days: float, genesis_file: PathLike) -> float:
        """Convert a duration in days to epochs."""
        epoch_dur_slots = json.loads(Path(genesis_file).read_text())["epochLength"]
        return float(self.days2slots(days, genesis_file)) / epoch_dur_slots

    # ------------------------------------------------------- native assets
    def generate_policy(self, script_path: PathLike) -> str:
        """Return the policy ID (script hash) of a minting policy script."""
        return self._run(self._era("transaction", "policyid", "--script-file", script_path)).stdout

    def _get_token_utxos(
        self,
        addr: str,
        policy_id: str,
        asset_names: Sequence[str],
        quantities: Sequence[int],
    ) -> tuple[list[dict[str, Any]], int, dict[str, int], dict[str, int]]:
        """Select UTxOs holding the requested assets.

        Returns (selected UTxOs, their lovelace, tokens to send, tokens to return).
        """
        send_assets: dict[str, int] = {}
        for name, amt in zip(asset_names, quantities, strict=True):
            asset = f"{policy_id}.{name}" if name else policy_id
            send_assets[asset] = send_assets.get(asset, 0) + int(amt)

        selected: list[dict[str, Any]] = []
        input_lovelace = 0
        for asset, wanted in send_assets.items():
            asset_count = 0
            for utxo in self.get_utxos(addr, filter=asset):
                if utxo not in selected:
                    selected.append(utxo)
                    input_lovelace += utxo["Lovelace"]
                asset_count += utxo[asset]
                if asset_count >= wanted:
                    break
            if asset_count < wanted:
                raise NodeCLIError(f"Not enough {asset} tokens available.")

        output_tokens: dict[str, int] = {}
        return_tokens: dict[str, int] = {}
        for utxo in selected:
            for key, qty in utxo.items():
                if key in ("TxHash", "TxIx", "Lovelace"):
                    continue
                if key in send_assets:
                    output_tokens[key] = output_tokens.get(key, 0) + qty
                    if output_tokens[key] > send_assets[key]:
                        return_tokens[key] = output_tokens[key] - send_assets[key]
                        output_tokens[key] = send_assets[key]
                else:
                    return_tokens[key] = return_tokens.get(key, 0) + qty
        return (selected, input_lovelace, output_tokens, return_tokens)

    def build_send_tx(
        self,
        to_addr: str,
        from_addr: str,
        quantity: int,
        policy_id: str,
        asset_name: str | None = None,
        ada: float = 0.0,
        folder: PathLike | None = None,
        cleanup: bool = True,
    ) -> str:
        """Build a transaction sending ``quantity`` of one native asset; return the raw tx path.

        ``asset_name`` is the ASCII asset name (None or "" for an empty name).
        ADA-only UTxOs are added only when needed for fees and minimum UTxO values.
        """
        min_mult = 1.1  # hysteresis against flip-flopping around the min UTxO
        folder = self._folder(folder)
        quantity = abs(int(quantity))
        selected, input_lovelace, output_tokens, return_tokens = self._get_token_utxos(
            from_addr, policy_id, [_hex_name(asset_name)], [quantity]
        )
        utxo_out = max(self.calc_min_utxo(to_addr, output_tokens), _ada_to_lovelace(ada))
        utxo_ret = self.calc_min_utxo(from_addr, return_tokens) if return_tokens else 0
        ttl = self._ttl()
        min_utxo = self.calc_min_utxo(from_addr)
        ada_utxos = sorted(
            self.get_utxos(from_addr, filter="Lovelace"), key=lambda u: u["Lovelace"]
        )

        def outputs(extra_ada: bool) -> list[str]:
            outs = _tx_out(to_addr, _DRAFT_LOVELACE, output_tokens)
            if return_tokens:
                outs += _tx_out(from_addr, _DRAFT_LOVELACE, return_tokens)
            if extra_ada:
                outs += _tx_out(from_addr, _DRAFT_LOVELACE)
            return outs

        use_ada_utxo = input_lovelace - utxo_out - utxo_ret >= min_mult * min_utxo
        tx_name = self._tx_name("tx")
        tx_draft_file = folder / f"{tx_name}.draft"
        tx_raw_file = folder / f"{tx_name}.raw"
        try:
            self._build_raw(
                [*_tx_ins(selected), *outputs(use_ada_utxo)], ttl, 999_999, tx_draft_file
            )
            min_fee = self.calc_min_fee(tx_draft_file, witness_count=1)
            if input_lovelace < min_fee + utxo_ret + utxo_out:
                for utxo in ada_utxos:
                    selected.append(utxo)
                    input_lovelace += utxo["Lovelace"]
                    self._build_raw(
                        [*_tx_ins(selected), *outputs(use_ada_utxo)], ttl, 999_999, tx_draft_file
                    )
                    min_fee = self.calc_min_fee(tx_draft_file, witness_count=1)
                    needed = min_fee + utxo_ret + utxo_out
                    if input_lovelace < needed:
                        continue
                    if not use_ada_utxo and input_lovelace - needed > min_mult * min_utxo:
                        use_ada_utxo = True
                        self._build_raw(
                            [*_tx_ins(selected), *outputs(True)], ttl, 999_999, tx_draft_file
                        )
                        min_fee = self.calc_min_fee(tx_draft_file, witness_count=1)
                    break
            if input_lovelace < min_fee + utxo_ret + utxo_out:
                raise NodeCLIError(
                    f"Transaction failed due to insufficient funds. Account {from_addr} needs "
                    "an additional ADA-only UTxO."
                )
            utxo_ret_ada = 0
            leftover = input_lovelace - utxo_ret - utxo_out - min_fee
            if use_ada_utxo:
                utxo_ret_ada = leftover
            elif return_tokens:
                utxo_ret += leftover
            else:
                min_fee += leftover  # too little to return: goes to the fee
            outs = _tx_out(to_addr, utxo_out, output_tokens)
            if return_tokens:
                outs += _tx_out(from_addr, utxo_ret, return_tokens)
            if utxo_ret_ada > 0:
                outs += _tx_out(from_addr, utxo_ret_ada)
            self._build_raw([*_tx_ins(selected), *outs], ttl, min_fee, tx_raw_file)
        finally:
            if cleanup:
                self._cleanup_file(tx_draft_file)
        return str(tx_raw_file)

    @staticmethod
    def _check_assets(asset_names: Sequence[str], quantities: Sequence[int]) -> list[str]:
        """Hex-encode names, keeping them aligned with quantities (no reordering)."""
        hex_names = [_hex_name(n) for n in asset_names]
        if len(set(hex_names)) != len(hex_names):
            raise ValueError("Asset names must be unique.")
        if not hex_names:
            if len(quantities) != 1:
                raise ValueError("Without asset names exactly one quantity is required.")
        elif len(quantities) != len(hex_names):
            raise ValueError("asset_names and quantities must have the same length.")
        return hex_names

    def build_mint_transaction(
        self,
        policy_id: str,
        asset_names: Sequence[str],
        quantities: Sequence[int],
        payment_addr: str,
        witness_count: int,
        minting_script: PathLike,
        tx_metadata: PathLike | None = None,
        ada: float = 0.0,
        folder: PathLike | None = None,
        cleanup: bool = True,
    ) -> str:
        """Build a minting transaction; return the raw tx path.

        ``asset_names`` are ASCII names, paired with ``quantities`` by position;
        the minted tokens go to ``payment_addr``. Requires a running, synced node.
        """
        min_mult = 2.1
        folder = self._folder(folder)
        hex_names = self._check_assets(asset_names, quantities)
        if any(int(q) < 1 for q in quantities):
            raise ValueError("Invalid quantity for minting!")
        if hex_names:
            mint_tokens = {
                f"{policy_id}.{n}": int(q) for n, q in zip(hex_names, quantities, strict=True)
            }
        else:
            mint_tokens = {policy_id: int(quantities[0])}
        mint_value = " + ".join(f"{q} {a}" for a, q in mint_tokens.items())

        utxos = sorted(
            self.get_utxos(payment_addr, filter="Lovelace"),
            key=lambda u: u["Lovelace"],
            reverse=True,
        )
        if not utxos:
            raise NodeCLIError("No ADA-only UTxOs for minting.")
        ttl = self._ttl()
        min_utxo = self.calc_min_utxo(payment_addr)
        utxo_out = max(self.calc_min_utxo(payment_addr, mint_tokens), _ada_to_lovelace(ada))
        extra = ["--mint", mint_value, "--mint-script-file", str(minting_script)]
        if tx_metadata is not None:
            extra += ["--metadata-json-file", str(tx_metadata)]

        tx_name = self._tx_name("tx")
        tx_draft_file = folder / f"{tx_name}.draft"
        tx_raw_file = folder / f"{tx_name}.raw"
        try:
            selected: list[dict[str, Any]] = []
            utxo_total = min_fee = utxo_ret_ada = 0
            for utxo in utxos:
                selected.append(utxo)
                utxo_total += utxo["Lovelace"]
                token_out = _tx_out(payment_addr, utxo_total, mint_tokens)
                self._build_raw(
                    [*_tx_ins(selected), *token_out, *extra], ttl, 999_999, tx_draft_file
                )
                min_fee = self.calc_min_fee(tx_draft_file, witness_count=witness_count)
                if utxo_total < min_fee + utxo_out:
                    continue
                if utxo_total - (min_fee + utxo_out) > min_mult * min_utxo:
                    est_change = utxo_total - (min_fee + utxo_out)
                    self._build_raw(
                        [*_tx_ins(selected), *token_out, *_tx_out(payment_addr, est_change),
                         *extra],
                        ttl, 999_999, tx_draft_file,
                    )  # fmt: skip
                    min_fee = self.calc_min_fee(tx_draft_file, witness_count=witness_count)
                    utxo_ret_ada = utxo_total - (min_fee + utxo_out)
                else:
                    utxo_out = utxo_total - min_fee
                break
            if utxo_total < min_fee + utxo_out:
                raise self._insufficient(payment_addr, min_fee + utxo_out, utxo_total)
            outs = _tx_out(payment_addr, utxo_out, mint_tokens)
            if utxo_ret_ada > 0:
                outs += _tx_out(payment_addr, utxo_ret_ada)
            self._build_raw([*_tx_ins(selected), *outs, *extra], ttl, min_fee, tx_raw_file)
        finally:
            if cleanup:
                self._cleanup_file(tx_draft_file)
        return str(tx_raw_file)

    def build_burn_transaction(
        self,
        policy_id: str,
        asset_names: Sequence[str],
        quantities: Sequence[int],
        payment_addr: str,
        witness_count: int,
        minting_script: PathLike,
        tx_metadata: PathLike | None = None,
        folder: PathLike | None = None,
        cleanup: bool = True,
    ) -> str:
        """Build a transaction burning native assets held by ``payment_addr``; return its path.

        Quantities may be given as positive or negative numbers.
        Requires a running and synced node.
        """
        folder = self._folder(folder)
        hex_names = self._check_assets(asset_names, quantities)
        quantities = [abs(int(q)) for q in quantities]
        selected, input_lovelace, burn_tokens, return_tokens = self._get_token_utxos(
            payment_addr, policy_id, hex_names or [""], quantities
        )
        ttl = self._ttl()
        min_utxo = self.calc_min_utxo(payment_addr)
        burn_value = " + ".join(f"{-q} {a}" for a, q in burn_tokens.items())
        extra = ["--mint", burn_value, "--mint-script-file", str(minting_script)]
        if tx_metadata is not None:
            extra += ["--metadata-json-file", str(tx_metadata)]
        min_utxo_ret = (
            self.calc_min_utxo(payment_addr, return_tokens) if return_tokens else min_utxo
        )

        tx_name = self._tx_name("tx")
        tx_draft_file = folder / f"{tx_name}.draft"
        tx_raw_file = folder / f"{tx_name}.raw"

        def draft_fee() -> int:
            self._build_raw(
                [*_tx_ins(selected), *_tx_out(payment_addr, input_lovelace, return_tokens),
                 *extra],
                ttl, 999_999, tx_draft_file,
            )  # fmt: skip
            return self.calc_min_fee(tx_draft_file, witness_count=witness_count)

        try:
            min_fee = draft_fee()
            if input_lovelace < min_fee + min_utxo_ret:
                ada_utxos = sorted(
                    self.get_utxos(payment_addr, filter="Lovelace"), key=lambda u: u["Lovelace"]
                )
                for utxo in ada_utxos:
                    selected.append(utxo)
                    input_lovelace += utxo["Lovelace"]
                    min_fee = draft_fee()
                    if input_lovelace > min_fee + min_utxo_ret:
                        break
            if input_lovelace < min_fee + min_utxo_ret:
                raise NodeCLIError(
                    f"Transaction failed due to insufficient funds. Account {payment_addr} "
                    "needs an additional ADA-only UTxO."
                )
            utxo_amt = input_lovelace - min_fee
            if not return_tokens and utxo_amt < min_utxo:
                min_fee, utxo_amt = input_lovelace, 0  # too little to return: goes to the fee
            outs = _tx_out(payment_addr, utxo_amt, return_tokens) if utxo_amt > 0 else []
            self._build_raw([*_tx_ins(selected), *outs, *extra], ttl, min_fee, tx_raw_file)
        finally:
            if cleanup:
                self._cleanup_file(tx_draft_file)
        return str(tx_raw_file)

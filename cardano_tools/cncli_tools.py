"""Wrapper around ``cncli`` (https://github.com/cardano-community/cncli).

Same rules as :mod:`cardano_tools.cli_tools`: commands run as argument lists
(never through a shell), nothing in ``os.environ`` is changed, and every
failure raises :class:`CncliError`. cncli reports failures as JSON on stdout
(``{"status": "error", "errorMessage": ...}``) and exits 1; argument errors
go to stderr; and it can crash outright (6.8.3 segfaults when it has to resolve
a remote host name). All three raise.

Typical leader-log workflow::

    cncli = Cncli(cncli_bin, db, byron_genesis, shelley_genesis,
                  network="--testnet-magic 1")
    cncli.sync("127.0.0.1", 3001)          # until the DB is at the tip
    log = cncli.leaderlog(pool_id, ledger_set="next", socket_path=socket,
                          vrf_skey_file=vrf_skey)

The stake comes from ``cncli pool-stake``. The released cncli 6.8.3 cannot
read it from cardano-node 11 (fixed on cncli main, not yet released); until
then pass it in from :meth:`cardano_tools.NodeCLI.stake_snapshot`::

    pool_stake, active_stake = node.stake_snapshot(pool_id).for_ledger_set("next")
    log = cncli.leaderlog(pool_id, pool_stake, active_stake, "next",
                          vrf_skey_file=vrf_skey)
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import os
import re
import signal
import socket
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import EllipsisType
from typing import IO, Any, Literal

from .cli_tools import _normalize_network, pool_id_to_hex

PathLike = str | os.PathLike[str]

#: The cncli release this module is tested against.
LATEST_SUPPORTED_CNCLI_VERSION = "6.8.3"
#: Default subprocess timeout in seconds (sync and leaderlog have none by default).
DEFAULT_TIMEOUT = 60.0
#: Network magic of mainnet (cncli's default).
MAINNET_MAGIC = 764824073

LedgerSet = Literal["prev", "current", "next"]
SnapshotName = Literal["mark", "set", "go"]

#: The ledger snapshot whose stake a leader log for each ledger set uses.
LEDGER_SET_SNAPSHOT: dict[str, SnapshotName] = {"next": "mark", "current": "set", "prev": "go"}

_NOT_SYNCED_MARKER = "db not fully synced"
_VERIFY_FAILED_MARKER = "verification failed"
_HEX = re.compile(r"[0-9a-f]+")

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Results and errors
# --------------------------------------------------------------------------- #
class CncliError(Exception):
    """``cncli`` failed or reported an error.

    Attributes
    ----------
    cli_args:
        The argv that was run (or ``[]`` for errors raised before running).
    returncode:
        Exit code; negative when the process was killed by a signal.
    error_message:
        cncli's ``errorMessage``, if it printed one.
    stderr:
        Standard error (argument errors, crash output).
    """

    def __init__(
        self,
        args: Sequence[str] | str,
        returncode: int | None = None,
        error_message: str = "",
        stderr: str = "",
    ) -> None:
        if isinstance(args, str):
            super().__init__(args)
            self.cli_args: list[str] = []
        else:
            self.cli_args = list(args)
            super().__init__(_describe(returncode, error_message, stderr))
        self.returncode = returncode
        self.error_message = error_message
        self.stderr = stderr


class CncliDbNotSynced(CncliError):
    """The cncli database is not at the chain tip (``cncli sync`` must catch up)."""


def _describe(returncode: int | None, error_message: str, stderr: str) -> str:
    if returncode is not None and returncode < 0:
        try:
            name = signal.Signals(-returncode).name
        except ValueError:
            name = f"signal {-returncode}"
        head = f"cncli was killed by {name}"
    else:
        head = f"cncli exited with code {returncode}"
    detail = error_message or next((ln for ln in stderr.splitlines() if ln.strip()), "")
    return f"{head}: {detail.strip()[:300]}" if detail else head


def _error_message(stdout: str) -> str:
    """cncli's ``errorMessage`` from JSON stdout, or "" if there is none."""
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        return ""
    return str(data.get("errorMessage", "")) if isinstance(data, dict) else ""


@dataclass(frozen=True)
class CncliResult:
    """The outcome of one ``cncli`` invocation."""

    args: list[str]
    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class PingResult:
    host: str
    port: int
    network_protocol_version: int
    connect_ms: int
    handshake_ms: int
    duration_ms: int


@dataclass(frozen=True)
class AssignedSlot:
    no: int
    slot: int
    slot_in_epoch: int
    time: datetime  # timezone-aware, in the leaderlog's ``tz`` (UTC by default)


@dataclass(frozen=True)
class LeaderLog:
    epoch: int
    epoch_nonce: str
    consensus: str
    pool_id: str
    sigma: float
    active_stake: int
    total_active_stake: int
    d: float
    f: float
    epoch_slots: int
    epoch_slots_ideal: float
    max_performance: float
    assigned_slots: list[AssignedSlot]

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> LeaderLog:
        slots = sorted(
            (
                AssignedSlot(
                    no=int(s["no"]),
                    slot=int(s["slot"]),
                    slot_in_epoch=int(s["slotInEpoch"]),
                    time=datetime.fromisoformat(s["at"]),
                )
                for s in data.get("assignedSlots", [])
            ),
            key=lambda s: s.slot,
        )
        return cls(
            epoch=int(data["epoch"]),
            epoch_nonce=str(data["epochNonce"]),
            consensus=str(data.get("consensus", "")),
            pool_id=str(data["poolId"]),
            sigma=float(data["sigma"]),
            active_stake=int(data["activeStake"]),
            total_active_stake=int(data["totalActiveStake"]),
            d=float(data["d"]),
            f=float(data["f"]),
            epoch_slots=int(data["epochSlots"]),
            epoch_slots_ideal=float(data["epochSlotsIdeal"]),
            max_performance=float(data["maxPerformance"]),
            assigned_slots=slots,
        )


@dataclass(frozen=True)
class ValidatedBlock:
    """A block found in the cncli database by ``cncli validate``."""

    block_number: int
    slot: int
    hash: str
    prev_hash: str
    pool_id: str  # hex
    leader_vrf: str
    orphaned: bool

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ValidatedBlock:
        return cls(
            block_number=int(data["block_number"]),
            slot=int(data["slot_number"]),
            hash=str(data["hash"]),
            prev_hash=str(data["prev_hash"]),
            pool_id=str(data["pool_id"]),
            leader_vrf=str(data["leader_vrf"]),
            orphaned=data.get("status") == "orphaned",
        )


@dataclass(frozen=True)
class PoolStakes:
    """Per-pool stake in one ledger snapshot (``cncli pool-stake``), in lovelace."""

    name: str  # "mark", "set" or "go"
    total: int  # total active stake in the snapshot
    pools: dict[str, int]  # hex pool ID -> stake; pools with zero stake are absent

    @classmethod
    def from_csv(cls, name: str, text: str) -> PoolStakes:
        """Parse cncli's ``<pool hex>,<stake>,<total>,`` lines."""
        pools: dict[str, int] = {}
        totals: set[int] = set()
        for lineno, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            fields = line.rstrip(",").split(",")
            if len(fields) != 3 or not _HEX.fullmatch(fields[0]):
                raise CncliError(f"Unexpected pool-stake line {lineno}: {line[:120]!r}")
            pools[fields[0]] = int(fields[1])
            totals.add(int(fields[2]))
        if len(totals) > 1:
            raise CncliError(f"pool-stake output has inconsistent totals: {sorted(totals)}")
        return cls(name=name, total=totals.pop() if totals else 0, pools=pools)

    def stake_of(self, pool_id: str) -> int:
        """Stake of one pool (hex or bech32 ID); 0 if it has none in this snapshot."""
        return self.pools.get(pool_id_to_hex(pool_id), 0)


@dataclass(frozen=True)
class Block:
    """A block from ``cncli dump-block``.

    ``era`` is the hard-fork-combinator tag (0 Byron EBB, 1 Byron, 2 Shelley,
    3 Allegra, 4 Mary, 5 Alonzo, 6 Babbage, 7 Conway). The header fields are
    parsed for Shelley and later blocks and are None for Byron.
    """

    cbor: bytes
    era: int
    block_number: int | None
    slot: int | None
    prev_hash: str | None
    hash: str | None  # blake2b-256 of the header

    @property
    def cbor_hex(self) -> str:
        return self.cbor.hex()

    @classmethod
    def from_cbor(cls, cbor: bytes) -> Block:
        try:
            pos, major, length = _cbor_head(cbor, 0)
            if major != 4 or length != 2:
                raise ValueError("expected [era, block]")
            pos, major, era = _cbor_head(cbor, pos)
            if major != 0:
                raise ValueError("expected an era tag")
            if era < 2:  # Byron: different layout, not parsed
                return cls(cbor, era, None, None, None, None)
            pos, major, _ = _cbor_head(cbor, pos)  # block
            if major != 4:
                raise ValueError("expected a block array")
            header_start = pos
            header_end = _cbor_skip(cbor, header_start)
            pos, major, _ = _cbor_head(cbor, header_start)  # header = [body, signature]
            pos, major, _ = _cbor_head(cbor, pos)  # header body
            if major != 4:
                raise ValueError("expected a header body array")
            pos, _, block_number = _cbor_head(cbor, pos)
            pos, _, slot = _cbor_head(cbor, pos)
            pos, major, size = _cbor_head(cbor, pos)
            if major == 2:
                prev_hash: str | None = cbor[pos : pos + size].hex()
            elif major == 7:  # null: first block after genesis
                prev_hash = None
            else:
                raise ValueError("unexpected prev_hash type")
        except (IndexError, ValueError) as exc:
            raise CncliError(f"Could not parse block CBOR: {exc}") from exc
        block_hash = hashlib.blake2b(cbor[header_start:header_end], digest_size=32).hexdigest()
        return cls(cbor, era, block_number, slot, prev_hash, block_hash)


def _cbor_head(buf: bytes, pos: int) -> tuple[int, int, int]:
    """Read one CBOR head: (position after it, major type, argument). -1 = indefinite."""
    initial = buf[pos]
    major, info = initial >> 5, initial & 0x1F
    pos += 1
    if info < 24:
        return pos, major, info
    if info in (24, 25, 26, 27):
        size = 1 << (info - 24)
        return pos + size, major, int.from_bytes(buf[pos : pos + size], "big")
    if info == 31 and major in (2, 3, 4, 5, 7):
        return pos, major, -1
    raise ValueError(f"unsupported CBOR head 0x{initial:02x}")


def _cbor_skip(buf: bytes, pos: int) -> int:
    """Position just after the CBOR item starting at ``pos``."""
    pos, major, arg = _cbor_head(buf, pos)
    if major in (0, 1):
        return pos
    if major == 7:
        if arg == -1:
            raise ValueError("unexpected break")
        return pos
    if major in (2, 3):
        if arg != -1:
            return pos + arg
        while buf[pos] != 0xFF:
            pos = _cbor_skip(buf, pos)
        return pos + 1
    if major == 6:  # tag: skip the tagged item
        return _cbor_skip(buf, pos)
    items = arg * (2 if major == 5 else 1)
    if arg != -1:
        for _ in range(items):
            pos = _cbor_skip(buf, pos)
        return pos
    while buf[pos] != 0xFF:
        pos = _cbor_skip(buf, pos)
    return pos + 1


def genesis_hash(genesis_file: PathLike) -> str:
    """Blake2b-256 of a genesis file's bytes (the ``ShelleyGenesisHash`` in node configs)."""
    return hashlib.blake2b(Path(genesis_file).read_bytes(), digest_size=32).hexdigest()


def _check_hex(name: str, value: str) -> str:
    if not isinstance(value, str) or not _HEX.fullmatch(value):
        raise ValueError(f"{name} must be lowercase hex, got {value!r}")
    return value


# --------------------------------------------------------------------------- #
# Cncli
# --------------------------------------------------------------------------- #
class Cncli:
    """Run ``cncli`` commands against one database and network.

    Parameters
    ----------
    binary_path:
        Path to the ``cncli`` executable.
    db:
        The cncli database file (SQLite by default; see ``use_redb``).
    byron_genesis, shelley_genesis:
        The network's genesis files (needed by status, nonce, leaderlog,
        sendslots; the Shelley one also gives the sync genesis hash).
    network:
        ``"--mainnet"`` (default) or ``"--testnet-magic N"`` (string or list),
        the same notation as :class:`~cardano_tools.NodeCLI`.
    shelley_transition_epoch:
        Passed through when set; cncli guesses it from the genesis files otherwise.
    use_redb:
        Use the redb database backend for ``sync``.
    timeout:
        Default timeout (seconds) for short commands.
    check_version:
        Log a warning if the binary is not the tested version.
    """

    def __init__(
        self,
        binary_path: PathLike,
        db: PathLike,
        byron_genesis: PathLike | None = None,
        shelley_genesis: PathLike | None = None,
        *,
        network: str | Sequence[str] = "--mainnet",
        shelley_transition_epoch: int | None = None,
        use_redb: bool = False,
        timeout: float = DEFAULT_TIMEOUT,
        check_version: bool = True,
    ) -> None:
        self.cli = str(binary_path)
        self.db = Path(db)
        self.byron_genesis = None if byron_genesis is None else Path(byron_genesis)
        self.shelley_genesis = None if shelley_genesis is None else Path(shelley_genesis)
        net = _normalize_network(network)
        self.network_magic = MAINNET_MAGIC if net == ["--mainnet"] else int(net[1])
        self.shelley_transition_epoch = shelley_transition_epoch
        self.use_redb = use_redb
        self.timeout = timeout
        self.logger = logging.getLogger(__name__)
        if check_version:
            self._check_version()

    @property
    def is_mainnet(self) -> bool:
        return self.network_magic == MAINNET_MAGIC

    # ------------------------------------------------------------ execution
    def _run(
        self,
        args: Sequence[str | os.PathLike[str]],
        *,
        timeout: float | EllipsisType | None = ...,
        input: str | None = None,
    ) -> CncliResult:
        """Run cncli; raise CncliError on a non-zero exit, a signal or a timeout."""
        argv = [self.cli, *(str(a) for a in args)]
        timeout = self.timeout if timeout is ... else timeout
        self.logger.debug("CMD: %s", argv)
        try:
            proc = subprocess.run(
                argv, capture_output=True, text=True, timeout=timeout, input=input
            )
        except subprocess.TimeoutExpired as exc:
            raise CncliError(argv, -1, f"Timed out after {timeout} s") from exc
        except OSError as exc:
            raise CncliError(argv, 127, f"Could not run {argv[0]}: {exc}") from exc
        result = CncliResult(argv, proc.returncode, proc.stdout.strip(), proc.stderr.strip())
        if proc.returncode != 0:
            message = _error_message(result.stdout)
            cls = CncliDbNotSynced if _NOT_SYNCED_MARKER in message else CncliError
            raise cls(argv, proc.returncode, message, result.stderr)
        return result

    def _run_json(self, args: Sequence[str | os.PathLike[str]], **kwargs: Any) -> dict[str, Any]:
        result = self._run(args, **kwargs)
        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise CncliError(
                result.args, result.returncode, f"Unparseable output: {result.stdout[:200]}"
            ) from exc
        if not isinstance(data, dict):
            raise CncliError(result.args, result.returncode, f"Unexpected output: {data!r}")
        if data.get("status") == "error":  # in case a future version exits 0
            message = str(data.get("errorMessage", ""))
            cls = CncliDbNotSynced if _NOT_SYNCED_MARKER in message else CncliError
            raise cls(result.args, result.returncode, message, result.stderr)
        return data

    def _check_version(self) -> None:
        try:
            found = self.version()
        except CncliError as exc:
            self.logger.warning("Could not determine the cncli version: %s", exc)
            return
        if found != LATEST_SUPPORTED_CNCLI_VERSION:
            self.logger.warning(
                "cncli %s is not the tested version (%s).", found, LATEST_SUPPORTED_CNCLI_VERSION
            )

    def _genesis_args(self) -> list[str]:
        if self.byron_genesis is None or self.shelley_genesis is None:
            raise ValueError("This command needs byron_genesis and shelley_genesis.")
        args = ["--byron-genesis", str(self.byron_genesis),
                "--shelley-genesis", str(self.shelley_genesis)]  # fmt: skip
        if self.shelley_transition_epoch is not None:
            args += ["--shelley-transition-epoch", str(int(self.shelley_transition_epoch))]
        return args

    @staticmethod
    def _ledger_args(ledger_set: LedgerSet | None, epoch: int | None) -> list[str]:
        if epoch is not None:
            return ["--epoch", str(int(epoch))]
        if ledger_set not in ("prev", "current", "next"):
            raise ValueError(f"ledger_set must be 'prev', 'current' or 'next', not {ledger_set!r}")
        return ["--ledger-set", ledger_set]

    @staticmethod
    def _vrf_skey(
        vrf_skey_file: PathLike | None, vrf_skey_text: str | None
    ) -> tuple[str, str | None]:
        """(path argument, stdin). Key text goes to stdin only, never argv or files."""
        if (vrf_skey_file is None) == (vrf_skey_text is None):
            raise ValueError("Pass exactly one of vrf_skey_file or vrf_skey_text.")
        if vrf_skey_text is not None:
            return "/dev/stdin", vrf_skey_text
        return str(vrf_skey_file), None

    @staticmethod
    def resolve_host(host: str) -> str:
        """Return ``host`` as an IP address, resolving names in Python.

        cncli 6.8.3 crashes (SIGSEGV) resolving remote names, so the wrapper
        resolves them first. ``localhost`` and IP addresses pass through.
        """
        if host == "localhost":
            return host
        try:
            ipaddress.ip_address(host)
            return host
        except ValueError:
            pass
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise CncliError(f"Could not resolve {host!r}: {exc}") from exc
        infos.sort(key=lambda info: info[0] != socket.AF_INET)  # prefer IPv4
        return str(infos[0][4][0])

    # -------------------------------------------------------------- commands
    def version(self) -> str:
        """The cncli version, e.g. ``"6.8.3"``."""
        out = self._run(["--version"]).stdout.split()
        if len(out) < 2 or not out[1].startswith("v"):
            raise CncliError(f"Unexpected cncli --version output: {' '.join(out)[:100]}")
        return out[1][1:]

    def ping(
        self, host: str, port: int = 3001, *, timeout_seconds: int = 2, resolve: bool = True
    ) -> PingResult:
        """Handshake with a node (node-to-node protocol); raise CncliError if it fails."""
        target = self.resolve_host(host) if resolve else host
        data = self._run_json(
            ["ping", "--host", target, "--port", str(int(port)),
             "--network-magic", str(self.network_magic),
             "--timeout-seconds", str(int(timeout_seconds))],
            timeout=self.timeout + timeout_seconds,
        )  # fmt: skip
        return PingResult(
            host=str(data["host"]),
            port=int(data["port"]),
            network_protocol_version=int(data["networkProtocolVersion"]),
            connect_ms=int(data["connectDurationMs"]),
            handshake_ms=int(data["handshakeDurationMs"]),
            duration_ms=int(data["durationMs"]),
        )

    def sync_argv(
        self,
        host: str,
        port: int = 3001,
        *,
        resolve: bool = True,
        service: bool = True,
    ) -> list[str]:
        """The full ``cncli sync`` command line, binary first.

        This is exactly what :meth:`sync` (``service=False``, which adds
        ``--no-service``) and :meth:`start_sync` (``service=True``) run, for
        callers that supervise cncli themselves. ``resolve`` resolves ``host``
        in Python first (see :meth:`resolve_host`).
        """
        return [self.cli, *self._sync_args(host, port, resolve, service)]

    def _sync_args(self, host: str, port: int, resolve: bool, service: bool = True) -> list[str]:
        if self.shelley_genesis is None:
            raise ValueError("sync needs shelley_genesis (for the genesis hash).")
        args = ["sync", "--host", self.resolve_host(host) if resolve else host,
                "--port", str(int(port)), "--network-magic", str(self.network_magic),
                "--shelley-genesis-hash", genesis_hash(self.shelley_genesis),
                "--db", str(self.db)]  # fmt: skip
        if self.use_redb:
            args.append("--use-redb")
        if not service:
            args.append("--no-service")
        return args

    def sync(
        self,
        host: str,
        port: int = 3001,
        *,
        resolve: bool = True,
        timeout: float | None = None,
    ) -> None:
        """Sync the database from a node until it reaches the tip, then return.

        Runs ``cncli sync --no-service``. No timeout by default (a first sync
        takes a long time). Raises CncliError if the sync fails.
        """
        self._run(self._sync_args(host, port, resolve, service=False), timeout=timeout)

    def start_sync(
        self,
        host: str,
        port: int = 3001,
        *,
        resolve: bool = True,
        log_file: PathLike | None = None,
        stdout: int | IO[bytes] | None = None,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.Popen[bytes]:
        """Start ``cncli sync`` as a long-running follower and return the process.

        Output (stdout and stderr together) goes to ``log_file``, or to
        ``stdout`` (``subprocess.PIPE`` or an open binary file, passed to
        :class:`subprocess.Popen` as is), or is discarded if neither is given.
        Giving both raises ValueError. ``env`` adds to (or overrides) this
        process's environment for the child, e.g. ``{"NO_COLOR": "1"}``: cncli
        colours its log even when the output is not a terminal.

        The caller owns the process: stop it with ``proc.terminate()`` and
        ``proc.wait()``. With ``stdout=subprocess.PIPE``, keep reading
        ``proc.stdout`` or cncli blocks once the pipe is full.
        """
        if log_file is not None and stdout is not None:
            raise ValueError("Give log_file or stdout, not both.")
        argv = self.sync_argv(host, port, resolve=resolve)
        self.logger.debug("CMD: %s", argv)
        child_env = {**os.environ, **env} if env is not None else None
        if log_file is not None:
            out: int | IO[bytes] = open(log_file, "ab")  # noqa: SIM115
        else:
            out = stdout if stdout is not None else subprocess.DEVNULL
        try:
            return subprocess.Popen(argv, stdout=out, stderr=subprocess.STDOUT, env=child_env)
        except OSError as exc:
            raise CncliError(argv, 127, f"Could not run {argv[0]}: {exc}") from exc
        finally:
            if log_file is not None:
                out.close()  # type: ignore[union-attr]  # the child keeps its own descriptor

    def status(self) -> None:
        """Raise :class:`CncliDbNotSynced` unless the database is at the tip.

        Other problems (e.g. a missing database) raise :class:`CncliError`.
        """
        self._run_json(["status", "--db", str(self.db), *self._genesis_args()])

    def is_synced(self) -> bool:
        """True if the database is at the tip, False if it is behind."""
        try:
            self.status()
        except CncliDbNotSynced:
            return False
        return True

    def validate(self, block_hash: str) -> ValidatedBlock:
        """Look up a (full or partial) block hash in the database.

        ``orphaned`` is True if the block is not on the selected chain. Raises
        CncliError ("Block not found") if the database does not have it.
        """
        _check_hex("block_hash", block_hash)
        data = self._run_json(["validate", "--db", str(self.db), "--hash", block_hash])
        return ValidatedBlock.from_json(data)

    def nonce(
        self,
        ledger_set: LedgerSet | None = "current",
        *,
        epoch: int | None = None,
        extra_entropy: str | None = None,
        consensus: str | None = None,
    ) -> str:
        """The epoch nonce (hex) for ``ledger_set``, or for ``epoch`` if given."""
        args = ["nonce", "--db", str(self.db), *self._genesis_args(),
                *self._ledger_args(ledger_set, epoch)]  # fmt: skip
        if extra_entropy is not None:
            args += ["--extra-entropy", _check_hex("extra_entropy", extra_entropy)]
        if consensus is not None:
            args += ["--consensus", consensus]
        out = self._run(args).stdout
        if not _HEX.fullmatch(out):
            raise CncliError(f"Unexpected cncli nonce output: {out[:200]}")
        return out

    def leaderlog(
        self,
        pool_id: str,
        pool_stake: int | None = None,
        active_stake: int | None = None,
        ledger_set: LedgerSet | None = "current",
        *,
        socket_path: PathLike | None = None,
        epoch: int | None = None,
        vrf_skey_file: PathLike | None = None,
        vrf_skey_text: str | None = None,
        tz: str = "UTC",
        consensus: str | None = None,
        d: str | float | None = None,
        nonce: str | None = None,
        extra_entropy: str | None = None,
        timeout: float | None = None,
    ) -> LeaderLog:
        """Compute the pool's leader slots with cncli.

        ``pool_id`` may be hex or bech32 (cncli needs hex; converted here).

        Stake (lovelace) must come from the snapshot that matches ``ledger_set``.
        Either pass ``socket_path`` and the wrapper gets it with
        :meth:`leaderlog_stake` (``cncli pool-stake``), or pass ``pool_stake``
        and ``active_stake`` yourself, e.g. from
        :meth:`cardano_tools.NodeCLI.stake_snapshot` while the released cncli
        cannot read stake from cardano-node 11 (see :meth:`pool_stake`).

        ``vrf_skey_text`` is passed on stdin, never in argv or a file.
        ``tz`` defaults to UTC (cncli's own default is America/Los_Angeles).
        Raises :class:`CncliDbNotSynced` if the database is behind.
        """
        key_arg, stdin = self._vrf_skey(vrf_skey_file, vrf_skey_text)
        pool_hex = pool_id_to_hex(pool_id)
        if pool_stake is None and active_stake is None:
            if socket_path is None:
                raise ValueError("Pass socket_path, or pool_stake and active_stake.")
            if epoch is not None:
                raise ValueError(
                    "With epoch=, pass pool_stake and active_stake for that epoch's snapshot."
                )
            pool_stake, active_stake = self.leaderlog_stake(
                socket_path, pool_hex, ledger_set or "current"
            )
        elif pool_stake is None or active_stake is None:
            raise ValueError("Pass both pool_stake and active_stake, or neither.")
        if int(pool_stake) < 0 or int(active_stake) <= 0:
            raise ValueError("pool_stake must be >= 0 and active_stake > 0 (lovelace).")
        args = ["leaderlog", "--db", str(self.db), *self._genesis_args(),
                "--pool-id", pool_hex, "--pool-vrf-skey", key_arg,
                "--pool-stake", str(int(pool_stake)), "--active-stake", str(int(active_stake)),
                "--tz", tz, *self._ledger_args(ledger_set, epoch)]  # fmt: skip
        if consensus is not None:
            args += ["--consensus", consensus]
        if d is not None:
            args += ["--d", str(d)]
        if nonce is not None:
            args += ["--nonce", _check_hex("nonce", nonce)]
        if extra_entropy is not None:
            args += ["--extra-entropy", _check_hex("extra_entropy", extra_entropy)]
        return LeaderLog.from_json(self._run_json(args, timeout=timeout, input=stdin))

    # ------------------------------------------------- pooltool and signing
    def challenge(self, domain: str) -> str:
        """A random nonce (hex) for a domain-ownership challenge."""
        return str(self._run_json(["challenge", "--domain", domain])["nonce"])

    def sign(
        self,
        domain: str,
        nonce: str,
        *,
        vrf_skey_file: PathLike | None = None,
        vrf_skey_text: str | None = None,
    ) -> str:
        """Sign a challenge nonce with the pool's VRF key; return the signature (hex)."""
        key_arg, stdin = self._vrf_skey(vrf_skey_file, vrf_skey_text)
        data = self._run_json(
            ["sign", "--pool-vrf-skey", key_arg, "--domain", domain,
             "--nonce", _check_hex("nonce", nonce)],
            input=stdin,
        )  # fmt: skip
        return str(data["signature"])

    def verify(
        self,
        domain: str,
        nonce: str,
        signature: str,
        vrf_vkey_file: PathLike,
        vrf_vkey_hash: str,
    ) -> bool:
        """True if ``signature`` is valid; False if the VRF proof does not verify.

        A ``vrf_vkey_hash`` that does not match the key raises CncliError.
        """
        try:
            self._run_json(
                ["verify", "--pool-vrf-vkey", str(vrf_vkey_file),
                 "--pool-vrf-vkey-hash", _check_hex("vrf_vkey_hash", vrf_vkey_hash),
                 "--domain", domain, "--nonce", _check_hex("nonce", nonce),
                 "--signature", _check_hex("signature", signature)]
            )  # fmt: skip
        except CncliError as exc:
            if _VERIFY_FAILED_MARKER in exc.error_message.lower():
                return False
            raise
        return True

    def sendslots(self, config: PathLike) -> dict[str, Any]:
        """Send the assigned-slot counts to PoolTool (``config`` holds the API key)."""
        return self._run_json(
            ["sendslots", "--db", str(self.db), *self._genesis_args(), "--config", str(config)]
        )

    def start_sendtip(
        self, config: PathLike, cardano_node: PathLike, *, log_file: PathLike | None = None
    ) -> subprocess.Popen[bytes]:
        """Start ``cncli sendtip`` (a long-running PoolTool reporter); return the process."""
        argv = [self.cli, "sendtip", "--config", str(config), "--cardano-node", str(cardano_node)]
        out = open(log_file, "ab") if log_file is not None else subprocess.DEVNULL  # noqa: SIM115
        try:
            return subprocess.Popen(argv, stdout=out, stderr=subprocess.STDOUT)
        except OSError as exc:
            raise CncliError(argv, 127, f"Could not run {argv[0]}: {exc}") from exc
        finally:
            if log_file is not None:
                out.close()

    # ----------------------------------------------------- ledger snapshots
    def pool_stake(
        self,
        socket_path: PathLike,
        name: SnapshotName = "mark",
        *,
        output_file: PathLike | None = None,
    ) -> PoolStakes:
        """Per-pool stake of one ledger snapshot (``cncli pool-stake``).

        ``output_file`` keeps cncli's CSV; by default it goes to a temporary
        file that is removed. Needs a node-local socket.

        Note: the released cncli 6.8.3 fails against cardano-node 11.1.3
        ("Unexpected array length: expected 3, got 2"). cncli's main branch
        fixed this (commit ba38163, querying the node's stake snapshots
        directly); until a release includes it, use
        :meth:`cardano_tools.NodeCLI.stake_snapshot`.
        """
        if name not in ("mark", "set", "go"):
            raise ValueError(f"name must be 'mark', 'set' or 'go', not {name!r}")
        with tempfile.TemporaryDirectory(prefix="cncli-pool-stake-") as tmp:
            out = Path(output_file) if output_file is not None else Path(tmp) / f"{name}.csv"
            self._run(
                ["pool-stake", "--socket-path", str(socket_path), *self._network_id_args(),
                 "--name", name, "--output-file", str(out)],
                timeout=None,
            )  # fmt: skip
            try:
                text = out.read_text()
            except OSError as exc:
                raise CncliError(f"cncli pool-stake wrote no output file: {exc}") from exc
        return PoolStakes.from_csv(name, text)

    def leaderlog_stake(
        self, socket_path: PathLike, pool_id: str, ledger_set: LedgerSet = "current"
    ) -> tuple[int, int]:
        """(pool stake, total active stake) for a leader log of ``ledger_set``.

        Uses the snapshot the ledger uses for that epoch: ``next`` -> mark,
        ``current`` -> set, ``prev`` -> go.
        """
        if ledger_set not in LEDGER_SET_SNAPSHOT:
            raise ValueError(f"ledger_set must be 'prev', 'current' or 'next', not {ledger_set!r}")
        pool_hex = pool_id_to_hex(pool_id)
        stakes = self.pool_stake(socket_path, LEDGER_SET_SNAPSHOT[ledger_set])
        return stakes.stake_of(pool_hex), stakes.total

    def snapshot(
        self,
        socket_path: PathLike,
        output_file: PathLike,
        name: SnapshotName = "mark",
    ) -> Path:
        """Write a stake snapshot (stake per stake address) as CSV; return the file path.

        Note: fails against cardano-node 11.1.3 with cncli 6.8.3, and still on
        cncli's main branch as of commit 0dfe519 (same decoder problem as
        :meth:`pool_stake`).
        """
        self._run(
            ["snapshot", "--socket-path", str(socket_path), *self._network_id_args(),
             "--stake-prefix", "stake" if self.is_mainnet else "stake_test",
             "--name", name, "--output-file", str(output_file)],
            timeout=None,
        )  # fmt: skip
        return Path(output_file)

    # ------------------------------------------------------------- debugging
    def dump_block(
        self,
        slot: int,
        block_hash: str,
        host: str,
        port: int = 3001,
        *,
        resolve: bool = True,
        timeout: float | EllipsisType | None = ...,
    ) -> Block:
        """Fetch the block that **follows** the point (``slot``, ``block_hash``).

        cncli intersects the chain at that point and returns the next block
        (so ``Block.prev_hash == block_hash``). Talks node-to-node to
        ``host:port``. Raises CncliError ("Intersection not found") if the
        point is not on the node's chain.
        """
        _check_hex("block_hash", block_hash)
        out = self._run(
            ["dump-block", "--host", self.resolve_host(host) if resolve else host,
             "--port", str(int(port)), "--network-magic", str(self.network_magic),
             "--intersect-slot", str(int(slot)), "--intersect-hash", block_hash],
            timeout=timeout,
        ).stdout  # fmt: skip
        try:
            cbor = bytes.fromhex(out)
        except ValueError as exc:
            raise CncliError(f"Unexpected dump-block output: {out[:200]}") from exc
        return Block.from_cbor(cbor)

    def _network_id_args(self) -> list[str]:
        return ["--network-magic", str(self.network_magic),
                "--network-id", "1" if self.is_mainnet else "0"]  # fmt: skip

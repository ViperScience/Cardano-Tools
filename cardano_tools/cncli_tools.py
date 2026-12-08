"""Wrapper around ``cncli`` (https://github.com/cardano-community/cncli).

Same rules as :mod:`cardano_tools.cli_tools`: commands run as argument lists
(never through a shell), nothing in ``os.environ`` is changed, and every
failure raises :class:`CncliError`. cncli reports failures as JSON on stdout
(``{"status": "error", "errorMessage": ...}``) and exits 1; argument errors
go to stderr; and it can crash outright (6.8.3 segfaults when it has to resolve
a remote host name). All three raise.

Typical leader-log workflow::

    node = NodeCLI(cardano_cli, socket, workdir, network="--testnet-magic 1")
    cncli = Cncli(cncli_bin, db, byron_genesis, shelley_genesis,
                  network="--testnet-magic 1")
    cncli.sync("127.0.0.1", 3001)          # until the DB is at the tip
    snap = node.stake_snapshot(pool_id)
    pool_stake, active_stake = snap.for_ledger_set("next")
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
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import EllipsisType
from typing import Any, Literal

from .cli_tools import _normalize_network, pool_id_to_hex

PathLike = str | os.PathLike[str]

#: The cncli release this module is tested against.
LATEST_SUPPORTED_CNCLI_VERSION = "6.8.3"
#: Default subprocess timeout in seconds (sync and leaderlog have none by default).
DEFAULT_TIMEOUT = 60.0
#: Network magic of mainnet (cncli's default).
MAINNET_MAGIC = 764824073

LedgerSet = Literal["prev", "current", "next"]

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

    def _sync_args(self, host: str, port: int, resolve: bool) -> list[str]:
        if self.shelley_genesis is None:
            raise ValueError("sync needs shelley_genesis (for the genesis hash).")
        args = ["sync", "--host", self.resolve_host(host) if resolve else host,
                "--port", str(int(port)), "--network-magic", str(self.network_magic),
                "--shelley-genesis-hash", genesis_hash(self.shelley_genesis),
                "--db", str(self.db)]  # fmt: skip
        if self.use_redb:
            args.append("--use-redb")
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
        self._run([*self._sync_args(host, port, resolve), "--no-service"], timeout=timeout)

    def start_sync(
        self,
        host: str,
        port: int = 3001,
        *,
        resolve: bool = True,
        log_file: PathLike | None = None,
    ) -> subprocess.Popen[bytes]:
        """Start ``cncli sync`` as a long-running follower and return the process.

        Output goes to ``log_file`` (discarded if None). The caller owns the
        process: stop it with ``proc.terminate()`` and ``proc.wait()``.
        """
        argv = [self.cli, *self._sync_args(host, port, resolve)]
        self.logger.debug("CMD: %s", argv)
        out = open(log_file, "ab") if log_file is not None else subprocess.DEVNULL  # noqa: SIM115
        try:
            return subprocess.Popen(argv, stdout=out, stderr=subprocess.STDOUT)
        except OSError as exc:
            raise CncliError(argv, 127, f"Could not run {argv[0]}: {exc}") from exc
        finally:
            if log_file is not None:
                out.close()  # the child keeps its own descriptor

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

    def validate(self, block_hash: str) -> dict[str, Any]:
        """Check a (full or partial) block hash against the database's chain.

        Returns cncli's JSON (``status``, ``block_number``, ``slot_number``, ...).
        """
        _check_hex("block_hash", block_hash)
        return self._run_json(["validate", "--db", str(self.db), "--hash", block_hash])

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
        pool_stake: int,
        active_stake: int,
        ledger_set: LedgerSet | None = "current",
        *,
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
        ``pool_stake`` and ``active_stake`` (lovelace) must come from the
        snapshot that matches ``ledger_set``: see
        :meth:`cardano_tools.NodeCLI.stake_snapshot` and
        :meth:`~cardano_tools.cli_tools.StakeSnapshot.for_ledger_set`.
        ``vrf_skey_text`` is passed on stdin, never in argv or a file.
        ``tz`` defaults to UTC (cncli's own default is America/Los_Angeles).
        Raises :class:`CncliDbNotSynced` if the database is behind.
        """
        if int(pool_stake) < 0 or int(active_stake) <= 0:
            raise ValueError("pool_stake must be >= 0 and active_stake > 0 (lovelace).")
        key_arg, stdin = self._vrf_skey(vrf_skey_file, vrf_skey_text)
        args = ["leaderlog", "--db", str(self.db), *self._genesis_args(),
                "--pool-id", pool_id_to_hex(pool_id), "--pool-vrf-skey", key_arg,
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
    def snapshot(
        self,
        socket_path: PathLike,
        output_file: PathLike,
        name: Literal["mark", "set", "go"] = "mark",
    ) -> Path:
        """Write a stake snapshot (per stake address) as CSV; return the file path.

        Note: cncli 6.8.3 fails against cardano-node 11.1.3 ("Unexpected array
        length"); use :meth:`cardano_tools.NodeCLI.stake_snapshot` for leader logs.
        """
        self._run(
            ["snapshot", "--socket-path", str(socket_path), *self._network_id_args(),
             "--stake-prefix", "stake" if self.is_mainnet else "stake_test",
             "--name", name, "--output-file", str(output_file)],
            timeout=None,
        )  # fmt: skip
        return Path(output_file)

    def pool_stake(
        self,
        socket_path: PathLike,
        output_file: PathLike,
        name: Literal["mark", "set", "go"] = "mark",
    ) -> Path:
        """Write the per-pool stake of a snapshot as CSV; return the file path.

        Same node-compatibility note as :meth:`snapshot`.
        """
        self._run(
            ["pool-stake", "--socket-path", str(socket_path), *self._network_id_args(),
             "--name", name, "--output-file", str(output_file)],
            timeout=None,
        )  # fmt: skip
        return Path(output_file)

    def _network_id_args(self) -> list[str]:
        return ["--network-magic", str(self.network_magic),
                "--network-id", "1" if self.is_mainnet else "0"]  # fmt: skip

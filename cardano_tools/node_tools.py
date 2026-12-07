"""Start and stop a cardano-node process."""

from __future__ import annotations

import logging
import os
import signal
import subprocess

PathLike = str | os.PathLike[str]


class CardanoNodeError(Exception):
    pass


class CardanoNode:
    """Start and stop a ``cardano-node run`` process (relay or block producer)."""

    def __init__(
        self,
        binary: PathLike,
        topology: PathLike,
        database_path: PathLike,
        socket_path: PathLike,
        config: PathLike,
        port: int = 3001,
        host_addr: str | None = None,
        kes_key: PathLike | None = None,
        vrf_key: PathLike | None = None,
        cert: PathLike | None = None,
        show_output: bool = False,
    ) -> None:
        self.logger = logging.getLogger(__name__)
        self.binary = binary
        self.topology = topology
        self.db_path = database_path
        self.socket_path = socket_path
        self.port = port
        self.config = config
        self.host_addr = host_addr
        self.kes_key = kes_key
        self.vrf_key = vrf_key
        self.cert = cert
        self.process: subprocess.Popen[bytes] | None = None
        self.show_output = show_output

    def command(self, mode: str = "relay") -> list[str]:
        """The ``cardano-node run`` argument list for ``mode`` ("relay" or "pool")."""
        args = [
            str(self.binary), "run",
            "--topology", str(self.topology),
            "--database-path", str(self.db_path),
            "--socket-path", str(self.socket_path),
            "--port", str(self.port),
            "--config", str(self.config),
        ]  # fmt: skip
        if self.host_addr is not None:
            args += ["--host-addr", str(self.host_addr)]
        if mode.lower() == "pool":
            if None in (self.kes_key, self.vrf_key, self.cert):
                raise CardanoNodeError("Pool mode needs kes_key, vrf_key and cert.")
            args += [
                "--shelley-kes-key", str(self.kes_key),
                "--shelley-vrf-key", str(self.vrf_key),
                "--shelley-operational-certificate", str(self.cert),
            ]  # fmt: skip
        elif mode.lower() != "relay":
            raise CardanoNodeError(f"Unknown mode {mode!r} (use 'relay' or 'pool').")
        return args

    def start(self, mode: str = "relay") -> None:
        """Start the cardano-node (default relay mode)."""
        if self.process is not None and self.process.poll() is None:
            raise CardanoNodeError("The node is already running.")
        args = self.command(mode)
        self.logger.debug("CMD: %s", args)
        output = None if self.show_output else subprocess.DEVNULL
        self.process = subprocess.Popen(args, stdout=output, stderr=output)

    def stop(self, timeout: float | None = None) -> int | None:
        """Stop the node with SIGINT (graceful shutdown) and wait for it to exit.

        Returns the exit code, or None if the node was not running.
        """
        if self.process is None:
            return None
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)
        return self.process.wait(timeout=timeout)

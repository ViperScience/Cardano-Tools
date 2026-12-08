"""Unit-test harness: a fake cardano-cli replaying real CLI output."""

from __future__ import annotations

import json
import stat
import sys
from pathlib import Path
from typing import Any

import pytest

from cardano_tools import NodeCLI

FIXTURES = Path(__file__).parent / "fixtures"
FAKE_CLI = FIXTURES / "bin" / "fake_cardano_cli.py"
SOCKET = "/run/cardano/socket dir/node.socket"
NETWORK = ["--testnet-magic", "1"]


def fixture_text(name: str, ext: str = "stdout") -> str:
    return (FIXTURES / "cli" / f"{name}.{ext}").read_text()


class FakeCli:
    """Controls the fake cardano-cli for one test."""

    def __init__(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        name: str = "cardano-cli",
        fixtures: Path | None = None,
    ) -> None:
        # A directory with spaces, so every test also exercises argv handling.
        bindir = tmp_path / "bin dir"
        bindir.mkdir(exist_ok=True)
        self.path = bindir / name
        self.path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_CLI}" "$@"\n')
        self.path.chmod(self.path.stat().st_mode | stat.S_IXUSR)
        self.scenario = tmp_path / "scenario.json"
        self.log = tmp_path / "calls.jsonl"
        self.rules: list[dict[str, Any]] = []
        self._write()
        monkeypatch.setenv("FAKE_CLI_SCENARIO", str(self.scenario))
        monkeypatch.setenv("FAKE_CLI_LOG", str(self.log))
        if fixtures is not None:
            monkeypatch.setenv("FAKE_CLI_FIXTURES", str(fixtures))

    def _write(self) -> None:
        self.scenario.write_text(json.dumps({"rules": self.rules}))

    def on(self, *match: str, first: bool = False, **response: Any) -> FakeCli:
        """Add a rule; earlier rules win (``first=True`` puts it before all others).

        ``response`` keys: fixture, stdout, stderr, rc, write.
        """
        rule = {"match": list(match), **response}
        if first:
            self.rules.insert(0, rule)
        else:
            self.rules.append(rule)
        self._write()
        return self

    def calls(self) -> list[dict[str, Any]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def argvs(self) -> list[list[str]]:
        return [c["argv"] for c in self.calls()]

    def clear_calls(self) -> None:
        self.log.unlink(missing_ok=True)


@pytest.fixture
def fake_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeCli:
    cli = FakeCli(tmp_path, monkeypatch)
    cli.on("--version", fixture="version")
    return cli


@pytest.fixture
def working_dir(tmp_path: Path) -> Path:
    path = tmp_path / "work dir"
    path.mkdir()
    return path


@pytest.fixture
def node(fake_cli: FakeCli, working_dir: Path) -> NodeCLI:
    """A NodeCLI on preprod wired to the fake CLI (version call already made)."""
    cli = NodeCLI(fake_cli.path, SOCKET, working_dir, network="--testnet-magic 1")
    fake_cli.clear_calls()
    return cli

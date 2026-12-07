#!/usr/bin/env python3
"""A fake ``cardano-cli`` for unit tests.

Behavior comes from the JSON file named by ``FAKE_CLI_SCENARIO``::

    {"rules": [
        {"match": ["query", "tip"],          # tokens that must appear in argv, in order
         "fixture": "query_tip",             # replay tests/fixtures/cli/query_tip.{stdout,stderr,rc}
         "stdout": "...", "stderr": "...", "rc": 0,   # or literal output (overrides fixture)
         "write": {"--out-file": "text"}}    # write text to the path following a flag
    ]}

The first matching rule wins; no match exits 99. Every call is appended as one
JSON line to ``FAKE_CLI_LOG``: argv, the ``CARDANO_NODE_SOCKET_PATH`` it saw,
and stdin (read only when ``/dev/stdin`` appears in argv).
"""

import json
import os
import sys
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent.parent / "cli"


def is_subsequence(tokens, argv):
    it = iter(argv)
    return all(any(tok == arg for arg in it) for tok in tokens)


def main():
    argv = sys.argv[1:]
    stdin = sys.stdin.read() if "/dev/stdin" in argv else None
    log = os.environ.get("FAKE_CLI_LOG")
    if log:
        with open(log, "a") as fh:
            entry = {
                "argv": argv,
                "socket": os.environ.get("CARDANO_NODE_SOCKET_PATH"),
                "stdin": stdin,
            }
            fh.write(json.dumps(entry) + "\n")

    scenario = json.loads(Path(os.environ["FAKE_CLI_SCENARIO"]).read_text())
    for rule in scenario.get("rules", []):
        if not is_subsequence(rule["match"], argv):
            continue
        stdout, stderr, rc = "", "", 0
        if "fixture" in rule:
            base = FIXTURES / rule["fixture"]
            stdout = base.with_suffix(".stdout").read_text()
            stderr = base.with_suffix(".stderr").read_text()
            rc = int(base.with_suffix(".rc").read_text())
        stdout = rule.get("stdout", stdout)
        stderr = rule.get("stderr", stderr)
        rc = rule.get("rc", rc)
        for flag, content in rule.get("write", {}).items():
            if flag in argv:
                Path(argv[argv.index(flag) + 1]).write_text(content)
        sys.stdout.write(stdout)
        sys.stderr.write(stderr)
        return rc

    sys.stderr.write(f"fake cardano-cli: no rule matches {argv}\n")
    return 99


if __name__ == "__main__":
    sys.exit(main())

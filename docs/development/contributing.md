# Contributing

The project uses [uv](https://docs.astral.sh/uv/) for environments,
dependencies and builds, and [ruff](https://docs.astral.sh/ruff/) for linting
and formatting.

```sh
git clone https://gitlab.com/viperscience/cardano-tools.git
cd cardano-tools
uv sync
```

Common commands:

```sh
uv run pytest                          # unit tests (no node needed)
uv run ruff check                      # lint
uv run ruff format                     # format
uv build                               # sdist and wheel in dist/
uv run --group docs sphinx-build -W docs docs/_build/html   # this documentation
```

CI runs lint, the unit tests on Python 3.10 – 3.13, the build and the docs
build on every push. Integration tests are not run in CI; run them locally
(see [Testing](testing.md)) for any change to how a command is called.

## Conventions

- Commands are argument lists, never shell strings.
- Nothing writes to `os.environ`; the node socket goes into each child
  process's environment.
- Every failure raises. Methods that expect a failure as a normal outcome
  (such as `leadership_schedule` before the next epoch is ready) say so in
  their docstring and raise a dedicated subclass.
- Key material is passed by path, or on standard input; never on the command
  line, in exception messages or in logs.
- Amounts are lovelace `int`s unless the argument is explicitly ADA.
- New commands get unit tests that replay real output (see
  [fixtures](testing.md#fixtures)) and, where possible, an integration test.

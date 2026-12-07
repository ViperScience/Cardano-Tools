# CLI fixtures

Output captured from the real cardano-cli named in `VERSION`, replayed by the
fake CLI in `../bin`. Each fixture is `NAME.stdout`, `NAME.stderr` and `NAME.rc`.

Regenerate with `scripts/capture-fixtures.sh` (testnets only; see the script
header for the environment variables).

Captured by hand (not by the script):

- `leadership_schedule_current*`, `leadership_schedule_next_empty`: preprod,
  public pool `pool1qp2xfc2...`, a throwaway VRF key (the CLI does not check
  that the key belongs to the pool).
- `leadership_schedule_next_not_ready`: `--next` at epoch 319, slot-in-epoch
  33727, before the next epoch is within the forecast horizon.

**Synthetic** (not CLI output):

- `query_utxo_synthetic`: a multi-asset UTxO set in the shape of
  `query utxo --output-json`. Replace with a real capture
  (`CT_TEST_PAYMENT_ADDR=... scripts/capture-fixtures.sh`, which writes
  `query_utxo`) once a funded preprod address with native assets is available.

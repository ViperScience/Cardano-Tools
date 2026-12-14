# CLI fixtures

Output captured from the real cardano-cli named in `VERSION`, replayed by the
fake CLI in `../bin`. Each fixture is `NAME.stdout`, `NAME.stderr` and `NAME.rc`.

Regenerate with `scripts/capture-fixtures.sh` (testnets only; see the script
header for the environment variables).

Captured by hand (not by the script):

- `leadership_schedule_current*`, `leadership_schedule_next_empty`: preprod,
  public pool `pool1qp2xfc2...`, a throwaway VRF key (the CLI does not check
  that the key belongs to the pool).
- `query_kes_period_info_no_blocks`, `query_kes_period_info_expired`,
  `query_kes_period_info_bad_cert`: preview, a throwaway cold key that never
  minted (`.json` is the `--out-file` content). `expired` was issued 100 KES
  periods back; `bad_cert` is a file that is not a text envelope.
- `query_kes_period_info_ahead`: preview, reported by a user (a pool with
  blocks, opcert one issue number ahead of the chain); `.json` is the out-file.
- `leadership_schedule_next_not_ready`: `--next` at epoch 319, slot-in-epoch
  33727, before the next epoch is within the forecast horizon.

- `query_utxo_multiasset`: preview, after `tests/integration/test_tokens.py`
  minted 3 `CTTEST` tokens (`CT_CAPTURE_FIXTURES=1`); one UTxO holds a native
  asset with ADA, the others ADA only.
- `transaction_calculate_min_required_utxo_ada`: offline, with the preprod
  protocol parameters fixture.

**Synthetic** (not CLI output):

- `query_utxo_synthetic`: a multi-asset UTxO set in the shape of
  `query utxo --output-json`, with several assets, a nameless token and small
  ADA-only UTxOs, for the coin-selection tests. Parsing is also tested against
  the real `query_utxo_multiasset`.

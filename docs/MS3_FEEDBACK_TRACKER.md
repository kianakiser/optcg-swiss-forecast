# MS3 responses to MS2 feedback

Checked 30 November 2026 against both peer reviews and the editorial. This
tracker gives supporting details for the eleven responses in
[MS3 summary](ms3_summary.pdf). The [training evidence](MS3_TRAINING.md)
includes results, exact snapshot references and replay commands.

| Labels | Status | Change and evidence |
|---|---|---|
| B1, A1, B2 | Changed | `discover.py`, `admission.py` and `run.py` paginate by month, apply conservative rules, retain exclusions and decisions in Hopsworks, and reuse checked matches on a fresh runner. The [daily-mode run](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46424115096) admitted seven tournaments and grew the verified table from 33,068 to 34,284 matches. Ambiguous events still need review. |
| E1, A6 | Changed | `compute.py` creates two earlier-28-day pair columns. The otherwise fixed model scored 0.243001 with them and 0.243286 without them. `test_features.py` checks the date boundary and symmetry. |
| A2, B4 | Partly | `features.yml` runs daily without the hidden gate. The README has a badge and the Hopsworks key was renewed to 7 December. The first native MS2 run was after its deadline. The changed daily code passed in manual daily mode. A native run of the changed code is pending. |
| A3 | Changed | Replaced the earlier unrebuildable comparison with a 142-event study. W&B retains the exact CSV and event IDs, and the public Actions run logs the scores and checksum. [Replay](MS3_TRAINING.md). |
| A4 | Changed | `training/evaluate.py` compares cumulative rules and tests the two recent-pair columns by removing them from the otherwise fixed model. The gains are sample-specific and small relative to the full booster improvement. |
| A5 | Changed | The run scores with and without 499 mirrors and saves per-event scores. `training/player_coverage.py` counts distinct recorded IDs from a private local source snapshot. For OP15-058, 1,054 appearances represent 89 distinct IDs in the separate 17-event audit. Repeated rounds limit independent evidence. |
| B3 | Changed | Kept the weight of 64 and five-meeting rule. At five, the direct record gets 5/69 of the estimate. The fixed pair reference improved on the Leader rule by 0.004965 in April–June. The booster clears the unchanged 0.0025 margin against the Leader rule. `config/training_protocol.json`. |
| E2 | Changed | [Cloud read](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46423587269) verified `matchup_training` v1 over `match_features` v1. The legacy draft table stays available for recovery. |
| E3 | Changed | Package entry points use `python -m` and are installed in Docker and Actions. Tests use the installed package. Added types to the main discovery, admission, ingestion, calculation and training boundaries. Commits `f115b36` and `d66a886`. |
| E4 | Changed | README gives setup, commands, data locations, jobs and links to dated evidence. Commit `45376c0`. |
| E5 | Changed | Published feature work, prepare-only, model tracking, player coverage and package checks in separate steps. See [CI](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/tests.yml). |

The July–September 2026 final test remains sealed. Historical result
publication dates are unverified. This milestone uses an April–June
development comparison and registers a model eligible under that protocol.

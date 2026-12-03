# MS3 responses to MS2 feedback

Checked against both peer reviews and the editorial. Run evidence checked on
3 December 2026. This
tracker gives supporting details for the eleven responses in
[MS3 summary](ms3_summary.pdf). The [training evidence](MS3_TRAINING.md)
includes results, exact snapshot references and replay commands.

| Labels | Status | Change and evidence |
|---|---|---|
| B1, A1, B2 | Changed | `discover.py`, `admission.py` and `run.py` paginate by month, apply conservative rules, retain exclusions and decisions in Hopsworks, and reuse checked matches on a fresh runner. The [daily-mode run](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46424115096) admitted seven tournaments and grew the verified table from 33,068 to 34,284 matches. Ambiguous events still need review. |
| E1, A6 | Changed | `compute.py` creates two earlier-28-day pair columns. The otherwise fixed model scored 0.243001 with them and 0.243286 without them. `test_features.py` checks the date boundary and symmetry. |
| A2, B4 | Changed | The visible badge is in the README, the hidden gate is gone and Hopsworks access was renewed to 7 December. MS2’s first native run was after its deadline. The updated daily job ran on GitHub’s timer on 1 and 2 December. The [2 December run](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46929159700) read back 37,346 rows. |
| A3 | Changed | Replaced the earlier unrebuildable comparison with a 142-event study. W&B retains the exact CSV and event IDs, and the public Actions run logs the scores and checksum. [Replay](MS3_TRAINING.md). |
| A4 | Changed | `training/evaluate.py` compares cumulative rules and tests the two recent-pair columns by removing them from the otherwise fixed model. The gains are sample-specific and small relative to the full booster improvement. |
| A5 | Partly | Both evaluations include scores with and without mirrors (499 in validation and 699 in the final test). `training/player_coverage.py` counts distinct recorded IDs from a private local source snapshot. For OP15-058, 1,054 appearances represent 89 distinct IDs in the separate 17-event audit. Repeated rounds limit independent evidence. The model uses no player-level information. |
| B3 | Partly | Kept weight 64 and five meetings. At five, the direct record gets 5/69 of the estimate. On the one-time July–September test the pair rule improved on the Leader rule by 0.002545. Alternative cutoffs were outside the frozen comparison. [Aggregate results](MS3_FINAL_TEST_RESULTS.json). |
| E2 | Changed | [Cloud read](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46423587269) verified `matchup_training` v1 over `match_features` v1. The legacy draft table stays available for recovery. |
| E3 | Changed | Package entry points use `python -m` and are installed in Docker and Actions. Tests use the installed package. Added types to the main discovery, admission, ingestion, calculation and training boundaries. Commits `f115b36` and `d66a886`. |
| E4 | Changed | README gives setup, commands, data locations, jobs and links to dated evidence. Commit `45376c0`. |
| E5 | Partly | The earlier eight commits landed over about 33 minutes, three days before the deadline. [CI](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46425252211) passed. The daily feature timer succeeded on 1 and 2 December. The weekly training trigger is [configured](MS3_TRAINING.md), with a scheduled training run still unverified when checked on 3 December. |

The April–June development comparison selected the registered model. The one-time
July–September evaluation used that saved version. Historical result
publication dates remain unverified.

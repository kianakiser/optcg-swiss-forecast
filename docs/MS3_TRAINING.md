# MS3 training benchmark

This page records the fixed comparison submitted for MS3. The [weekly job](../README.md#weekly-training-and-replay) moves the dates and compares 12 weeks of validation tournaments. The fixed 0.0025 margin below belongs to the MS3 benchmark.

[View the W&B run summaries and model registry without signing in](MODEL_RESULTS.md).
Direct links to W&B below require project access.

The label is 1 when the first listed player wins. Brier score is the average of
`(predicted_probability - label)²` on physical matches. Lower is better. The
50% rule scores 0.25 on every match. All five methods score the same validation
rows. The pair reference keeps weight 64 and waits for five direct meetings;
after five, the direct record gets 5/69 of the combined estimate.

## Model selection

- [Fit the model](../src/optcg/training/model.py) on dates before 1 April 2026. Compare on 1 April to 30 June 2026.
- Reserve 1 July to 30 September 2026 for a one-time final test after model selection.
- Use earlier dates only in historical rates. Each date is processed as a group.
  Replay by tournament date is preliminary because historical result
  publication times could differ from the tournament date.
- Train fixed gradient boosting with 100 depth-2 trees, learning rate 0.05,
  a 20-row minimum leaf and seed 42. Swap the two sides only after the partition
  boundary, and only for fitting. At prediction time average the two
  complementary orientations and use 50% for mirrors. A physical match is
  counted once during scoring.
- Compare 50%, the cumulative Leader rule, the fixed cumulative pair rule,
  boosting with the two recent-pair columns and boosting without those columns.
  The latter keeps the exact code/settings and other inputs.
- [Select the model](../src/optcg/training/evaluate.py) using validation Brier scores.
  [Register](../src/optcg/training/tracking.py) the candidate as `candidate`. Select boosting for `best` only when
  it beats all three fixed rules and gains at least 0.0025 over the Leader rule.
  For the first run, the strongest baseline becomes `best` if boosting misses
  that threshold. Subsequent runs load `best`, evaluate it on the new run's
  same validation matches, and replace it only if the qualifying booster also
  gains at least 0.0025 over it. Inference should use `best`, since the
  registry assigns `latest` independently when a version is linked.

## Repeat the fixed comparison

```sh
uv sync --locked
uv run --locked python -m optcg.training.run --prepare-only
uv run --locked python -m optcg.training.run --csv /path/to/dataset.csv
```

By default the CLI reads Hopsworks feature view `matchup_training` v1, backed by
`match_features` v1. Its training dataset ends before 1 July. Local snapshots
are clipped to that same cutoff. Training requires at least one event in each
validation month. Rows, labels, duplicate keys and the protocol are checked
before fitting. The current GitHub job adds `--weekly --track`. Initial
registration is a manual workflow choice and requires an empty collection.
The scheduled run compares the new model with the registered version marked `best`.

Each run writes a fresh private directory with `dataset.csv`, its SHA-256,
`events.csv` with the exact event IDs/splits/counts, protocol, source commit
and store versions, per-match predictions, per-event results and joblib files.
Download the two W&B artifacts named in the run log to replay the same data and
inspect the original predictions. Use the reported commit and locked packages.
Re-reading the mutable Hopsworks view may pick up previously missing events.

Player IDs exist in checked private source files. The aggregate audit below
joins back on event, phase, round and table and emits counts per Leader only.

```sh
uv run --locked python -m optcg.training.player_coverage data/features/latest.csv data/source_cache
```

On a separate 17-event April–May local snapshot (2,521 matches),
OP15-058 accounted for 1,054 match appearances from 89 distinct recorded IDs.
A player can contribute several rounds and use an ID across events. Counts give
context for dependence within events; they are descriptive and excluded from
the model. The primary metric remains match-weighted, with per-event and
non-mirror scores for context.

## Verified on 30 November 2026

[Initial training](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46423714503)
used commit `45376c0047b0678a708ebbabb30dd74febba9428` and Hopsworks training
dataset v3. The 27,171 rows include 21,962 training matches (106 events,
5 October 2024 to 30 March 2026) and 5,209 validation matches (36 events,
1 April to 29 June 2026). There are 499 mirrors and 4,710 non-mirrors in validation.

| Method | Validation Brier | Non-mirror Brier |
|---|---:|---:|
| 50% | 0.250000 | 0.250000 |
| Cumulative Leader | 0.248696 | 0.248558 |
| Fixed cumulative pair | 0.243731 | 0.243067 |
| Boosting without recent-pair features | 0.243286 | 0.242575 |
| Boosting with recent-pair features | **0.243001** | **0.242259** |

The full model qualified for initial registration. It gained 0.005695 over the Leader rule and 0.000730 over the pair
rule. The recent-pair ablation gain is 0.000286 overall and 0.000316 on
non-mirrors. These are small sample-specific gains for the recent inputs.
Per-event validation files are available in the evaluation artifact. The later
[final test](MS3_FINAL_TEST_REVIEW.md) used the saved model once after selection.

The [initial W&B run](https://forge.coreweave.com/wandb/kiana-kiser-hochschule-luzern/optcg-swiss-forecast/runs/p7hfh78s)
saved `ms3-matchup-benchmark:v0`, `ms3-matchup-evaluation:v0` and
`optcg-boosted:v0` in the existing private project. Both the `best` and
`candidate` aliases resolved to that model in `wandb-registry-model/optcg-matchups`.
The exact dataset CSV SHA-256 is
`fe36749c0c8dc47d0cd2142a5e2f6f25fc7e1f2df9208570234e1e55eb8f7c87`.
The [registry](https://forge.coreweave.com/registry/model) and artifact download
require W&B project access.

[Normal retraining](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46423901978)
used Hopsworks metadata v4, returned the same snapshot hash and reproduced all
five scores. It loaded `optcg-boosted:v0`, measured an exact validation tie,
left `best` on v0 and linked `optcg-boosted:v1` as `candidate`.
[W&B rerun](https://forge.coreweave.com/wandb/kiana-kiser-hochschule-luzern/optcg-swiss-forecast/runs/v02i2sgj).

The [training schedule](../.github/workflows/training.yml) was set for Thursday at
06:43 UTC (07:43 Zurich on 3 December). Both successful training runs were
manually dispatched. At 16:36 Zurich on 3 December, the [training run
history](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/training.yml)
showed no scheduled run.

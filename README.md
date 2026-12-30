# One Piece Card Game matchup forecasts

[![Daily features](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/features.yml/badge.svg)](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/features.yml)
[![Matchup training](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/training.yml/badge.svg)](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/training.yml)

This HSLU MLOps project estimates the probability that the first Leader beats
the second in a decided Swiss match. It uses completed individual Standard
events with at least 32 players. Identical Leaders get a 50% prediction.
The project evaluates historical predictions. A live player app is planned for MS4.

## Follow one match

| Stage | Code | Result |
|---|---|---|
| 1. Schedule | [Daily workflow](.github/workflows/features.yml) | GitHub Actions schedules the feature job daily at 21:17 UTC. Starts can be delayed. |
| 2. Collect | [Feature pipeline](src/optcg/features/run.py) | Join Limitless pairings and standings, then merge eligible matches with saved history. |
| 3. Calculate | [Feature calculations](src/optcg/features/compute.py) | Recalculate 12 features from the combined match history. Each result counts from the next date onwards. |
| 4. Store | [Hopsworks](src/optcg/features/store.py) | Write one row per match and verify it by reading it back. |
| 5. Train | [Training pipeline](src/optcg/training/run.py) | Fit gradient-boosted trees and [compare models](src/optcg/training/evaluate.py) on the same validation matches. |
| 6. Register | [W&B tracking](src/optcg/training/tracking.py) | Save scores and model versions. The selected version carries the alias `best`. |
| 7. Predict | [Matchup model](src/optcg/training/model.py) | Calculate the first Leader’s win probability in both orders and average the results from that Leader’s perspective. |

**How a new result counts.** Suppose the first Leader has won 6 of 10 matches.
The daily job downloads one more win. For that match, the win rate going in
was 60%. A separate column called `label` records what happened (1 for a win
by the first Leader, 0 for a loss). For a match on a later date, that win
now counts and the rate is 7 out of 11, or 63.6%. All matches on the same
date use the same earlier history. This keeps the answer out of its own inputs.

## What the two config files control

- [Approved events](config/approved_events.json) lists the eight tournaments
  checked by hand for MS2. It stores their IDs and the evidence for including
  them. The [daily job](src/optcg/features/run.py) restores saved approvals and
  matches, checks new listings and saves new decisions outside Git. Adding a
  tournament to this file by hand is unnecessary for routine updates.
- [Training protocol](config/training_protocol.json) records the original MS3
  dates, model settings and selection rules. With fewer than five direct
  meetings, the pair rule uses the Leader rule alone. From five onwards it
  gives the Leader rule a weight of 64 and each meeting a weight of one.
  [Weekly training](src/optcg/training/rotation.py) moves the dates in memory.

## How the model was chosen

The [comparison](src/optcg/training/evaluate.py) fits the same
[gradient boosting classifier](src/optcg/training/model.py) twice. The full
version uses 12 inputs. The 10-input version leaves out the number of direct
meetings and the smoothed win rate for that pair over the previous 28 days.
That comparison measures how much those two inputs help.

On the [April–June validation matches](docs/MS3_TRAINING.md#verified-on-30-november-2026),
the full model had the lowest Brier score. It beat all three simple rules
(50%, Leader and pair) and cleared the required 0.0025 improvement over the
Leader rule. The [July–September test](docs/MS3_FINAL_TEST_REVIEW.md) came
after selection. On weekly runs the full model must also beat the registered
model by at least 0.0025 to replace it.

## Run locally

Use Python 3.12–3.14 and uv. From the repository root, install the locked
dependencies and run the same tests as the [Checks workflow](.github/workflows/tests.yml).

```sh
uv sync --locked
uv run --locked pytest -q
```

**Collect a local batch** from Limitless. Repeat to work through older events.
The feature job saves its outputs under `data/`.

```sh
uv run --locked python -m optcg.features.run --mode backfill
```

**Use Hopsworks** with `HOPSWORKS_API_KEY` or the hidden terminal prompt.
The first command updates the shared table. The second checks that training can
read the feature view. The third trains locally with moving weekly dates.

```sh
uv run --locked python -m optcg.features.run --mode daily --publish
uv run --locked python -m optcg.training.run --weekly --prepare-only
uv run --locked python -m optcg.training.run --weekly
```

Local training saves files under `models/ms3/`. Without `--track` it skips the
W&B registry and the comparison with the registered model. Omit `--weekly` to
use the [original MS3 dates](config/training_protocol.json).

<details>
<summary>Build and check the Docker image</summary>

The image packages the feature job. The [Dockerfile](Dockerfile) pins a
specific Python image from Google's mirror. Linux AMD64 supports the Hopsworks
client dependency. The help command checks startup without publishing data.
The scheduled workflows use Python and uv directly.

```sh
docker build --platform linux/amd64 -t optcg-features .
docker run --rm --platform linux/amd64 optcg-features --help
```

</details>

## Weekly training and replay

The [training workflow](.github/workflows/training.yml) runs Thursdays at
06:43 UTC. It uses GitHub secrets for Hopsworks and W&B. The
[weekly split](src/optcg/training/rotation.py) leaves two days for late results.
For a run on 17 December 2026, training ends on 30 November, validation covers
1–7 December and testing covers 8–14 December. The dates advance seven days
each week. Missing periods stop the job before registration.

In GitHub Actions, select **Matchup training** and choose a mode.

- **prepare** checks the data without fitting a model.
- **check-next** checks the upcoming Thursday run on Tuesday, Wednesday or
  Thursday UTC, once the test week has ended. It reads the feature view,
  checks all three periods and makes one prediction with the saved `best`
  model. It never fits a model or changes the registry.
- **train** compares the candidate with the current model and the simple rules.
- **replay** compares weekly candidates with the original model on the same
  historical matches. Set `replay_from` to the first day of a month from
  July 2026 onwards, at least 32 days before the latest Tuesday cutoff.
  The [report](scripts/replay_report.py) groups weekly results by month and
  leaves the registry unchanged.

## Checking a run

In Actions, check the trigger as well as the result. A manual recovery can
succeed while the scheduled run still shows a failure. The daily summary
shows the verified row count, the latest match date and what remains queued.
The weekly summary shows the split sizes and the verified model versions.

If Hopsworks reports expired key 320014, replace the `HOPSWORKS_API_KEY`
Actions secret. Recover **Daily features** first and confirm the readback.
If training reached W&B, check the registry aliases before retrying.
Run **train** only if needed, with initial registration off. Retrying on a
later Thursday uses the new week's dates.

## Milestones

| Submission | Evidence |
|---|---|
| [MS1 proposal](docs/proposal.pdf) | Forecast scope and proposed architecture |
| [MS2 feature pipeline](docs/ms2_summary.pdf) | [Worked example, baseline study and collection runs](docs/FEATURE_WALKTHROUGH.md) |
| [MS3 training pipeline](docs/ms3_summary.pdf) | [Model selection](docs/MS3_TRAINING.md) · [Final test](docs/MS3_FINAL_TEST_REVIEW.md) · [Feedback](docs/MS3_FEEDBACK_TRACKER.md) |

The submitted versions are tagged [ms2](https://github.com/kianakiser/optcg-swiss-forecast/tree/ms2)
and [ms3](https://github.com/kianakiser/optcg-swiss-forecast/tree/ms3).
Weekly date rotation was added after MS3.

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
| 1. Schedule | [Daily workflow](.github/workflows/features.yml) | GitHub Actions starts Python daily at 21:17 UTC. |
| 2. Collect | [Feature pipeline](src/optcg/features/run.py) | Join Limitless pairings and standings, then merge eligible matches with saved history. |
| 3. Calculate | [Feature calculations](src/optcg/features/compute.py) | Use earlier dates to compute 12 inputs. Keep the winner as a separate label. |
| 4. Store | [Hopsworks](src/optcg/features/store.py) | Write one row per match and verify it by reading it back. |
| 5. Train | [Training pipeline](src/optcg/training/run.py) | Fit gradient-boosted trees and [compare models](src/optcg/training/evaluate.py) on the same validation matches. |
| 6. Register | [W&B tracking](src/optcg/training/tracking.py) | Save scores and model versions. The selected version carries the alias `best`. |
| 7. Predict | [Matchup model](src/optcg/training/model.py) | Calculate the first Leader’s win probability in both orders and average the results from that Leader’s perspective. |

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

The image packages the feature job. Linux AMD64 supports the Hopsworks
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
- **train** compares the candidate with the current model and the simple rules.
- **replay** compares weekly candidates with the original model on the same
  historical matches. Set `replay_from` to the first day of a month.
  The [report](scripts/replay_report.py) groups weekly results by month and
  leaves the registry unchanged.

## Milestones

| Submission | Evidence |
|---|---|
| [MS1 proposal](docs/proposal.pdf) | Forecast scope and proposed architecture |
| [MS2 feature pipeline](docs/ms2_summary.pdf) | [Worked example, baseline study and collection runs](docs/FEATURE_WALKTHROUGH.md) |
| [MS3 training pipeline](docs/ms3_summary.pdf) | [Model selection](docs/MS3_TRAINING.md) · [Final test](docs/MS3_FINAL_TEST_REVIEW.md) · [Feedback](docs/MS3_FEEDBACK_TRACKER.md) |

The submitted versions are tagged [ms2](https://github.com/kianakiser/optcg-swiss-forecast/tree/ms2)
and [ms3](https://github.com/kianakiser/optcg-swiss-forecast/tree/ms3).
Weekly date rotation was added after MS3.

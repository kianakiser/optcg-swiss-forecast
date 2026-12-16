# One Piece Card Game matchup forecasts

[![Daily features](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/features.yml/badge.svg)](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/features.yml)
[![Matchup training](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/training.yml/badge.svg)](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/training.yml)

Hochschule Luzern MLOps semester project. Estimate the chance that the first
listed Leader wins a decided Swiss match, using earlier results from completed
individual Standard tournaments with at least 32 players. Mirror predictions are
50%. Results come from the public [Limitless TCG tournament API](https://docs.limitlesstcg.com/developer/tournaments).

## Set up and run

Use Python 3.12–3.14 and uv. From the repository folder, run:

```sh
uv sync --locked
uv run --locked pytest -q
uv run --locked python -m optcg.features.run --mode backfill
uv run --locked python -m optcg.features.run --mode daily --publish
uv run --locked python -m optcg.training.run --prepare-only
uv run --locked python -m optcg.training.run
```

A local feature run saves tables and source snapshots under ignored `data/`.
`--publish` writes and verifies Hopsworks `match_features` v1. Training reads
`matchup_training` v1 from that store by default. To repeat a benchmark with its
exact downloaded dataset, pass `--csv /path/to/dataset.csv`. Run outputs go under
ignored `models/ms3/` in a new folder for each execution. The Hopsworks calls
require `HOPSWORKS_API_KEY` or accept the key at a hidden terminal prompt.

Docker uses Linux AMD64 for the feature-store client. The image contains the
code and dependency lock and accepts the same feature CLI arguments.

```sh
docker build --platform linux/amd64 -t optcg-features .
docker run --rm --platform linux/amd64 optcg-features --help
```

## Cloud jobs

- [Daily features](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/features.yml) runs at 21:17 UTC. Run **backfill** manually to resume older months in batches. GitHub supplies the Hopsworks secret.
- [Matchup training](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/training.yml) runs Thursdays at 06:43 UTC. Choose **prepare** for a feature-view read or **train** for tracked training and registry comparison. GitHub supplies the Hopsworks and W&B secrets. The scheduled and manual training jobs move the dates weekly. The [submitted MS3 benchmark](config/training_protocol.json) stays available via the default local command.

## Weekly rotation after MS3

On Thursday the [weekly job](src/optcg/training/rotation.py) uses the last two
Tuesday–Monday weeks. The earlier week chooses the model. The later week checks
it after selection. All older games train a new model from scratch. For example,
on 17 December, training ends on 30 November, validation covers 1–7 December
and testing covers 8–14 December. Two days allow for late results, though
tournament dates cannot prove when the results appeared online. Earlier test
matches can enter later training. The [replacement rule](src/optcg/training/evaluate.py)
stays the same. A missing period stops training before registration.

To check the weekly schedule, choose **replay** under Matchup training and enter
the first day of a month in **replay_from**. The [replay](src/optcg/training/replay.py)
reads one Hopsworks snapshot. It rebuilds the original model using matches before
April 2026 and compares it with fresh weekly candidates on the same later games.
The original MS3 test covered July–September. The replay can extend beyond it.
The W&B report groups weekly forecasts by date and leaves the registry unchanged.

## Project evidence

- [MS3 feature changes and cloud checks](docs/MS3_FEATURE_CHANGES.md)
- [MS3 summary](docs/ms3_summary.pdf) and [training results and replay](docs/MS3_TRAINING.md)
- [MS3 feedback tracker](docs/MS3_FEEDBACK_TRACKER.md)
- [MS2 summary](docs/ms2_summary.pdf), [schedule evidence](docs/MS2_SCHEDULE_EVIDENCE.md) and [feature walkthrough](docs/FEATURE_WALKTHROUGH.md)
- [Proposal](docs/proposal.pdf)

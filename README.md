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
- [Matchup training](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/training.yml) runs Thursdays at 06:43 UTC. Choose **prepare** for a feature-view read or **train** for tracked training and registry comparison. GitHub supplies the Hopsworks and W&B secrets. The benchmark dates are fixed in [the training protocol](config/training_protocol.json).

## Project evidence

- [MS3 feature changes and cloud checks](docs/MS3_FEATURE_CHANGES.md)
- [MS3 summary](docs/ms3_summary.pdf) and [training results and replay](docs/MS3_TRAINING.md)
- [MS3 feedback tracker](docs/MS3_FEEDBACK_TRACKER.md)
- [MS2 summary](docs/ms2_summary.pdf), [schedule evidence](docs/MS2_SCHEDULE_EVIDENCE.md) and [feature walkthrough](docs/FEATURE_WALKTHROUGH.md)
- [Proposal](docs/proposal.pdf)

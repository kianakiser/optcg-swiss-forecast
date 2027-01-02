# One Piece Card Game matchup forecasts

[![Daily features](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/features.yml/badge.svg)](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/features.yml)
[![Matchup training](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/training.yml/badge.svg)](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/training.yml)
[![Forecast monitoring](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/monitor.yml/badge.svg)](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/monitor.yml)

This HSLU MLOps project estimates the probability that the first Leader beats
the second in a decided Swiss match. It uses completed individual Standard
events with at least 32 players. Identical Leaders get a 50% prediction.

[Open the live matchup page](https://optcg-leader-matchup-508975903855.europe-west6.run.app/) and choose two Leaders.
The [service status](https://optcg-leader-matchup-508975903855.europe-west6.run.app/health) shows the match count,
the latest match date and the selected model version. The first visit after
an idle period can take longer while the service loads both sources.

**[Model comparisons and W&B results](docs/MODEL_RESULTS.md)** · See the scores,
the model registry and eight weeks of monitoring without signing in.

## Follow one match

![Daily features go to Hopsworks. Thursday training selects a version in W&B. Cloud Run reads both, stores each forecast and returns the probability.](docs/matchup-pipeline.png)

| Stage | Code | Result |
|---|---|---|
| 1. Schedule | [Daily workflow](.github/workflows/features.yml) | GitHub Actions schedules the feature job daily at 21:17 UTC. Starts can be delayed. |
| 2. Collect | [Feature pipeline](src/optcg/features/run.py) | Join Limitless pairings and standings, then merge eligible matches with saved history. |
| 3. Calculate | [Feature calculations](src/optcg/features/compute.py) | Recalculate 12 features from the combined match history. Each result counts from the next date onwards. |
| 4. Store | [Hopsworks](src/optcg/features/store.py) | Write one row per match and verify it by reading it back. |
| 5. Train | [Training pipeline](src/optcg/training/run.py) | Fit trees and [compare the new model, the saved version and Pair](src/optcg/training/promotion.py) on 12 weeks of matches. |
| 6. Register | [W&B tracking](src/optcg/training/tracking.py) | Save scores and model versions. The selected version carries the alias `best`. |
| 7. Predict | [Inference service](src/optcg/inference/service.py) | Calculate a new matchup, save the forecast with the model version and return the probability. |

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
after selection. The 0.0025 margin stays in the frozen MS3 benchmark.
[Weekly selection](#weekly-training-and-replay) uses tournament comparisons instead.

## Run locally

Use Python 3.12–3.14 and uv. These commands run the [tests](.github/workflows/tests.yml)
without cloud credentials. To try a prediction without setting up accounts,
use the live page above.

```sh
git clone https://github.com/kianakiser/optcg-swiss-forecast.git
cd optcg-swiss-forecast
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
<summary>Build the Docker images</summary>

The [Dockerfile](Dockerfile) shares a Python environment between the feature
job (default) and the prediction service (target `inference`). It pins a
specific Python image from Google's mirror. Linux AMD64 supports the Hopsworks
client dependency. The help command checks startup without publishing data.
The scheduled workflows use Python and uv directly.

```sh
docker build --platform linux/amd64 -t optcg-features .
docker run --rm --platform linux/amd64 optcg-features --help
```

To serve predictions locally with the same image as Cloud Run, set both keys
in a private `.env` and start the web server. The named volume keeps forecast
records across container restarts. Open http://127.0.0.1:8080.

```sh
docker build --platform linux/amd64 --target inference -t optcg-inference .
docker run --rm --platform linux/amd64 -p 127.0.0.1:8080:8080 \
  --env-file .env -v optcg-data:/app/data optcg-inference
```

</details>

## How the live page runs

Google Cloud Run serves the `inference` image in Zurich. It can scale down
to zero while idle. The service reads the Hopsworks and W&B keys from
Secret Manager. The runtime account can create new forecast records in a
private Cloud Storage bucket. The browser sends only two Leader IDs.
When an inference key changes, update Secret Manager and deploy a new Cloud Run
revision with that version. Check the live service before retiring the old key.
Keep the daily upload key out of Cloud Run.

The owner starts [Deploy matchup app](.github/workflows/deploy.yml) after
Checks passes on main. It builds the image, tries a prediction on a preview
and switches traffic only when requested. Each app refresh picks up the W&B
selection independently, so Thursday training needs no app release.
See [release checks and rollback](docs/DEPLOYMENT.md).

## Predict a new matchup locally

From the repository root, copy `.env.example` to `.env` if it does not exist.
Set `HOPSWORKS_API_KEY` and `WANDB_API_KEY` privately. The browser sends only
two Leader IDs. Keep the keys on the server.

```sh
uv run --locked python -m optcg.inference.labels
uv run --locked --env-file .env uvicorn optcg.inference.api:app --host 127.0.0.1
```

The first command prepares the optional name search once. The inference Docker
image already includes it. It reads English Leader names and colours from a
[pinned Punk Records catalogue](https://github.com/buhbbl/punk-records/tree/b093efc701d65e999e010bdbc0d69475ac740aeb/english)
and caches the labels outside the repository. Only IDs with match history
appear in the picker. A new card works by ID before the catalogue catches up.
These labels never enter training or the prediction request.

Open [the local page](http://127.0.0.1:8000/) and search by name or card ID.
Check the colours and number for each card. Several versions can have the same name.
The result shows both win chances, their previous meetings, the prediction time
in UTC and the model version. Expand **How the estimate works** for the forecast ID.
[Health](http://127.0.0.1:8000/health) shows the exact model version,
load time and most recent match date. Here is the same request from a second terminal.

```sh
curl -s http://127.0.0.1:8000/predict -H 'Content-Type: application/json' \
  -d '{"leader_1":"OP16-080","leader_2":"OP12-061"}'
```

1. At startup the [service](src/optcg/inference/service.py) reads the query behind
   Hopsworks `matchup_training` v1 and loads the model selected in W&B as
   `optcg-matchups:best`. The [API](src/optcg/inference/api.py) repeats both
   checks locally every 30 minutes and at midnight UTC. On Cloud Run the
   first request after either deadline waits for one shared refresh. It validates
   the rows and tries a prediction before replacing the history and model together.
   Each click uses a single checked copy. Refreshing never trains or promotes a model.
2. For a new pair we rebuild the 12 inputs using the [training calculations](src/optcg/features/compute.py).
   Only results already collected and dated before today count. Recent means the
   previous 28 days. The winner of the requested match is unknown. When
   `best` is Pair, the forecast uses the all-history `matchup_win_rate`
   directly. The trees use all 12 inputs. We serve one estimate per request.
3. The [API](src/optcg/inference/api.py) returns the first Leader’s win probability
   after saving the forecast ID, timestamp, inputs, cutoff, probability and model version to
   `data/inference/forecasts.sqlite3` locally. In Cloud Run, the runtime account
   writes one private JSON object to the bucket named by `OPTCG_FORECAST_BUCKET`
   at `forecasts/YYYY-MM-DD/<forecast_id>.json`. A failed write blocks the response.
   These requests have no observed outcome.
   Measure performance on actual later matches separately.

`GET /leaders` lists available IDs. The open page checks `/health` every 30 seconds
while visible and when you return to it. If the results, date cutoff or selected
model change, the page updates the choices and clears the old estimate. Choose
**Predict matchup** again to save a new forecast. Only a prediction creates a record.

If either service fails, the API retries in five minutes. It can still use the
last verified copy from the same UTC day, with a warning in `refresh_error`.
Without a copy for today, forecasts pause with HTTP 503 until a check succeeds.
This prevents using yesterday’s 28-day window. A failed log write also returns
503. Unknown IDs and extra fields return 422. Few direct matches or a latest
match over two days old trigger warnings. A gap can mean no eligible tournament took place.

If startup reports “Match history loaded. W&B sign-in failed”, Hopsworks has
already returned the matches. Check the local `WANDB_API_KEY` and use the full
key saved at creation. The key ID shown in settings is only a prefix.
Restart the command after editing `.env`. GitHub Actions uses separate secrets.
Never enter keys in the matchup page or commit them.

<details>
<summary>Optional historical preview with private MS3 files</summary>

```sh
uv run --locked uvicorn optcg.inference.api:replay --host 127.0.0.1 --port 8765
```

Open [the preview](http://127.0.0.1:8765/). It checks the saved hashes of
`review.json`, `model.joblib` and `development.csv` under `models/final_test/`.
Those files are excluded from Git. This reconstructs 1 July from 27,171
earlier matches. The data was collected later, so it cannot establish what
was published that day. The July–September test file stays closed. Preview
requests use only `data/inference/replay.sqlite3`. Live failures never switch
to this preview.

</details>

## Weekly training and replay

The [training workflow](.github/workflows/training.yml) runs Thursdays at
06:43 UTC. It uses GitHub secrets for Hopsworks and W&B. The
[weekly split](src/optcg/training/rotation.py) leaves two days for late results.
For the 7 January 2027 slot, the split is as follows.

| Period | Match dates | Purpose |
|---|---|---|
| Training | Through 5 October 2026 | Fit new trees from scratch. |
| Validation | 6 October–28 December (12 weeks) | Choose which version to serve. |
| Test | 29 December–4 January (1 week) | Measure performance after the decision. |

All three boundaries move seven days each Thursday. Empty periods stop the job.
Each run can learn from one more week of older matches. Holding back 12 weeks
trades some recency for a comparison across more tournaments. Successive
validation windows share 11 weeks. Treat the scores as repeated checks.

**How we choose.** In the [weekly decision](src/optcg/training/promotion.py),
we compare the new 12-input model, the saved version and the Pair rule on
the same matches. Lower Brier is better. We resample whole tournaments
10,000 times, using the same draws for both sides of each comparison.
We count a reliable win only when the entire 95% interval for the Brier
improvement is above zero.

- With fewer than 12 tournaments we keep the saved version. With no saved
  version we start with Pair. The minimum is a project safeguard, one event
  per week on average. It does not guarantee a precise estimate.
- New trees must reliably beat Pair and the saved version, if one exists.
  If they beat Pair alone, we keep the saved version.
- If neither model reliably beats Pair, we prefer Pair for simplicity.
  An existing Pair version can stay in place. If only the saved version
  reliably beats Pair, we keep it.
- The 50% rule, Leader rule and 10-input model remain comparison scores.
  No test score enters the decision. A fitted version with unverified or
  overlapping training dates cannot be compared for promotion.

The [tracking code](src/optcg/training/tracking.py) logs the scores, intervals
and decision in W&B. It registers the new trees as `candidate` and the Pair
rule as `pair-candidate`, then verifies both and `best`. The forecast service
reads `best`. A new training run can leave that version unchanged.

In GitHub Actions, select **Matchup training** and choose a mode.

- **prepare** checks the data without fitting a model.
- **check-serving** compares the live app's history and version with fresh
  reads from Hopsworks and W&B. It runs the selected method and Pair on
  the same matchup. The check saves its forecast only on the temporary runner.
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

### Compare one week with 12 weeks locally

The [validation check](src/optcg/training/validation_check.py) runs separately
from Thursday training. It never promotes a model or scores the test week.

```sh
uv run --locked python -m optcg.training.validation_check
```

The default rehearsal needs the verified private MS3 development CSV. It fits
one model on matches before 7 April and compares it with the Pair rule on
7 April–29 June and again on 23–29 June. The last week is part of both windows.
A second model trains through 22 June and is evaluated only on the last week.
The two fits show how much training data a longer validation period sets aside.

Lower Brier scores are better. Within each period, subtract the model score
from the Pair score. A positive difference favours the model. The
[paired bootstrap](src/optcg/training/uncertainty.py) resamples whole tournaments
10,000 times. Each match has equal weight. If the 95% interval includes zero,
the observed lead could change sign with a different mix of tournaments.
A few tournaments offer little evidence even if the interval excludes zero.

For a read-only comparison using Hopsworks and W&B, run the following from
the 7 January 2027 slot onwards. The check skips the following test week,
blocks validation that overlaps the original MS3 test and verifies the saved
trees were fitted on earlier dates. Pair has no fitted parameters. The
`weekly_decision` field previews selection without changing W&B. Late results
can change these numbers. Tournament dates alone cannot establish publication times.

```sh
uv run --locked --env-file .env python -m optcg.training.validation_check --live
```

## Forecast monitoring

[Forecast monitoring](https://github.com/kianakiser/optcg-swiss-forecast/actions/workflows/monitor.yml)
checks the [live service](scripts/check_service.py) daily at 12:23 UTC. It warns
if the newest match is more than two days old, a refresh failed or the
service last loaded its data over 35 minutes ago. A quiet tournament week
can also explain older matches. An unavailable or invalid service fails the check.

The same workflow checks three things in the Actions summary.

- [Scheduled jobs](scripts/check_schedule.py). A failed run is reported immediately
  when checked. A missing or unfinished run gets 12 hours for GitHub delays.
  Manual runs are listed separately in Actions and cannot clear a missed schedule.
  On Wednesday the workflow also checks that Thursday's data splits contain usable
  matches and the saved model can predict. It never fits or publishes a model.
- [Verified history](scripts/check_history.py). After each successful write and
  readback, the daily job saves a [receipt](src/optcg/features/availability.py)
  in Hopsworks Resources. It records the UTC time and a fingerprint of each
  tournament's results. A mismatch fails the check. A gap over 36 hours raises
  a warning even if the latest match date looks recent.
- [Public predictions](scripts/monitor_requests.py). A separate read-only identity
  reads a Cloud Logging view limited to Cloud Run request logs. The summary shows
  counts, HTTP errors and response times per revision over 24 hours. It includes
  automated checks and excludes previews. No raw requests appear in the summary.

After the scheduled training succeeds, the workflow compares the Pair rule on
the same completed matches twice. Once it uses earlier match dates, then it
uses only results verified before midnight UTC at the start of each match day.
It skips dates without a usable receipt, changed history it cannot reconstruct,
and Leaders missing from that history. This measures how late data can affect a
replay. It cannot tell us when Limitless posted a result or when a visitor saw it.
These scores never enter model selection.

On Fridays the [weekly report](scripts/monitor_report.py) also reads Hopsworks
and the exact version marked `best` in W&B. A manual check leaves W&B unchanged
unless the operator selects **Also publish the completed weekly comparison**.
The [public monitoring chart and scores](docs/MODEL_RESULTS.md#eight-weeks-of-monitoring)
show the first report. The interactive W&B workspace requires project access.

The [first eight-week comparison](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/52853638617)
covers 3,406 matches in 20 tournaments from 27 October to 21 December 2026.
The selected model v0 had the lowest error in five weeks, Pair in two
and Leader in one. The initial five-point alert would have fired every
week, so the check below also compares the size of recent moves.

- [Prediction quality](src/optcg/monitoring.py) compares that version with
  the Pair and Leader rules on the same Tuesday–Monday matches for eight
  Thursday slots. Lower Brier scores are better. A warning appears if either
  rule does better this week or model error rises above the match-weighted
  average of the previous four weeks.
- **Leader popularity** counts both sides of every match. A mirror contributes
  two appearances for the same Leader. A rise from 8% of appearances in
  the prior four weeks to 13% this week is a five percentage point change.
  A warning requires a move of at least five points in either direction
  that also exceeds the biggest move in each of the previous four weeks.
  These are practical review thresholds. Small tournaments can swing the numbers.
- **Limits**. The report uses recorded winners and the features calculated
  for each historical match. Website requests have no known winner. It skips
  model scores before a verified test period, leaves the original MS3 test
  closed and omits scores for empty or mirror-only weeks. Late results can
  change the history. A warning alone cannot establish that the relationship
  between features and wins has changed. Monitoring never replaces the model.

## Checking a run

In Actions, check the trigger as well as the result. A manual recovery can
succeed while the scheduled run still shows a failure. The daily summary
shows the verified row count, the latest match date and what remains queued.
The weekly summary shows the split sizes and the verified model versions.

If Hopsworks reports an expired key (320014), renew the secret for the affected job.

- **Daily features** passes the Actions secret `HOPSWORKS_DAILY_API_KEY` to
  Python as `HOPSWORKS_API_KEY`. The daily key has `PROJECT`, `DATASET_VIEW`,
  `DATASET_CREATE`, `FEATURESTORE` and `JOB`. If reading works but uploading
  the pending list fails with 403 and code 320004, check `DATASET_CREATE`.
- **Matchup training** and **Forecast monitoring** use the separate
  `HOPSWORKS_API_KEY` Actions secret to read the feature view.

After changing a workflow, start **Daily features** on the current main branch
in daily mode. Confirm the saved row count in the job summary.
If training reached W&B, check `best`, `candidate` and `pair-candidate` before retrying.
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

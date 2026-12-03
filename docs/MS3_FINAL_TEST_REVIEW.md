# MS3 final test

On 30 November 2026, I ran the frozen July–September test once on 6,812 matches
from 39 tournaments. The model cleared my 0.0025 Brier margin against the Leader
rule. The pair rule supplied most of that gain, and the model added a small
improvement over it. See the [aggregate results](MS3_FINAL_TEST_RESULTS.json).
The input snapshots, manifest, and row-level outputs are stored privately under
the ignored `models/final_test/` folder.

## Rules fixed before scoring

| Decision | Frozen rule |
|---|---|
| Which matches? | All eligible, checked Swiss matches in a single `match_features` v1 export dated from 1 July through 30 September 2026. Review the event list and any unresolved cases first. Apply the existing admission policy. Keep the same dates regardless of the scores. |
| Which model? | The registered `optcg-boosted:v0` from W&B run `p7hfh78s`. Use the versioned artifact and record its W&B digest and the downloaded model file’s SHA-256. Its parameters stay fixed. |
| Which comparisons? | Always 50%, cumulative Leader, cumulative pair at weight 64 and five meetings, registered booster, and the booster without the two recent-pair inputs. Rebuild the ablation from pre-April rows in the original W&B development artifact with the same settings. |
| Which measures? | Brier score over the same physical matches, with and without mirrors. Keep one line per event with score differences so we can see how gains vary. Show absolute gains over the Leader and pair rules. |
| How much is enough? | Keep the existing 0.0025 practical margin against the Leader rule. Report the gain against the stronger pair rule as well. The test measures the selected model on later data. The scores will be reported either way. |

Earlier dates supply history for later dates. The model stays fixed throughout
July–September. Historical availability of results could differ from the
recorded event dates. Match results and repeated players can be related within
a tournament, so the match count alone does not establish confidence.

## What the approval covered

1. The exact July–September event IDs, dates, and counts from the selected
   export, and the reason for each known eligible event that is still missing.
   The latest backfill log reports 12 unresolved entries across all dates.
   Five require a human review. The log does not establish which ones are in
   the test period. A few events in each month do not prove complete coverage.
2. The manifest checksum, both model file checksums, the W&B v0 artifact digest,
   the test export checksum, and the checksums of the scoring code and locked
   dependencies. The manifest rejects events already in the development snapshot.
3. The five comparisons and their reporting rules above. The one-time run
   used the exact approved manifest.

## How the private preparation works

Keep the inputs and outputs under an ignored folder such as
`models/final_test/`. Export only the test dates from the existing Hopsworks
`match_features` v1 table. Record the export time and source or snapshot
version. Keep the resulting CSV fixed. Later feature-store writes can continue
because this test reads from the saved file. The file is private and may
contain labels, so leave it closed in JupyterLab.

Download `model.joblib` from the exact `optcg-boosted:v0` artifact and
`dataset.csv` from `ms3-matchup-benchmark:v0` in the
[original W&B run](https://forge.coreweave.com/wandb/kiana-kiser-hochschule-luzern/optcg-swiss-forecast/runs/p7hfh78s).
Rename the local development file `development.csv` and leave the model file as
`model.joblib`. Use only the artifact from this project's trusted run.
Use Python 3.12, as in GitHub Actions, with the locked dependencies.

From the assessed repo folder in the JupyterLab Terminal, with private project access:

```sh
mkdir -p models/final_test
uv run --locked --python 3.12 python -m optcg.training.final_test snapshot \
  --output models/final_test/test.csv

uv run --locked --python 3.12 python -m optcg.training.final_test ablation \
  --development models/final_test/development.csv \
  --output models/final_test/ablation.joblib

uv run --locked --python 3.12 python -m optcg.training.final_test prepare \
  --snapshot models/final_test/test.csv \
  --development models/final_test/development.csv \
  --model models/final_test/model.joblib \
  --ablation models/final_test/ablation.joblib \
  --dataset-source "<Hopsworks source, export time, or version>" \
  --model-artifact-digest "<digest from W&B v0>" \
  --manifest models/final_test/review.json
```

`snapshot` reads from the feature group and writes the closed CSV locally. It prints
a checksum and leaves the feature store unchanged. `ablation` trains only on dates before April from the verified development
archive. `prepare` reads only dates and match keys and calculates file
checksums. The resulting `review.json` lists events and counts. It can be
opened in JupyterLab without showing answers or predictions.

The approved local `score` run passed the reviewed checksum via
`--approved-manifest-sha256`. It checked the inputs again and wrote the private
`metrics.json`, `per_event.csv` and `predictions.csv` under `result/`.
The scoring command can only create a new result folder. The aggregate JSON
above is an exact copy of `metrics.json`. The archived protocol records the
choices approved before the run. I ran the frozen evaluation once.

# Model comparisons and W&B results

**31 December 2026 · The live app used v0.** W&B registered a new model,
v3, on 30 December. Its improvement was too small to replace v0.
All the scores and W&B screenshots below are available without signing in.

## How the training pipeline chose between v0 and v3

The 30 December run recovered the missed 24 December training job.
It trained on 37,656 matches through 7 December. Every method in a column
faced the same matches. **Lower Brier scores are better.** A Brier score
measures the average squared difference between the forecast and the outcome
(1 if the first Leader won, 0 otherwise).

| Method | Validation, 8–14 Dec · 552 matches | Test, 15–21 Dec · 534 matches |
|---|---:|---:|
| Always 50% | 0.250000 | 0.250000 |
| Leader rule | 0.249039 | 0.249549 |
| Pair rule | 0.245555 | 0.244567 |
| Saved model v0 | 0.245423 | 0.242561 |
| New model v3 · 12 inputs | 0.245088 | 0.242592 |
| Experiment · 10 inputs | **0.244711** | **0.242451** |

The **Leader rule** averages the first Leader's win rate and the second
Leader's loss rate. The **Pair rule** also counts their direct meetings
once they have played at least five times.

**Why v0 stayed.** On validation, v3 beat all three rules and improved on
the Leader rule by 0.003951. It improved on v0 by only 0.0003345.
The [selection rule](../src/optcg/training/evaluate.py#L48-L60) requires a
gain of at least 0.0025 over both the Leader rule and the saved model.
The code uses the unrounded scores and [chooses before testing](../src/optcg/training/run.py#L50-L80).

**Why the lowest score did not win.** The 10-input experiment leaves out
the pair's match count and smoothed win rate over the previous 28 days.
It tested whether those two inputs helped. Only the 12-input model was
eligible to replace v0. Each week here contained just three tournaments.

<details>
<summary>W&B run a7zllnhd · original scores and selection decision</summary>

In W&B, <code>incumbent</code> means v0, <code>boosted</code> means v3 and
<code>boosted_without_recent_pair</code> is the 10-input experiment.
The table above uses <code>brier</code> for all matches. The extra
<code>nonmirror_brier</code> rows exclude matches between identical Leaders.

![W&B summary for 30 December showing retain_incumbent and full validation and test scores](evidence/wandb-a7zllnhd.jpg)

</details>

## W&B model registry

The app asks W&B for the version marked `best`. In this snapshot,
`best` points to v0. The newest version, v3, carries `candidate` and `latest`.

![W&B optcg-matchups registry on 31 December with best on v0 and candidate and latest on v3](evidence/wandb-registry-2026-12-31.jpg)

The [live service status](https://optcg-leader-matchup-508975903855.europe-west6.run.app/health)
reported a `model_version` ending in `optcg-boosted:v0` at the 31 December check.
The version can change after a later training run and service refresh.

<details>
<summary>All four registered versions · run screenshots, dates and decisions</summary>

Each run ID opens its W&B screenshot. The two November runs used the same
fixed data. The December runs moved the dates forward by a week.

| Run date | W&B run | Candidate | Validation period | Training rows | Decision |
|---|---|---|---|---:|---|
| 30 Nov | [p7hfh78s](evidence/wandb-p7hfh78s.jpg) | v0 | 1 Apr–30 Jun | 21,962 | Selected v0 |
| 30 Nov | [v02i2sgj](evidence/wandb-v02i2sgj.jpg) | v1 | 1 Apr–30 Jun | 21,962 | Tied v0, kept v0 |
| 17 Dec | [caswohpd](evidence/wandb-caswohpd.jpg) | v2 | 1–7 Dec | 37,157 | Pair rule beat v2, kept v0 |
| 30 Dec | [a7zllnhd](evidence/wandb-a7zllnhd.jpg) | v3 | 8–14 Dec | 37,656 | Gain below 0.0025, kept v0 |

The November runs used [commit 45376c0](https://github.com/kianakiser/optcg-swiss-forecast/tree/45376c0047b0678a708ebbabb30dd74febba9428).
The two December runs used [commit 51f1372](https://github.com/kianakiser/optcg-swiss-forecast/tree/51f1372293cefcdffae0cac19cab27407bca31f5)
with Hopsworks training datasets v14 and v15 respectively.
[W&B tracking](../src/optcg/training/tracking.py#L51-L103) records scores,
saves versions and verifies the aliases after registration.

**Earlier comparisons.** Read down a column to compare like with like.
The initial run used 5,209 validation matches. The [original MS3 test](MS3_FINAL_TEST_RESULTS.json) was a separate evaluation of
6,812 July–September matches. The 17 December run used 499 matches for validation
and 552 for testing. Its test week became the next run's validation week.

| Method | MS3 validation | MS3 test | 17 Dec validation | 17 Dec test |
|---|---:|---:|---:|---:|
| Always 50% | 0.250000 | 0.250000 | 0.250000 | 0.250000 |
| Leader rule | 0.248696 | 0.249216 | 0.250672 | 0.249039 |
| Pair rule | 0.243731 | 0.246671 | **0.249077** | 0.245555 |
| v0 | **0.243001** | **0.246391** | 0.250001 | 0.245423 |
| New model v2 | — | — | 0.250104 | 0.244981 |
| 10-input experiment for each period | 0.243286 | 0.246540 | 0.249782 | **0.244637** |

The [training settings](../config/training_protocol.json) use 100 trees of
depth two. The November experiment and the December experiment each used
their own training period. See the [original benchmark](MS3_TRAINING.md)
for the fixed dates and the [weekly split](../src/optcg/training/rotation.py#L23-L32)
for how they move.

</details>

## Eight weeks of monitoring

The 30 December monitoring report scored **one saved model, v0**, on 3,406
completed matches from 20 tournaments. It had the lowest error in five weeks.
The Pair rule won two weeks and the Leader rule won one. This compares
historical tournament results. Website requests have no known winner.

![Weekly Brier scores for v0, Pair and Leader. The Pair rule wins the weeks ending 30 Nov and 7 Dec. The Leader rule wins the week ending 16 Nov.](evidence/weekly-brier.svg)

<details>
<summary>Weekly scores, tournament counts and the original W&B charts</summary>

| Week ending in 2026 | Tournaments | Matches | v0 | Pair rule | Leader rule |
|---|---:|---:|---:|---:|---:|
| 2 Nov | 2 | 259 | **0.240224** | 0.241391 | 0.246767 |
| 9 Nov | 2 | 243 | **0.244162** | 0.244259 | 0.247181 |
| 16 Nov | 2 | 421 | 0.250376 | 0.249355 | **0.249229** |
| 23 Nov | 3 | 586 | **0.246675** | 0.247024 | 0.248413 |
| 30 Nov | 2 | 312 | 0.249346 | **0.248133** | 0.250395 |
| 7 Dec | 3 | 499 | 0.250001 | **0.249077** | 0.250672 |
| 14 Dec | 3 | 552 | **0.245423** | 0.245555 | 0.249039 |
| 21 Dec | 3 | 534 | **0.242561** | 0.244567 | 0.249549 |

The chart above redraws the reported scores with labels. Below is the
original W&B report for monitoring run `oxt8ics1`. Weeks 1–8 follow the
table in order. The right panel shows the largest change in a Leader's
share of appearances compared with the previous four weeks.

![W&B monitoring panels for Brier score, match count and change in Leader share](evidence/wandb-monitoring-2026-12-21.jpg)

[Monitoring calculations](../src/optcg/monitoring.py) · [W&B report code](../scripts/monitor_report.py)

</details>

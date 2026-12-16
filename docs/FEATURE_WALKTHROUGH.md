# From a tournament result to a training row

## Collect eligible matches

The [daily job](../src/optcg/features/run.py) restores saved decisions and
match history from Hopsworks. It checks the current and previous calendar
months for finished tournaments. A backfill searches older dates.

1. [Discovery](../src/optcg/features/discover.py) follows the completed-event
   pages for each month. A missing table or repeated page stops collection.
2. [Admission](../src/optcg/features/admission.py) checks the public format and
   [Limitless API](https://docs.limitlesstcg.com/developer/tournaments) details.
   The project covers individual Standard events with at least 32 players.
   Team events are excluded. Unclear formats wait for review.
3. [Ingestion](../src/optcg/features/ingest_one.py) joins player IDs in the
   standings to the pairings to identify the two Leaders. It keeps decided
   Swiss matches and skips byes, draws, missing Leaders and knockout rounds.

The default limit is ten new **tournament checks** per run. Small events
identified from the listing do not use a check. The next run considers queued
events and can recover approved tournaments whose rows failed to save.
A source failure can leave the previous table out of date. Check the failed
step in Actions and backfill any dates outside the daily search window.

## Calculate the 12 inputs

[compute.py](../src/optcg/features/compute.py) calculates every row for a date
before adding that day’s results to either Leader’s history. This prevents a
match from contributing to its own forecast. Historical publication times are
unknown, so earlier tournament dates alone cannot prove availability.

| Record | All earlier dates | Previous 28 days |
|---|---|---|
| First Leader | Win rate and game count | Win rate and game count |
| Second Leader | Win rate and game count | Win rate and game count |
| Direct meetings | Smoothed win probability and count | Smoothed win probability and count |

The **Leader rule** averages the first Leader’s win rate and the second
Leader’s loss rate. An unseen Leader starts at 50% with zero games.

The **Pair rule** uses the Leader rule alone until five direct meetings.
From five onward, the overall estimate carries the weight of 64 games and
each meeting contributes one game. The same calculation runs separately
for each time window. Identical Leaders always get 50%.

### A match from the MS2 sample

In round 1 at table 2 of the [26 August 2025 event](https://play.limitlesstcg.com/tournament/688b11db8c0cf80c508d286d/details),
EB02-010 faced OP12-020. Using the eight-event MS2 sample, the first Leader
had won 154 of 277 games and the second had won 12 of 29.

- The first Leader won 55.6% overall. The second lost 58.6%. Their average was 57.1%.
- The first Leader won three of five direct meetings. Smoothing raised the estimate to 57.3%.
- The first Leader won the match. The row stores that answer as `label = 1`.
  Both Leaders’ records change after processing the date.

## Why 64 and five

On 3 November the development study compared 1,689 matches from 17 tournaments
held in September 2025. Lower Brier scores mean smaller probability errors.

| Rule | Brier score | Events with lower error than the Leader rule |
|---|---:|---:|
| Always 50% | 0.250000 | — |
| Leader | 0.245820 | — |
| Pair, weight 64 from one meeting | 0.244973 | 9 of 17 |
| Pair, weight 64 from five meetings | 0.245100 | 10 of 17 |

Of the six weights tested (1, 4, 16, 64, 256 and 1,024), 64 gave the lowest
error. Starting at one meeting gave slightly lower error across matches.
Five stayed as a conservative minimum for the later comparison. The study
does not establish an optimal cutoff. One organiser supplied 14 of 17 events.
The [original study](https://github.com/kianakiser/optcg-swiss-forecast/blob/ms2/MS2_BASELINE_PLAN.md)
records the trials. The [final test](MS3_FINAL_TEST_REVIEW.md) kept both settings fixed.

## Store and verify

[store.py](../src/optcg/features/store.py) checks that tournament, phase,
round and table identify one match. The published pipeline writes
`match_features` v1, reads it back and compares the values. A failed check
requires inspection because the write has already happened.

[Training](../src/optcg/training/data.py) reads the `matchup_training` v1
feature view. The table includes IDs, dates and the winner alongside the
[12 model inputs](../src/optcg/training/model.py). The old
`match_features_draft` group supports recovery. The standalone storage
check uses a separate `match_features_smoke` group.

<details>
<summary>Collection evidence from MS2 and MS3</summary>

On 5 November a Mac timer triggered the [MS2 run](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/42116342596).
It verified 1,290 rows. GitHub’s own schedule first ran after the deadline.
The [MS2 schedule record](https://github.com/kianakiser/optcg-swiss-forecast/blob/ms2/docs/MS2_SCHEDULE_EVIDENCE.md)
distinguishes the timer, manual runs and scheduled runs.

MS3 added automatic eligibility checks and two recent matchup inputs.
The counts below are the **total verified rows** after each run.
The first daily run added 1,216 matches from seven events. The last backfill
left 12 events pending, including five requiring review.

| Cloud run | Mode | Verified matches |
|---|---|---:|
| [46420013251](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46420013251) | Backfill | 11,753 |
| [46420939857](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46420939857) | Backfill | 15,426 |
| [46421417823](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46421417823) | Backfill | 19,324 |
| [46422719007](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46422719007) | Backfill | 24,036 |
| [46423148830](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46423148830) | Backfill | 27,955 |
| [46423754567](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46423754567) | Backfill | 33,068 |
| [46424115096](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46424115096) | Daily, manual dispatch | 34,284 |
| [46424544780](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46424544780) | Daily after queue fix, manual dispatch | 35,344 |
| [46424904713](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46424904713) | Backfill | 37,157 |
| [46621844610](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46621844610) | Daily, scheduled 1 December | 37,157 |
| [46929159700](https://github.com/kianakiser/optcg-swiss-forecast/actions/runs/46929159700) | Daily, scheduled 2 December | 37,346 |

</details>

# MS3 feature foundations — 30 November

This records B1/E1 and the subsequent cloud checks. The last submitted MS2
version stays at the `ms2` tag. The credential-renewal retry still ran MS2 code.
The new cloud runs below use the published MS3 changes.

## B1: data can grow

`discover.py` walks completed-tournament pages by month, then page number, until an
empty page. It checks that the source respected the month and did not repeat a
page. Backfill defaults to September 2024 through today; daily discovery covers
the current and previous month. Dates and completion URLs are retained.

`admission.py` checks the existing OP/32-player/Swiss/date rules and the public
page's actual Standard-format row. Team/3v3 titles and non-Standard formats are
excluded; custom rules, unclear format and ambiguous team wording remain pending.
The automatic policy treats an otherwise ordinary Standard event without team
indicators as individual play. It cannot detect an organiser's undisclosed or
mislabelled rules. Format metadata alone is not accepted when the public format
row disagrees. Invalid match data and empty match sets remain pending as well.

`run.py` saves approvals, exclusions and pending decisions in `ingestion_state.json`.
With `--publish`, unique `Resources/optcg_ingestion_state_*.json` checkpoints live in
Hopsworks, outside the repository. A fresh runner restores that state and the
feature table. An event counts as processed only when its match rows exist:
an approval saved before a failed feature write cannot make the next run skip it.

Already stored events are reused. A run assesses at most ten new non-small events
by default; later runs resume the backlog. Events below 32 players are excluded
from listing metadata without spending API requests. Ambiguous cases are held for
review rather than repeatedly downloaded. `--refresh` explicitly rechecks saved
source results and held cases. Review and document corrections before using it;
previously stored matches may not silently disappear.

```sh
uv run --locked python -m optcg.features.run --mode daily --publish
uv run --locked python -m optcg.features.run --mode backfill --publish \
  --start-date 2024-09-01 --end-date 2026-11-30 --max-new-events 10
```

Repeated bounded backfills grow the history; one batch is not a claim of complete
coverage. API resets follow the response headers. An access or source error still
fails the job rather than reporting a successful empty collection. HTTP metadata
and retained source receipt times do not establish historical publication times.

## E1: recent pair history

`compute.py` now adds `matchup_recent_matches` and `matchup_recent_win_rate`.
These use only the previous 28 calendar days, including the day exactly 28 days
ago and excluding the match date. The probability uses recent Leader rates as its
fallback and the same fixed weight 64/five-meeting rule as the cumulative pair
baseline. Mirror matches remain 50%; reversing Leaders gives complementary rates.
The existing cumulative features remain available for comparison.

Eight old losses and five recent wins illustrate the difference: cumulative
support is 13 games while recent support is five. Recent form can differ from the
older record. Small support is weak evidence. In the validation ablation, the
two new columns improved the booster by 0.000286 Brier.

The extra columns use `match_features` **version 1** on publication. First
migration can restore the old `match_features_draft` v1; later runs prefer the current group. The legacy group is
not modified. Training reads the named `matchup_training` v1 view over the
current group. [Training results and replay](MS3_TRAINING.md).

## Checks and evidence

Run `uv run --locked pytest -q`. Tests cover month/page discovery, repeated-page
errors, admission/exclusion/pending cases, automatic growth, fresh-run state
recovery, failed publication, reuse without refetching, malformed-event isolation,
and the recent-pair time boundary, symmetry and leakage checks.

The local check uses a separate data directory. The MS3 cloud feature runs
verify the complete saved table by reading it back each time.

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

Daily mode added seven eligible tournaments and 1,216 rows automatically
after dispatch. This was the new daily code, with a manual trigger. MS2's
first native run remains after its deadline. The amended daily checkpoint
merge preserves current review decisions ahead of the older queue. The last
backfill retained 12 pending cases, of which five require human review.

Sources: [Limitless API](https://docs.limitlesstcg.com/developer/tournaments),
[game formats](https://docs.limitlesstcg.com/developer/games), and the public
completed-list filter script (month values and `page`) inspected on 30 November.

# MS3 feature foundations — 30 November

This is the B1/E1 implementation, before the training pipeline. The last submitted
MS2 version stays at the `ms2` tag. Local verification and deployed evidence are
separate: the credential-renewal retry still ran the MS2 code.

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
older record. Small support is still weak evidence; this feature does not by
itself establish a better model. Training and later-sample evaluation come next.

The extra columns use `match_features` **version 1** on publication. First
migration can restore the old `match_features_draft` v1; later runs prefer the current group. The legacy group is
not modified. The training feature view and model registry are still MS3 work.

## Checks and evidence

Run `uv run --locked pytest -q`. Tests cover month/page discovery, repeated-page
errors, admission/exclusion/pending cases, automatic growth, fresh-run state
recovery, failed publication, reuse without refetching, malformed-event isolation,
and the recent-pair time boundary, symmetry and leakage checks.

The private real-data validation uses a separate data directory, preserving the
existing local MS2 dataset. Exact final counts and cloud rollout status are
recorded in the Captain's Logbook and private verification record. No candidate
model or held-out score has been inspected in this work.

Sources: [Limitless API](https://docs.limitlesstcg.com/developer/tournaments),
[game formats](https://docs.limitlesstcg.com/developer/games), and the public
completed-list filter script (month values and `page`) inspected on 30 November.

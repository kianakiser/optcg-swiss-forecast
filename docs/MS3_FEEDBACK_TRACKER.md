# MS3 working plan and MS2 feedback tracker

Working assessment, 30 November 2026. This is not the final milestone response or
a claim of cloud deployment. The eventual `docs/ms3_summary.pdf` must have both
achievements and responses, at most two pages, committed by 3 December at 23:59
Zurich. Overlapping points are answered once with every applicable label.

## Decisions and evaluation safeguards

Kiana chose the small scikit-learn gradient-boosting model from the proposal on
30 November. Use one fixed initial configuration, with a worked explanation.
W&B tracking/registry and weekly GitHub Actions remain the proposed stack.
Account integration and registry access still need real verification.

Before training, complete and inspect the relevant historical coverage and verify
the feature-store migration. Split by date, keeping every event on one date in the
same partition. Select development/validation cutoffs from coverage before looking
at model scores. Keep July–September 2026 test scores closed until choices are fixed.

Compare the trained candidate with the 50% rule, Leader reference and fixed pair
rule on identical matches. Use Brier as the primary score; report event counts,
match counts and tournament-level differences. Repeat the candidate comparison
without the new recent-pair family on development data to test whether it adds
anything. Report all matches and non-mirror matches separately. Do not tune against
the final test or claim that more data proves better predictions. Preserve the
0.0025 practical-improvement margin and the fixed weight 64/five-meeting baseline.
Specify the selection/promotion rule before scoring the final test; successful
training alone does not justify replacing the selected model.

## Response checklist

| Labels | Priority | Working status and evidence | Still required |
|---|---|---|---|
| B1, A1, B2 | Must | **Partly.** `discover.py`, `admission.py`, `run.py` implement month/page discovery, automatic rules, exclusions, pending decisions, bounded batches, durable state and reuse. Private live local checks grew the table to 2,632 matches/14 events. | Finish historical batches, publish the implementation, verify v2 cloud storage/recovery and an unattended daily run that adds eligible matches. Full coverage is not yet claimed. |
| E1, A6 | Must | **Partly.** `compute.py` adds earlier-28-day pair support and adjusted pair probability; `test_features.py` checks boundaries, same-date/future isolation and symmetry. | Use the family in training and compare with/without it on development data. Code presence is not evidence of improvement. |
| A2, B4 | Should | **Partly.** Kiana renewed access on 30 November; the MS2-code retry passed. New key expiry: 7 December. The missing pre-MS2 native run remains a historical limitation. | Remove the hidden variable gate in `features.yml`, add a visible status badge, and save real scheduled evidence before this deadline. A manual retry is not a scheduled-run check. |
| A3 | Should | **Not yet.** The published eight-event sample cannot rebuild the old 83-event study. | Prefer a clearly labelled new baseline comparison on the expanded stored data, with the exact event IDs, snapshot, split dates and command. Keep old numbers as dated development history. |
| A4 | Should | **Partly.** Recent pair history now exists alongside cumulative history in `compute.py`. | Actually compare them; a new time window alone does not settle the old-history concern. |
| A5 | Should | **Not yet.** Existing features count match appearances, not distinct people. | At minimum report non-mirror metrics and explain repeated-player dependence. A simple earlier distinct-player count per Leader is preferable to adding a new Elo subsystem; implement/verify it or mark that part honestly as not yet. Do not repeat the unverified 125-mirror count as current evidence. |
| B3 | Should | **Partly.** `PAIR_WEIGHT=64` and `MIN_PAIR_MATCHES=5` are unchanged in `compute.py`. | Report their fixed later-sample results. Explain the five-game record's 5/69 contribution without claiming the earlier tiny loss difference establishes the best setting. |
| E2 | Should | **Not yet.** The local schema-migration path targets the draft group v2. | Create a named training feature view and remove “draft” from the new production-facing training interface, with explicit version migration/readback. Local migration code is not completion of this point. |
| E3 | Could | **Not yet.** Scripts still use bare imports and pytest path entries. | Make package execution work consistently, including callers/Docker/workflows, and annotate public interfaces if time allows. Otherwise explain the remaining limitation. |
| E4 | Could | **Partly.** `docs/MS3_FEATURE_CHANGES.md` records current behavior, but the README still contains substantial dated MS2 status. | Keep setup/run/data location in README and move dated evidence into docs with working links. |
| E5 | Could | **Not yet.** New assessed changes remain local/uncommitted. | Publish in reviewable steps early enough to observe CI and scheduled operation. Do not repeat the deadline-evening publication pattern. |

## What must remain true

- Preserve date-grouped history updates and match-key/row-loss validation.
- Validate stored output by reading it back; do not stop at a successful upload.
- Check swapped trained-model predictions as well as the lookup; two orientations
  of one physical match must stay in the same split and count once in metrics.
- Record source versions, feature names, model settings, seed, dependency lock,
  split dates, predictions and metrics so the comparison can be rerun.
- Date-based replay remains preliminary where historical publication time is
  unverified; do not silently upgrade it to fully verified historical availability.
- Register model versions with evidence; make promotion an explicit quality
  decision. If the trained candidate fails to improve, report the failure honestly.

The editorial has eleven grouped entries, covering every A1–A6, B1–B4 and E1–E5
label. The peer reviews also praise same-day safety, reproducibility, readback and
lookup symmetry: preserve those strengths while adding the new training code.

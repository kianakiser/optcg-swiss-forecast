"""Compare past windows on one snapshot. Never read or update registry aliases."""

import argparse
from datetime import date, timedelta, datetime, timezone
import json
from pathlib import Path

import pandas as pd

from optcg.features.store import KEYS, connect
from optcg.training.data import read_feature_view
from optcg.training.evaluate import evaluate, select_model
from optcg.training.model import fit_model
from optcg.training.rotation import partitions, test_scores, weekly_protocol


def windows(base, start, end):
    # Include the week containing the first day. Score only the requested dates.
    first_tuesday = start - timedelta(days=(start.weekday() - 1) % 7)
    for thursday in pd.date_range(first_tuesday + timedelta(days=9), end + timedelta(days=2), freq="W-THU"):
        yield "weekly", weekly_protocol(base, thursday.date())
    for month in pd.date_range(start, end - timedelta(days=1), freq="MS"):
        month_start = month.date()
        validation = (month_start - timedelta(days=1)).replace(day=1)
        stop = min(end, (month_start + timedelta(days=32)).replace(day=1))
        yield "monthly", {**base, "train_before": validation.isoformat(),
                          "validation_before": month_start.isoformat(), "final_test_start": month_start.isoformat(),
                          "final_test_end_exclusive": stop.isoformat()}


def replay(frame, base, start, end, monthly_detail=None):
    frame = frame.sort_values(["date"] + KEYS).reset_index(drop=True)
    fixed = fit_model(frame.loc[frame.date < base["train_before"]])
    current = {"weekly": fixed, "monthly": fixed}
    rows = []
    for cadence, protocol in windows(base, start, end):
        if protocol["train_before"] < base["train_before"]:
            raise ValueError("Validation must follow the reference model’s training period")
        train, validation, test = partitions(frame, protocol)
        test = test.loc[test.date >= start.isoformat()]
        methods, metrics, _, _ = evaluate(train, validation, current[cadence])
        chosen, decision = select_model(metrics, protocol["practical_gain_over_leader"])
        current[cadence] = methods[chosen]
        scores = test_scores({**methods, "fixed": fixed}, chosen, test)
        if monthly_detail is not None:
            # Break cross-month weeks at midnight for like-for-like reporting only.
            for month, subset in test.groupby(test.date.str[:7]):
                monthly_detail.append({"cadence": cadence, "month": month, "matches": len(subset),
                                       **{key: float(((model.probabilities(subset) - subset.label) ** 2).mean())
                                          for key, model in {**methods, "fixed": fixed}.items()}})
        row = {"cadence": cadence, "train_before": protocol["train_before"],
               "validation_end": (date.fromisoformat(protocol["validation_before"]) - timedelta(days=1)).isoformat(),
               "test_start": max(protocol["final_test_start"], start.isoformat()),
               "test_end": (date.fromisoformat(protocol["final_test_end_exclusive"]) - timedelta(days=1)).isoformat(),
               "training_matches": len(train), "validation_matches": len(validation),
               "validation_events": validation.tournament_id.nunique(),
               "events": test.tournament_id.nunique(), "matches": len(test), "decision": decision,
               "validation_gain": metrics["incumbent"]["brier"] - metrics["boosted"]["brier"],
               **{name: metric["brier"] for name, metric in scores.items()}}
        rows.append(row)
        print(cadence, row["test_start"], len(test), decision, flush=True)
    return pd.DataFrame(rows)


def main():
    base = json.loads(Path("config/training_protocol.json").read_text())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-date", type=date.fromisoformat, required=True)
    start = parser.parse_args().from_date
    # Tuesday is exclusive. Report only weeks that have finished.
    today = datetime.now(timezone.utc).date()
    end = today - timedelta(days=(today.weekday() - 1) % 7)
    if start.day != 1 or start >= end - timedelta(days=31):
        parser.error("Start on the first of a month at least 32 days before the cutoff")
    frame, source = read_feature_view(connect(), end.isoformat())
    detail = []
    rows = replay(frame, base, start, end, detail)
    pd.DataFrame(detail).to_csv("replay_months.csv", index=False)
    rows.to_csv("replay.csv", index=False)
    Path("source.json").write_text(json.dumps(source))


if __name__ == "__main__":
    main()

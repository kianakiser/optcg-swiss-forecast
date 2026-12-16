"""Compare past windows on one snapshot. Never read or update registry aliases."""

import argparse
from datetime import date, timedelta, datetime, timezone
import json
from pathlib import Path

import pandas as pd

from optcg.features.store import KEYS, connect
from optcg.training.data import read_feature_view
from optcg.training.evaluate import score_models, select_model
from optcg.training.model import MatchupModel, fit_model
from optcg.training.rotation import partitions, test_scores, weekly_protocol


def windows(base, start, end):
    # The first test Tuesday must fall on or after the requested start.
    for thursday in pd.date_range(start + timedelta(days=9), end + timedelta(days=2), freq="W-THU"):
        yield "weekly", weekly_protocol(base, thursday.date())
    for month in pd.date_range(start, end - timedelta(days=1), freq="MS"):
        month_start = month.date()
        validation = (month_start - timedelta(days=1)).replace(day=1)
        stop = min(end, (month_start + timedelta(days=32)).replace(day=1))
        yield "monthly", {**base, "train_before": validation.isoformat(),
                          "validation_before": month_start.isoformat(), "final_test_start": month_start.isoformat(),
                          "final_test_end_exclusive": stop.isoformat()}


def replay(frame, base, start, end):
    frame = frame.sort_values(["date"] + KEYS).reset_index(drop=True)
    fixed = fit_model(frame.loc[frame.date < base["train_before"]])
    current = {"weekly": fixed, "monthly": fixed}
    rows = []
    for cadence, protocol in windows(base, start, end):
        if protocol["train_before"] < base["train_before"]:
            raise ValueError("Validation must follow the reference model’s training period")
        train, validation, test = partitions(frame, protocol)
        methods = {name: MatchupModel(name) for name in ("constant", "leader", "pair")}
        methods.update(incumbent=current[cadence], boosted=fit_model(train))
        metrics, _, _ = score_models(methods, validation)
        chosen, decision = select_model(metrics, protocol["practical_gain_over_leader"])
        current[cadence] = methods[chosen]
        scores = test_scores({**methods, "fixed": fixed}, chosen, test)
        row = {"cadence": cadence, "train_before": protocol["train_before"],
               "test_start": protocol["final_test_start"],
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
    rows = replay(frame, base, start, end)
    rows.to_csv("replay.csv", index=False)
    Path("source.json").write_text(json.dumps(source))


if __name__ == "__main__":
    main()

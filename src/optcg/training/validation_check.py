"""Compare validation windows locally. Never publish, promote, or score a test week."""

import argparse
from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from optcg.features.store import KEYS, connect
from optcg.training.data import VIEW_NAME, VIEW_VERSION, validate_frame
from optcg.training.evaluate import score_models
from optcg.training.final_test import DEVELOPMENT_SHA256, sha256
from optcg.training.model import MatchupModel, fit_model
from optcg.training.promotion import select_weekly
from optcg.training.rotation import VALIDATION_WEEKS, read_protocol, weekly_protocol
from optcg.training.tracking import read_incumbent
from optcg.training.uncertainty import paired_interval


WEEK = timedelta(weeks=1)


def compare(frame, end: date, incumbent=None):
    """Use the same early fit for both windows, then check a later fit on the last week."""
    if end.weekday() != 1:
        raise ValueError("Validation ends on Monday, so the exclusive boundary must be Tuesday")
    start, last = end - VALIDATION_WEEKS * WEEK, end - WEEK
    prior = frame.loc[frame.date < end.isoformat()].sort_values(["date"] + KEYS)
    validate_frame(prior)
    train = prior.loc[prior.date < start.isoformat()]
    wide = prior.loc[prior.date >= start.isoformat()]
    short = wide.loc[wide.date >= last.isoformat()]
    if train.empty or short.empty or wide.date.min() >= last.isoformat():
        raise ValueError("Need training history and observations in both parts of validation")

    methods = {"pair": MatchupModel("pair"), "boosted": fit_model(train)}
    if incumbent is not None:
        methods["incumbent"] = incumbent
    scores, _, events = score_models(methods, wide)
    latest_train = prior.loc[prior.date < last.isoformat()]
    latest = fit_model(latest_train)
    week_scores, _, week_events = score_models({**methods, "later_fit": latest}, short)

    decision = select_weekly(events, incumbent.kind if incumbent else None)

    def summary(first, metrics, table, difference):
        return {"from": first.isoformat(), "through": (end - timedelta(days=1)).isoformat(),
                "matches": int(table.matches.sum()), "tournaments": len(table),
                "largest_event_fraction": float(table.matches.max() / table.matches.sum()),
                "brier": {name: result["brier"] for name, result in metrics.items()},
                "pair_minus_model": difference}

    full = summary(start, scores, events, decision["uncertainty"]["pair_minus_boosted"])
    week = summary(last, week_scores, week_events, paired_interval(week_events))
    week["pair_minus_later_fit"] = paired_interval(week_events, "pair", "later_fit")
    if incumbent is not None:
        full["incumbent_minus_model"] = decision["uncertainty"]["incumbent_minus_boosted"]
        week["incumbent_minus_later_fit"] = paired_interval(week_events, "incumbent", "later_fit")

    # Keep the model fixed. Each physical match counts once in the 12-week score.
    weekly = []
    for i in range(VALIDATION_WEEKS):
        first = start + i * WEEK
        part = events.loc[(events.date >= first.isoformat()) & (events.date < (first + WEEK).isoformat())]
        weekly.append({"from": first.isoformat(), "tournaments": len(part),
                       "matches": int(part.matches.sum()),
                       "pair_minus_model": float(((part.pair - part.boosted) * part.matches).sum()
                                                 / part.matches.sum()) if len(part) else None})
    return {"training_matches": len(train), "later_training_matches": len(latest_train),
            "weekly_decision": decision, "twelve_weeks": full, "one_week": week, "weekly": weekly}


def development_check(base):
    path = Path("models/final_test/development.csv")
    if sha256(path) != DEVELOPMENT_SHA256:
        raise ValueError("Expected the verified MS3 development snapshot")
    cutoff = date.fromisoformat(base["final_test_start"])
    end = cutoff - timedelta(days=(cutoff.weekday() - 1) % 7)
    frame = pd.read_csv(path, float_precision="round_trip")
    return {"source": "MS3 development rehearsal", "sha256": DEVELOPMENT_SHA256,
            **compare(frame, end)}


def live_check(base, today):
    protocol = weekly_protocol(base, today)
    end = date.fromisoformat(protocol["validation_before"])
    if end - VALIDATION_WEEKS * WEEK < date.fromisoformat(base["final_test_end_exclusive"]):
        raise ValueError("Wait until the full validation window follows the original MS3 test")
    store = connect().get_feature_store()
    view = store.get_feature_view(name=VIEW_NAME, version=VIEW_VERSION)
    frame = view.query.read(dataframe_type="pandas")
    # The registry reader verifies that a fitted version did not learn from
    # these rows. Pair has no fitted parameters. Prior validation can overlap.
    with TemporaryDirectory() as folder:
        incumbent, version = read_incumbent(Path(folder), initial=False,
                                            validation_start=protocol["train_before"])
    return {"source": f"{VIEW_NAME} v{VIEW_VERSION}", "incumbent": version,
            **compare(frame, end, incumbent)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Read the existing Hopsworks view and W&B best")
    args = parser.parse_args()
    base = read_protocol()
    result = live_check(base, datetime.now(UTC).date()) if args.live else development_check(base)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()

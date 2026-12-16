"""Move weekly boundaries without changing the submitted MS3 protocol."""

from datetime import date, timedelta

import pandas as pd

from optcg.training.data import split_by_date, validate_frame
from optcg.training.evaluate import score_models


def weekly_protocol(base: dict, today: date) -> dict:
    """Use the last Thursday's run date even if Actions starts late."""
    thursday = today - timedelta(days=(today.weekday() - 3) % 7)
    # End on Monday. Tuesday and Wednesday allow time for late results.
    end = thursday - timedelta(days=2)
    test = end - timedelta(days=7)
    validation = test - timedelta(days=7)
    return {**base, "rotation": "weekly", "train_before": validation.isoformat(),
            "validation_before": test.isoformat(), "final_test_start": test.isoformat(),
            "final_test_end_exclusive": end.isoformat()}


def partitions(frame: pd.DataFrame, protocol: dict):
    """Hold out the last week before fitting or choosing a model."""
    validate_frame(frame)
    start = protocol["train_before"]
    stop = protocol["validation_before"]
    end = protocol["final_test_end_exclusive"]
    if not start < stop < end or stop != protocol["final_test_start"]:
        raise ValueError("Invalid chronological boundaries")
    train, validation = split_by_date(frame, start, stop)
    test = frame.loc[(frame.date >= stop) & (frame.date < end)].copy()
    if test.empty:
        raise ValueError("No matches in the test period")
    return train, validation, test


def test_scores(models, chosen, test):
    """Score only after selection. These results never decide promotion."""
    checks = {k: v for k, v in models.items() if k != "boosted_without_recent_pair"}
    scores, _, _ = score_models(checks, test)
    return {**scores, "selected": scores[chosen]}

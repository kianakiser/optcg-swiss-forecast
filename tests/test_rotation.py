from datetime import date
import json
from pathlib import Path

import pandas as pd
import pytest

from optcg.features.store import prepare_frame
from optcg.training.replay import replay, windows
from optcg.training.rotation import partitions, read_protocol, weekly_protocol
from optcg.training.run import train_run


BASE = json.loads(Path("config/training_protocol.json").read_text())


def test_thursday_dates_move_and_ignore_delays():
    plan = weekly_protocol(BASE, date(2026, 12, 17))
    assert plan["train_before"] == "2026-12-01"
    assert plan["validation_before"] == "2026-12-08"
    assert plan["final_test_end_exclusive"] == "2026-12-15"
    assert weekly_protocol(BASE, date(2026, 12, 18)) == plan
    assert weekly_protocol(BASE, date(2026, 12, 24))["train_before"] == "2026-12-08"
    assert weekly_protocol(BASE, date(2027, 1, 7))["final_test_end_exclusive"] == "2027-01-05"
    assert BASE["train_before"] == "2026-04-01"


def test_weekly_selection_cannot_use_test_winners(tmp_path):
    protocol = weekly_protocol(BASE, date(2026, 12, 17))
    rows = [dict(tournament_id=day, date=day, phase=1, round=1, table=i+1,
                 leader_1="A", leader_2="B", label=i%2)
            for day in ("2026-11-30", "2026-12-01", "2026-12-07", "2026-12-08", "2026-12-14")
            for i in range(40)]
    frame = prepare_frame(rows).assign(source_fetched_at="2026-12-16")
    train, val, test = partitions(frame, protocol)
    assert (len(train), len(val), len(test)) == (40, 80, 80)
    with pytest.raises(ValueError, match="test period"):
        partitions(pd.concat([train, val]), protocol)
    first = train_run(frame, {}, protocol, tmp_path, False, False)
    events = pd.read_csv(next(tmp_path.glob("*/events.csv")))
    assert events.groupby("split").matches.sum().to_dict() == {"train": 40, "validation": 80, "test": 80}
    assert set(events.loc[events.split == "test", "tournament_id"]) == set(test.tournament_id)
    frame.loc[frame.date >= "2026-12-08", "label"] = 1
    second = train_run(frame, {}, protocol, tmp_path, False, False)
    assert first["scores"] == second["scores"]
    assert first["chosen_model"] == second["chosen_model"]
    assert first["test_scores"]["selected"] == first["test_scores"][first["chosen_model"]]


def test_training_and_replay_reject_changed_model_settings(tmp_path):
    path = tmp_path / "protocol.json"
    path.write_text(json.dumps({**BASE, "settings": {**BASE["settings"], "max_depth": 6}}))
    with pytest.raises(ValueError, match="frozen training protocol"):
        read_protocol(path)


def test_replay_cannot_test_on_original_validation_matches():
    with pytest.raises(ValueError, match="2026-07-01"):
        replay(pd.DataFrame(), BASE, date(2026, 6, 1), date(2026, 9, 1))


def test_replay_covers_only_completed_weeks():
    plans = list(windows(BASE, date(2026, 9, 1), date(2026, 12, 15)))
    assert {kind for kind, _ in plans} == {"weekly"}
    weeks = [plan for _, plan in plans]
    assert len(weeks) == 15
    assert weeks[0]["final_test_start"] == "2026-09-01"
    assert weeks[-1]["final_test_end_exclusive"] == "2026-12-15"
    for prev, cur in zip(weeks, weeks[1:]):
        assert prev["final_test_end_exclusive"] == cur["final_test_start"]
        assert prev["validation_before"] == cur["train_before"]


def test_replay_scores_each_week_once():
    dates = ["2026-02-01", "2026-08-10", "2026-08-27", "2026-09-02", "2026-09-11"]
    rows = [dict(tournament_id=day, date=day, phase=1, round=1, table=i+1,
                 leader_1="A", leader_2="B", label=i % 2) for day in dates for i in range(10)]
    frame = prepare_frame(rows).assign(source_fetched_at="2026-12-16")
    scores = replay(frame, BASE, date(2026, 9, 1), date(2026, 9, 15))
    assert scores["cadence"].tolist() == ["weekly", "weekly"]
    assert scores["matches"].tolist() == [10, 10]
    assert {"boosted_without_recent_pair", "boosted", "constant", "leader", "pair"} <= set(scores)
    assert scores["constant"].eq(0.25).all()


def test_replay_matches_calendar_months_even_if_weeks_cross_boundaries():
    # The first test week begins on 30 June. Only July games count.
    dates = ["2026-02-01", "2026-06-24", "2026-06-30", "2026-07-01", "2026-07-08",
             "2026-07-15", "2026-07-22", "2026-07-29", "2026-08-02"]
    rows = [dict(tournament_id=day, date=day, phase=1, round=1, table=i+1,
                 leader_1="A", leader_2="B", label=i%2) for day in dates for i in range(10)]
    frame = prepare_frame(rows).assign(source_fetched_at="2026-12-16")
    detail = []
    scores = replay(frame, BASE, date(2026, 7, 1), date(2026, 8, 4), detail)
    assert scores.iloc[0]["test_start"] == "2026-07-01"
    assert scores.iloc[0]["validation_end"] == "2026-06-29"
    assert scores.groupby("cadence").matches.sum().to_dict() == {"weekly": 60}
    breakdown = pd.DataFrame(detail)
    assert set(breakdown["cadence"]) == {"weekly"}
    assert breakdown.groupby("month").matches.sum().to_dict() == {"2026-07": 50, "2026-08": 10}
    assert (breakdown["pair"] * breakdown["matches"]).sum() == pytest.approx(
        (scores["pair"] * scores["matches"]).sum())

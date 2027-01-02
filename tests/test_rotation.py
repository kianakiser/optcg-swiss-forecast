from datetime import date, timedelta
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
    assert plan["train_before"] == "2026-09-15"
    assert plan["validation_weeks"] == 12
    assert "practical_gain_over_leader" not in plan
    assert BASE["practical_gain_over_leader"] == .0025
    assert weekly_protocol(BASE, date(2026, 12, 17), validation_weeks=1)["train_before"] == "2026-12-01"
    assert plan["validation_before"] == "2026-12-08"
    assert plan["final_test_end_exclusive"] == "2026-12-15"
    assert weekly_protocol(BASE, date(2026, 12, 18)) == plan
    assert weekly_protocol(BASE, date(2026, 12, 24))["train_before"] == "2026-09-22"
    january = weekly_protocol(BASE, date(2027, 1, 7))
    assert january["train_before"] == "2026-10-06"
    assert january["validation_before"] == "2026-12-29"
    assert january["final_test_end_exclusive"] == "2027-01-05"
    assert BASE["train_before"] == "2026-04-01"


def test_weekly_selection_cannot_use_test_winners(tmp_path):
    protocol = weekly_protocol(BASE, date(2026, 12, 17))
    rows = [dict(tournament_id=day, date=day, phase=1, round=1, table=i+1,
                 leader_1="A", leader_2="B", label=i%2)
            for day in ("2026-09-14", "2026-09-15", "2026-12-07", "2026-12-08", "2026-12-14")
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
    assert first["uncertainty"] == second["uncertainty"]
    assert first["selection_reason"] == second["selection_reason"]
    assert len(list(tmp_path.glob("*/pair.joblib"))) == 2
    assert len(list(tmp_path.glob("*/boosted.joblib"))) == 2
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
        start = date.fromisoformat(cur["train_before"])
        assert start - date.fromisoformat(prev["train_before"]) == timedelta(days=7)
        assert date.fromisoformat(cur["validation_before"]) - start == timedelta(weeks=12)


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
    assert scores["chosen_model"].eq("incumbent").all()
    assert scores["selection_reason"].str.contains("Too few").all()
    assert "pair_minus_incumbent_lower" in scores and "pair_minus_boosted_upper" in scores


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


@pytest.mark.parametrize("today, cutoff", [
    (date(2026, 12, 30), "2026-12-29"),
    (date(2026, 12, 31), "2026-12-29"),
    (date(2027, 1, 6), "2027-01-05"),
])
def test_check_next_reads_upcoming_data_and_model_without_training(tmp_path, monkeypatch, today, cutoff):
    from unittest.mock import Mock
    from optcg.training import run

    dates = pd.date_range(end=pd.Timestamp(cutoff) - pd.Timedelta(days=1), periods=93)
    rows = [dict(tournament_id=str(i), date=str(d.date()), phase=1, round=1, table=1,
                 leader_1="A", leader_2="B", label=i % 2) for i, d in enumerate(dates)]
    frame = prepare_frame(rows).assign(source_fetched_at=str(today))
    read = Mock(return_value=(frame, {}))
    saved = Mock()
    monkeypatch.setattr(run, "connect", lambda: "project")
    monkeypatch.setattr(run, "read_feature_view", read)
    monkeypatch.setattr(run, "read_incumbent", lambda directory, initial, validation_start: (saved, "saved:v0"))
    monkeypatch.setattr(run, "track", lambda *a: pytest.fail("No writes during the check"))
    monkeypatch.setattr(run, "train_run", lambda *a: pytest.fail("No training during the check"))
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    run.check_next(BASE, today)
    read.assert_called_once_with("project", cutoff)
    assert "label" not in saved.probabilities.call_args.args[0]
    assert "Training: 2 matches" in summary.read_text()
    assert "Validation: 84 matches" in summary.read_text()
    assert "Test: 7 matches" in summary.read_text()
    assert "Loaded best: saved:v0" in summary.read_text()


def test_check_next_refuses_an_incomplete_test_week(monkeypatch):
    from optcg.training import run

    monkeypatch.setattr(run, "connect", lambda: pytest.fail("Too soon to check the next week"))
    with pytest.raises(ValueError, match="incomplete"):
        run.check_next(BASE, date(2027, 1, 1))


def test_weekly_summary_is_written_only_after_registry_verification(tmp_path, monkeypatch):
    from optcg.training import run
    from optcg.training.model import MatchupModel

    plan = weekly_protocol(BASE, date(2027, 1, 7))
    rows = [dict(tournament_id=day, date=day, phase=1, round=1, table=i + 1,
                 leader_1="A", leader_2="B", label=i % 2)
            for day in ("2026-10-05", "2026-12-28", "2026-12-29") for i in range(4)]
    frame = prepare_frame(rows).assign(source_fetched_at="2026-12-30")
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(run, "read_incumbent", lambda *a, **kw: (MatchupModel("pair"), "saved:v0"))

    def bad_alias(*args):
        raise RuntimeError("registry mismatch")

    monkeypatch.setattr(run, "track", bad_alias)
    with pytest.raises(RuntimeError, match="registry mismatch"):
        run.train_run(frame, {}, plan, tmp_path, True, False)
    assert not summary.exists()
    monkeypatch.setattr(run, "track", lambda *a: {"best_artifact": "saved:v0", "candidate_artifact": "new:v1",
                                                 "pair_candidate_artifact": "pair:v1"})
    run.train_run(frame, {}, plan, tmp_path, True, False)
    assert "4 training, 4 validation, 4 test" in summary.read_text()
    assert "Verified best: saved:v0" in summary.read_text()
    assert "Pair rule: pair:v1" in summary.read_text()
    assert "Too few validation tournaments" in summary.read_text()


def test_live_training_waits_for_dates_after_ms3_test(tmp_path):
    plan = weekly_protocol(BASE, date(2026, 12, 31))
    with pytest.raises(ValueError, match="MS3 test"):
        train_run(pd.DataFrame(), {}, plan, tmp_path, True, False)
    assert not list(tmp_path.iterdir())


def test_old_producer_dates_are_readable_but_cannot_start_new_training():
    legacy = weekly_protocol(BASE, date(2027, 1, 7), validation_weeks=1)
    current = weekly_protocol(BASE, date(2027, 1, 7))
    for bad in (legacy, dict(current, train_before=legacy["train_before"]),
                dict(current, final_test_end_exclusive="2027-01-06")):
        with pytest.raises(ValueError, match="12 validation weeks"):
            partitions(pd.DataFrame(), bad)
    with pytest.raises(ValueError, match="Unknown weekly"):
        weekly_protocol(BASE, date(2027, 1, 7), validation_weeks=True)


def test_weekly_test_outcomes_change_error_but_never_selection(tmp_path, monkeypatch):
    from optcg.training import run
    from optcg.training.model import MatchupModel

    plan = weekly_protocol(BASE, date(2027, 1, 7))
    start = date.fromisoformat(plan["train_before"])
    rows = []
    for i in range(-1, 13):
        day = (start + timedelta(weeks=i)).isoformat()
        for table in range(1, 41):
            rows.append(dict(tournament_id=day, date=day, phase=1, round=1, table=table,
                             leader_1="A", leader_2="B", label=int(table <= 30)))
    frame = prepare_frame(rows).assign(source_fetched_at="2027-01-07")
    monkeypatch.setattr(run, "read_incumbent", lambda *a, **kw: (MatchupModel("pair"), "pair:v1"))
    monkeypatch.setattr(run, "track", lambda *a: {"best_artifact": "saved:v1", "candidate_artifact": "new:v1",
                                                 "pair_candidate_artifact": "pair:v2"})
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    trial = []
    for outcome in (0, 1):
        frame.loc[frame.date >= plan["final_test_start"], "label"] = outcome
        trial.append(train_run(frame, {}, plan, tmp_path, True, False))
    first, second = trial
    assert first["validation"]["events"] == first["promotion_policy"]["minimum_events"]
    assert first["test_scores"]["selected"] != second["test_scores"]["selected"]
    for name in ("scores", "uncertainty", "selection", "selection_reason", "chosen_model"):
        assert first[name] == second[name]

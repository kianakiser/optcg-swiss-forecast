from datetime import date
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest

from optcg.features.store import prepare_frame
from optcg.monitoring import biggest_change, first_score_date, warnings_for, weekly_results
from optcg.training.final_test import MODEL_ARTIFACT
from optcg.training.model import MatchupModel
from optcg.training.rotation import read_protocol, weekly_protocol


TODAY = date(2026, 12, 30)


def matches(*days):
    rows = [dict(tournament_id=day, date=day, phase=1, round=1, table=1,
                 leader_1="A", leader_2="B", label=1) for day in days]
    return prepare_frame(rows).assign(source_fetched_at="2026-12-30")


def test_only_verified_versions_can_score_after_selection():
    protocol = weekly_protocol(read_protocol(), TODAY)
    assert first_score_date(MODEL_ARTIFACT, {}) == date(2026, 10, 1)
    assert first_score_date("new:v1", protocol) == date(2026, 12, 15)
    assert first_score_date("unknown:v2", {}) is None
    assert first_score_date("new:v1", dict(protocol, validation_before="2026-12-18")) is None
    assert first_score_date("new:v1", dict(protocol, final_test_end_exclusive="invalid")) is None


def test_score_same_matches_and_leave_upcoming_thursday_test_closed():
    frame = matches("2026-12-14", "2026-12-15", "2026-12-21", "2026-12-22")
    frame["leader_1_win_rate"] = .75
    frame["leader_2_win_rate"] = .25
    frame["matchup_win_rate"] = .6
    frame.loc[frame.date == "2026-12-21", "label"] = 0
    results = weekly_results(frame, MatchupModel("constant"), date(2026, 12, 15), TODAY)
    assert len(results) == 8
    assert "model" not in results[-2] and "pair" in results[-2]
    last = results[-1]
    assert (last["start"], last["end"]) == ("2026-12-15", "2026-12-21")
    assert last["matches"] == last["events"] == 2
    assert last["model"] == .25
    assert last["pair"] == pytest.approx((.4**2 + .6**2) / 2)
    assert last["leader"] == pytest.approx((.25**2 + .75**2) / 2)


def test_missing_model_dates_leave_rules_and_warn():
    results = weekly_results(matches("2026-12-18"), MatchupModel("constant"), None, TODAY)
    assert "pair" in results[-1] and "model" not in results[-1]
    assert "shift" not in results[-1]
    assert any("Only rules" in message for message in warnings_for(results))


@pytest.mark.parametrize("day, count, reason", [
    ("2026-12-14", 0, "No matches"), ("2026-12-15", 1, "mirror"),
])
def test_unscorable_weeks_keep_counts_without_zero_scores(day, count, reason):
    frame = matches(day).assign(leader_2="A")
    results = weekly_results(frame, MatchupModel("constant"), date(2026, 10, 1), TODAY)
    assert results[-1]["matches"] == count
    assert not {"model", "pair", "leader"}.intersection(results[-1])
    assert any(reason in message for message in warnings_for(results))


def test_shift_counts_both_sides_mirrors_and_missing_leaders():
    before = pd.DataFrame(dict(leader_1=["A", "B"], leader_2=["A", "A"]))
    after = pd.DataFrame(dict(leader_1=["B"], leader_2=["C"]))
    assert biggest_change(before, after) == {
        "leader": "A", "before_pct": 75, "now_pct": 0, "change_pp": -75,
    }


def test_alerts_use_absolute_shift_and_match_weighted_error():
    prior = [{"model": .1, "matches": 9}] + [{"model": .3, "matches": 1}] * 3
    for week in prior:
        week["shift"] = {"change_pp": 4}
    last = {"matches": 4, "model": .2, "pair": .19, "leader": .21, "shift": {"change_pp": -5}}
    messages = warnings_for([*prior, last])
    assert any("percentage points" in m for m in messages)
    assert any("Pair" in m for m in messages)
    assert not any("Leader rule" in m for m in messages)
    assert any("0.150000" in m for m in messages)
    prior[0]["shift"]["change_pp"] = -6
    assert not any("percentage points" in m for m in warnings_for([*prior, last]))


def test_reuse_only_a_verified_upload(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import monitor_report as report

    rows = [{"matches": 2, "events": 1, "model": .23, "pair": .24, "leader": .25},
            {"matches": 0, "events": 0}]
    values = list(report.points(rows))
    assert "brier/model" not in values[1]
    run = Mock(job_type="monitor", config={"model_version": "test:v1"})
    run.history.return_value = [{"_step": 2}, *reversed(values)]
    api = Mock()
    api.runs.return_value = [run]
    monkeypatch.setattr(report.wandb, "Api", lambda: api)
    monkeypatch.setattr(report.wandb, "init", Mock(side_effect=AssertionError("duplicate run")))
    assert report.save_metrics("Monitor", run.config, values, []) is run
    run.history.return_value = values[:1]
    assert not report.same_history(run, values)
    run.history.return_value = [{**values[0], "brier/model": .24}, values[1]]
    assert not report.same_history(run, values)
    run.history.return_value = [values[0], {**values[1], "brier/model": 0}]
    assert not report.same_history(run, values)

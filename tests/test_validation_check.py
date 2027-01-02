from datetime import date, timedelta
import json
from unittest.mock import Mock

import pytest

from optcg.features.store import prepare_frame
from optcg.training import validation_check as check
from optcg.training.model import MatchupModel
from optcg.training.rotation import read_protocol


END = date(2026, 12, 29)


def sample():
    # One tournament in each week and a further tournament reserved for testing.
    rows = []
    for i in range(14):
        day = END - timedelta(weeks=i)
        for table in range(1, 7):
            rows.append(dict(date=day.isoformat(), tournament_id=str(i), phase=1, round=1,
                             table=table, leader_1="A", leader_2="B", label=table % 2))
    return prepare_frame(rows).assign(source_fetched_at="2027-01-07")


def test_same_fit_in_both_windows_and_later_fit_only_in_last_week(monkeypatch):
    frame = sample()
    trained, scored = [], []
    score = check.score_models

    def fit(rows):
        trained.append((len(rows), rows.date.max()))
        return MatchupModel("leader")

    def record(models, rows):
        scored.append((models.copy(), rows.date.min(), rows.date.max()))
        return score(models, rows)

    monkeypatch.setattr(check, "fit_model", fit)
    monkeypatch.setattr(check, "score_models", record)
    result = check.compare(frame, END)
    assert trained == [(6, "2026-09-29"), (72, "2026-12-15")]
    assert scored[0][1:] == ("2026-10-06", "2026-12-22")
    assert scored[1][1:] == ("2026-12-22", "2026-12-22")
    assert scored[0][0]["boosted"] is scored[1][0]["boosted"]
    assert "later_fit" not in scored[0][0]
    assert result["one_week"]["matches"] == 6
    assert result["one_week"]["pair_minus_model"]["lower"] is None
    assert result["twelve_weeks"]["matches"] == sum(w["matches"] for w in result["weekly"]) == 72
    assert result["twelve_weeks"]["tournaments"] == 12
    assert json.dumps(result, allow_nan=False)


def test_test_week_winners_have_no_effect():
    frame = sample()
    first = check.compare(frame, END)
    frame.loc[frame.date >= END.isoformat(), "label"] = 1
    assert check.compare(frame, END) == first


def test_window_boundaries_and_missing_weeks():
    rows = sample()
    with pytest.raises(ValueError, match="Tuesday"):
        check.compare(rows, END + timedelta(days=1))
    with pytest.raises(ValueError, match="training history"):
        check.compare(rows[rows.date >= "2026-10-06"], END)
    with pytest.raises(ValueError, match="observations"):
        check.compare(rows[rows.date != "2026-12-22"], END)
    result = check.compare(rows[rows.date != "2026-10-13"], END)
    assert result["weekly"][1]["pair_minus_model"] is None
    assert result["twelve_weeks"]["tournaments"] == 11


def test_modified_development_file_stops_before_reading(monkeypatch):
    monkeypatch.setattr(check, "sha256", lambda _: "changed")
    with pytest.raises(ValueError, match="verified MS3"):
        check.development_check(read_protocol())


def test_december_window_stops_before_connecting(monkeypatch):
    connect = Mock()
    monkeypatch.setattr(check, "connect", connect)
    with pytest.raises(ValueError, match="original MS3 test"):
        check.live_check(read_protocol(), date(2026, 12, 31))
    connect.assert_not_called()


def test_january_checks_current_model_lineage_before_scoring(monkeypatch):
    connect, registry = Mock(), Mock()
    view = connect.return_value.get_feature_store.return_value.get_feature_view
    view.return_value.query.read.return_value = sample()
    monkeypatch.setattr(check, "connect", connect)
    monkeypatch.setattr(check, "read_incumbent", registry)
    registry.side_effect = ValueError("Overlapping training dates")
    with pytest.raises(ValueError, match="dates"):
        check.live_check(read_protocol(), date(2027, 1, 7))
    registry.side_effect = None
    registry.return_value = MatchupModel("pair"), "team/project/optcg-pair:v0"
    result = check.live_check(read_protocol(), date(2027, 1, 7))
    view.assert_called_with(name="matchup_training", version=1)
    assert registry.call_args.kwargs == {"initial": False, "validation_start": "2026-10-06"}
    assert result["weekly_decision"]["chosen_model"] == "incumbent"
    assert result["weekly_decision"]["uncertainty"]["pair_minus_incumbent"]["difference"] == 0
    assert result["twelve_weeks"]["from"] == "2026-10-06"
    assert result["one_week"]["through"] == "2026-12-28"
    assert result["twelve_weeks"]["incumbent_minus_model"]["difference"] == 0
    assert "incumbent_minus_later_fit" in result["one_week"]

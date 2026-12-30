from datetime import date
from math import isclose

from optcg.features.compute import build_history, compute_features, matchup_probability
from optcg.training.model import FEATURES


def match(day, leader_1="A", leader_2="B", label=1):
    return {"date": day, "leader_1": leader_1, "leader_2": leader_2, "label": label}


def test_same_date_and_future_results_cannot_change_features():
    first = match("2026-01-01")
    same_day = match("2026-01-01", label=0)
    tomorrow = match("2026-01-02")
    rows = list(compute_features([tomorrow, first, same_day]))
    assert rows[0]["leader_1_matches"] == rows[1]["leader_1_matches"] == 0
    assert rows[0]["matchup_win_rate"] == rows[1]["matchup_win_rate"] == 0.5
    assert rows[2]["leader_1_matches"] == 2
    assert rows[2]["leader_1_win_rate"] == 0.5
    changed = list(compute_features([first, same_day, {**tomorrow, "label": 0}]))
    assert rows[0] == changed[0] and rows[1] == changed[1]
    assert rows[2]["matchup_win_rate"] == changed[2]["matchup_win_rate"]


def test_recent_window_includes_28_days_ago_and_excludes_29():
    rows = list(compute_features([
        match("2026-01-01", label=0),
        match("2026-01-02"),
        match("2026-01-30"),
    ]))
    assert rows[-1]["leader_1_matches"] == 2
    assert rows[-1]["leader_1_recent_matches"] == 1
    assert rows[-1]["leader_1_recent_win_rate"] == 1


def test_pair_rule_uses_the_recorded_fallback_and_smoothing():
    assert matchup_probability(0.6, 0.5, 4, 4) == 0.55
    assert isclose(matchup_probability(0.6, 0.5, 4, 5), (4 + 64 * 0.55) / 69)
    for n in (0, 4, 5, 20):
        wins = n * 0.6
        forward = matchup_probability(0.7, 0.4, wins, n)
        reverse = matchup_probability(0.4, 0.7, n - wins, n)
        assert isclose(forward + reverse, 1)


def test_mirror_has_half_probability_and_counts_each_meeting_once():
    history = [match("2026-01-01", "A", "A") for _ in range(5)]
    rows = list(compute_features(history + [match("2026-01-02", "A", "A")]))
    assert rows[-1]["leader_1_matches"] == 10
    assert rows[-1]["matchup_matches"] == 5
    assert rows[-1]["matchup_win_rate"] == 0.5


def test_unseen_leader_has_a_neutral_rate_and_no_support():
    rows = list(compute_features([
        match("2026-01-01"),
        match("2026-01-02", "new", "B"),
    ]))
    assert rows[-1]["leader_1_win_rate"] == 0.5
    assert rows[-1]["leader_1_matches"] == 0
    assert rows[-1]["leader_1_recent_matches"] == 0


def test_recent_pair_history_expires_without_losing_cumulative_history():
    history = [match("2026-01-01", label=0) for _ in range(8)]
    history += [match("2026-01-02") for _ in range(5)]
    query = match("2026-01-30")
    result = list(compute_features(history + [query]))[-1]
    assert result["matchup_matches"] == 13
    assert result["matchup_recent_matches"] == 5
    assert result["matchup_recent_win_rate"] == 1
    assert result["matchup_win_rate"] < 0.5
    assert list(compute_features(history + [{**query, "label": 0}]))[-1]["matchup_recent_win_rate"] == 1
    future = list(compute_features(history + [query, match("2026-01-31")]))
    assert future[-2] == result


def test_recent_pair_is_symmetric_and_same_day_results_do_not_leak():
    history = [match("2026-01-01") for _ in range(5)]
    rows = list(compute_features(history + [match("2026-01-02"), match("2026-01-02", "B", "A")]))
    assert rows[-1]["matchup_recent_matches"] == rows[-2]["matchup_recent_matches"] == 5
    assert isclose(rows[-1]["matchup_recent_win_rate"] + rows[-2]["matchup_recent_win_rate"], 1)
    mirror = list(compute_features([match("2026-01-01", "A", "A"), match("2026-01-02", "A", "A")]))[-1]
    assert mirror["matchup_recent_matches"] == 1
    assert mirror["matchup_recent_win_rate"] == 0.5


def test_new_win_updates_both_leaders_only_on_later_dates():
    history = [match("2026-01-01", label=int(i < 6)) for i in range(10)]
    incoming = match("2026-01-02", label=1)
    later = match("2026-01-03")
    rows = list(compute_features([*history, incoming, later]))
    assert rows[-2]["label"] == 1
    assert rows[-2]["leader_1_win_rate"] == 6 / 10
    assert rows[-2]["leader_2_win_rate"] == 4 / 10
    assert rows[-1]["leader_1_win_rate"] == 7 / 11
    assert rows[-1]["leader_2_win_rate"] == 4 / 11


def test_forecast_inputs_match_all_twelve_training_features():
    matches = [
        match("2027-01-01", "B", "A"),
        match("2026-12-03", "A", "C", 0),
        match("2026-12-04", "B", "A", 0),
        match("2026-12-15", "C", "B"),
        *[match("2026-12-29", label=i % 2) for i in range(4)],
        match("2027-01-01", "A", "A"),
        match("2027-01-01", "C", "A"),
    ]
    for row in compute_features(matches):
        history = build_history(iter(matches), date.fromisoformat(row["date"]))
        inputs = history.features(row["leader_1"], row["leader_2"])
        assert inputs == {name: row[name] for name in FEATURES}


def test_forecast_excludes_same_day_and_future_results_and_expires_inactive_days():
    matches = [
        match("2027-01-02", label=0),
        match("2026-12-03", label=0),  # 29 days before the forecast
        match("2027-01-01", label=0),
        match("2026-12-04"),           # exactly 28 days before
    ]
    features = build_history(matches, date(2027, 1, 1)).features("A", "B")
    assert features["matchup_matches"] == 2
    assert features["leader_1_win_rate"] == 0.5
    assert features["matchup_recent_matches"] == 1
    assert features["leader_1_recent_win_rate"] == 1
    later = build_history(matches, date(2027, 2, 1)).features("A", "B")
    assert later["matchup_matches"] == 4
    assert later["leader_1_recent_matches"] == later["matchup_recent_matches"] == 0
    assert later["leader_2_recent_win_rate"] == later["matchup_recent_win_rate"] == 0.5


def test_forecast_queries_do_not_record_results_or_change_other_pairings():
    matches = [match("2026-12-30") for _ in range(5)] + [match("2026-12-30", "C", "A")]
    history = build_history(matches, date(2026, 12, 31))
    forward = history.features("A", "B")
    reverse = history.features("B", "A")
    assert isclose(forward["matchup_win_rate"] + reverse["matchup_win_rate"], 1)
    assert history.features("A", "A")["matchup_win_rate"] == 0.5
    assert history.features("new", "A")["leader_1_matches"] == 0
    assert history.features("A", "B") == forward
    forward["matchup_matches"] = 0
    assert history.features("A", "B")["matchup_matches"] == 5

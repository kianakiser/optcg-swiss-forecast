import json

import pandas as pd
import pytest

from optcg.training.uncertainty import paired_interval


def events():
    return pd.DataFrame({"tournament_id": ["a", "b"], "matches": [10, 90],
                         "pair": [0.20, 0.30], "boosted": [0.30, 0.20]})


def test_weights_matches_but_resamples_whole_tournaments():
    result = paired_interval(events())
    assert result == {"reference": "pair", "candidate": "boosted", "events": 2, "matches": 100,
                      "difference": pytest.approx(0.08), "lower": pytest.approx(-0.10),
                      "upper": pytest.approx(0.10), "draws": 10000, "seed": 42}
    assert json.loads(json.dumps(result, allow_nan=False)) == result


def test_tournaments_are_paired_and_order_sets_the_sign():
    table = events().assign(incumbent=[0.21, 0.31])
    # The methods differ by exactly 0.01 at both tournaments, despite different scores.
    for a, b, gain in [("incumbent", "pair", 0.01), ("pair", "incumbent", -0.01)]:
        result = paired_interval(table, a, b, seed=7, draws=100)
        assert result["seed"] == 7 and result["draws"] == 100
        for field in ("difference", "lower", "upper"):
            assert result[field] == pytest.approx(gain)


def test_one_tournament_reports_only_the_observed_difference():
    result = paired_interval(events().iloc[:1])
    assert result["difference"] == pytest.approx(-0.1)
    assert result["lower"] is None and result["upper"] is None
    assert json.loads(json.dumps(result, allow_nan=False)) == result


@pytest.mark.parametrize("field,value", [
    ("tournament_id", "b"), ("tournament_id", None), ("tournament_id", " "),
    ("matches", 0), ("matches", -1), ("matches", 2.5), ("matches", float("nan")),
    ("pair", float("inf")), ("pair", -0.1), ("boosted", 1.01), ("boosted", float("nan")),
])
def test_rejects_invalid_summaries(field, value):
    table = events().astype({"matches": float})
    table.loc[0, field] = value
    with pytest.raises(ValueError):
        paired_interval(table)


@pytest.mark.parametrize("kwargs", [
    {"candidate": "missing"}, {"candidate": "pair"}, {"reference": "matches"},
    {"draws": 0}, {"draws": 2.5}, {"seed": -1}, {"seed": True},
])
def test_rejects_invalid_comparisons(kwargs):
    with pytest.raises(ValueError):
        paired_interval(events(), **kwargs)


def test_empty_period_has_no_comparison():
    with pytest.raises(ValueError):
        paired_interval(events().iloc[:0])


def test_accepts_score_models_output_including_a_mirror_only_event():
    from optcg.training.evaluate import score_models
    from optcg.training.model import MatchupModel

    rows = pd.DataFrame({
        "tournament_id": ["a", "a", "b"], "date": ["2026-02-01"] * 3,
        "phase": [1, 1, 1], "round": [1, 1, 1], "table": [1, 2, 1],
        "leader_1": ["A", "A", "A"], "leader_2": ["B", "C", "A"],
        "label": [1, 0, 1], "matchup_win_rate": [0.7, 0.3, 0.5],
    })
    models = {name: MatchupModel(name) for name in ("constant", "pair")}
    metrics, _, by_event = score_models(models, rows)
    result = paired_interval(by_event, "constant", "pair")
    assert result["matches"] == 3
    assert result["difference"] == pytest.approx(metrics["constant"]["brier"] - metrics["pair"]["brier"])

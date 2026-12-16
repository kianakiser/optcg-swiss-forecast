from types import SimpleNamespace

import joblib
import numpy as np
import pandas as pd
import pytest

from optcg.features.store import prepare_frame
from optcg.training.data import read_feature_view, split_by_date, validate_frame
from optcg.training.model import FEATURES, fit_model, inputs, swap


def frame():
    rows = []
    for day in ['2026-03-01', '2026-04-01', '2026-06-30', '2026-07-01']:
        for index in range(20):
            rows.append(dict(tournament_id='event-' + day, date=day, phase=1, round=1,
                             table=index + 1, leader_1='A', leader_2='B', label=index % 2))
    return prepare_frame(rows).assign(source_fetched_at='2026-11-30T12:00:00Z')


def test_date_split_keeps_dates_and_physical_matches_separate_and_test_closed():
    data = frame()
    train, validation = split_by_date(data, '2026-04-01', '2026-07-01')
    assert set(train['date']) == {'2026-03-01'}
    assert set(validation['date']) == {'2026-04-01', '2026-06-30'}
    assert not set(train['tournament_id']) & set(validation['tournament_id'])
    with pytest.raises(ValueError, match='coverage'):
        split_by_date(data, '2024-01-01', '2024-02-01')


def test_fitted_predictions_are_reproducible_symmetric_and_survive_serialization(tmp_path):
    train, validation = split_by_date(frame(), '2026-04-01', '2026-07-01')
    first, second = fit_model(train), fit_model(train)
    p = first.probabilities(validation)
    np.testing.assert_array_equal(p, second.probabilities(validation))
    np.testing.assert_allclose(p + first.probabilities(swap(validation)), 1)
    mirrors = validation.assign(leader_2=validation['leader_1'])
    np.testing.assert_array_equal(first.probabilities(mirrors), 0.5)
    path = tmp_path / 'model.joblib'
    joblib.dump(first, path)
    np.testing.assert_array_equal(joblib.load(path).probabilities(validation), p)
    assert 'label' not in first.features and 'tournament_id' not in first.features


def test_input_validation_rejects_missing_invalid_or_leaking_rows():
    data = frame()
    with pytest.raises(ValueError, match='finite'):
        inputs(data.assign(leader_1_win_rate=np.nan), FEATURES)
    with pytest.raises(ValueError, match='Duplicate'):
        validate_frame(pd.concat([data, data.iloc[:1]]))
    with pytest.raises(ValueError, match='Winner'):
        validate_frame(data.assign(label=2))
    with pytest.raises(ValueError, match='both'):
        fit_model(data.assign(label=1))


def test_training_reads_defined_view_with_labels_and_exclusive_cutoff():
    data = frame().loc[lambda d: d['date'] < '2026-07-01']
    calls = []
    def training_data(**kwargs):
        calls.append(kwargs)
        return data.drop(columns='label'), data[['label']]
    view = SimpleNamespace(training_data=training_data, get_last_accessed_training_dataset=lambda: 3)
    group = SimpleNamespace(select_all=lambda: 'defined query')
    def make_view(**kwargs):
        assert kwargs['name'] == 'matchup_training' and kwargs['labels'] == ['label']
        return view
    store = SimpleNamespace(get_feature_group=lambda **kwargs: group, get_or_create_feature_view=make_view)
    actual, metadata = read_feature_view(SimpleNamespace(get_feature_store=lambda: store), '2026-07-01')
    assert len(actual) == 60 and metadata['training_dataset_version'] == 3
    assert calls[0]['end_time'] == '2026-07-01' and calls[0]['training_helper_columns']


def test_replacement_requires_practical_gain_and_keeps_incumbent_on_tie():
    from optcg.training.evaluate import select_model

    scores = {name: {"brier": score} for name, score in
              {"constant": .25, "leader": .249, "pair": .248, "boosted": .247}.items()}
    assert select_model(scores, .0025) == ("pair", "initial_baseline")
    scores["boosted"]["brier"] = .244
    assert select_model(scores, .0025) == ("boosted", "initial_candidate")
    scores["incumbent"] = {"brier": .244}
    assert select_model(scores, .0025) == ("incumbent", "retain_incumbent")
    scores["incumbent"]["brier"] = .248
    assert select_model(scores, .0025) == ("boosted", "replace_incumbent")


def test_player_coverage_counts_one_person_once_per_leader(tmp_path):
    import json
    from optcg.training.player_coverage import distinct_players

    rows = frame().iloc[:2]
    pairings = [dict(phase=1, round=1, table=index, player1="same-player", player2=f"other-{index}")
                for index in (1, 2)]
    (tmp_path / "event-2026-03-01.json").write_text(json.dumps({"pairings": pairings}))
    result = distinct_players(rows, tmp_path).set_index("leader")
    assert result.loc["A"].to_dict() == {"match_appearances": 2, "distinct_player_ids": 1}
    assert result.loc["B"].to_dict() == {"match_appearances": 2, "distinct_player_ids": 2}


@pytest.mark.parametrize("reference", ["leader", "incumbent"])
@pytest.mark.parametrize("candidate, expected", [
    (0.2402999999, "boosted"),
    (0.2403, "boosted"),
    (0.2403000001, "incumbent"),
])
def test_selection_includes_exact_decimal_margin(reference, candidate, expected):
    from optcg.training.evaluate import select_model

    scores = {name: {"brier": 0.25} for name in ("constant", "leader", "pair", "incumbent")}
    scores[reference]["brier"] = 0.2428
    scores["boosted"] = {"brier": candidate}
    assert select_model(scores, 0.0025)[0] == expected


@pytest.mark.parametrize("copy_on_write", [False, True])
@pytest.mark.parametrize("kind,expected", [("pair", 0.6), ("leader", 0.625)])
def test_rule_prediction_keeps_input_rates_unchanged(copy_on_write, kind, expected):
    from optcg.training.model import MatchupModel

    with pd.option_context("mode.copy_on_write", copy_on_write):
        matches = pd.DataFrame({
            "leader_1": ["A", "A"], "leader_2": ["A", "B"],
            "leader_1_win_rate": [0.75, 0.75], "leader_2_win_rate": [0.75, 0.5],
            "matchup_win_rate": [0.7, 0.6],
        })
        original = matches.copy()
        result = MatchupModel(kind).probabilities(matches)
        np.testing.assert_array_equal(result, [0.5, expected])
        pd.testing.assert_frame_equal(matches, original)

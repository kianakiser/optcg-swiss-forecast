import pandas as pd
import pytest

from optcg.training.promotion import MIN_EVENTS, select_weekly


def events(pair, new, saved=None, count=MIN_EVENTS):
    rows = pd.DataFrame({"tournament_id": range(count), "matches": 90,
                         "pair": pair, "boosted": new})
    if saved is not None:
        rows["incumbent"] = saved
    return rows


def test_consistent_gain_below_old_margin_is_enough():
    vote = select_weekly(events(.2454, .2450, .2451), "gradient_boosting")
    assert vote["chosen_model"] == "boosted"
    assert vote["selection"] == "replace_incumbent"
    for key in ("incumbent_minus_boosted", "pair_minus_boosted"):
        interval = vote["uncertainty"][key]
        assert 0 < interval["lower"] < .0025
        assert interval["draws"] == 10_000


@pytest.mark.parametrize("new,saved,choice", [
    (.2448, .2448, "incumbent"),  # Trained models tied, both ahead of Pair.
    (.2448, .2447, "incumbent"),
    (.2460, .2448, "incumbent"),
    (.2450, .2450, "pair"),       # Neither trained method adds value.
    (.2460, .2470, "pair"),
])
def test_comparison_with_saved_trees(new, saved, choice):
    vote = select_weekly(events(.245, new, saved), "gradient_boosting")
    assert vote["chosen_model"] == choice


def test_a_small_point_gain_with_mixed_tournaments_favours_simplicity():
    rows = events(.245, [.246, .2439] * 6, [.244, .2459] * 6)
    vote = select_weekly(rows, "gradient_boosting")
    assert vote["chosen_model"] == "pair"
    for key in ("pair_minus_incumbent", "pair_minus_boosted"):
        result = vote["uncertainty"][key]
        assert result["lower"] < 0 < result["difference"] < result["upper"]


def test_saved_pair_is_kept_without_republishing_as_best_unless_beaten():
    vote = select_weekly(events(.245, .246, .245), "pair")
    assert vote["chosen_model"] == "incumbent"
    assert vote["selection"] == "retain_incumbent"
    assert select_weekly(events(.245, .244, .245), "pair")["chosen_model"] == "boosted"


def test_evidence_floor_and_first_registration():
    for n in [1, MIN_EVENTS - 1]:
        vote = select_weekly(events(.24, .22, .23, count=n), "gradient_boosting")
        assert vote["chosen_model"] == "incumbent"
        assert "Too few" in vote["selection_reason"]
        assert select_weekly(events(.24, .22, count=n), None)["chosen_model"] == "pair"
    assert select_weekly(events(.245, .244), None)["chosen_model"] == "boosted"
    assert select_weekly(events(.245, .246), None)["chosen_model"] == "pair"


def test_missing_saved_scores_are_never_treated_as_a_first_run():
    with pytest.raises(ValueError, match="supplied together"):
        select_weekly(events(.24, .23), "gradient_boosting")

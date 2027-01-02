"""Choose what to serve using validation tournaments only."""

import pandas as pd

from optcg.training.uncertainty import paired_interval


# A project safeguard against switching on only a handful of tournaments.
# Twelve is one event per validation week on average, not a power guarantee.
MIN_EVENTS = 12
DRAWS = 10_000
SEED = 42


def select_weekly(by_event: pd.DataFrame, incumbent_kind: str | None) -> dict:
    """Prefer the simpler Pair rule unless a trained model reliably improves on it."""
    has_best = incumbent_kind is not None
    if has_best != ("incumbent" in by_event):
        raise ValueError("The saved version and its validation scores must be supplied together")
    comparisons = [("pair", "boosted")]
    if has_best:
        comparisons.extend([("incumbent", "boosted"), ("pair", "incumbent")])
    intervals = {
        f"{left}_minus_{right}": paired_interval(by_event, left, right, draws=DRAWS, seed=SEED)
        for left, right in comparisons
    }

    def wins(comparison):
        # Lower Brier is better. A positive reference minus candidate favours the candidate.
        low = intervals[comparison]["lower"]
        return low is not None and low > 0

    def decision(chosen, reason):
        if chosen == "incumbent":
            action = "retain_incumbent"
        elif has_best:
            action = "replace_incumbent"
        else:
            action = "initial_candidate" if chosen == "boosted" else "initial_baseline"
        return {"chosen_model": chosen, "selection": action, "selection_reason": reason,
                "uncertainty": intervals,
                "promotion_policy": {"name": "paired_tournament_bootstrap_v1",
                                     "metric": "brier", "confidence": 0.95,
                                     "draws": DRAWS, "seed": SEED, "minimum_events": MIN_EVENTS,
                                     "default": "pair", "requires_positive_lower_bound": True}}

    if len(by_event) < MIN_EVENTS:
        if has_best:
            return decision("incumbent", "Too few validation tournaments to change the saved version.")
        return decision("pair", "Too few validation tournaments and no saved version. Start with Pair.")

    if wins("pair_minus_boosted"):
        if not has_best:
            return decision("boosted", "The new model reliably beat Pair. No saved version was available.")
        if wins("incumbent_minus_boosted"):
            return decision("boosted", "The new model reliably beat both Pair and the saved version.")
        return decision("incumbent", "The new model beat Pair but did not reliably beat the saved version.")
    if incumbent_kind == "pair":
        return decision("incumbent", "The saved Pair rule still qualifies. Keep its existing version.")
    if has_best and wins("pair_minus_incumbent"):
        return decision("incumbent", "Only the saved version reliably beat Pair.")
    return decision("pair", "No model reliably beat Pair. Use the simpler rule.")

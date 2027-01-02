"""Estimate uncertainty from saved tournament-level Brier scores."""

import numpy as np
import pandas as pd


def paired_interval(by_event: pd.DataFrame, reference: str = "pair", candidate: str = "boosted",
                    *, draws: int = 10000, seed: int = 42) -> dict:
    """Positive differences favour the candidate. Both methods see the same draws.

    Resample whole tournaments with replacement, keeping each match equally
    weighted. A single tournament cannot show variation between tournaments.
    """
    if type(draws) is not int or draws <= 0 or type(seed) is not int or seed < 0:
        raise ValueError("Use a positive integer draw count and a nonnegative integer seed")
    for name in (reference, candidate):
        if (not isinstance(name, str) or not name or name.endswith("_nonmirror")
                or name in {"date", "tournament_id", "matches", "nonmirror_matches"}):
            raise ValueError("Choose all-match Brier score columns")
    if reference == candidate:
        raise ValueError("Choose two different model columns")
    required = {"tournament_id", "matches", reference, candidate}
    if (not isinstance(by_event, pd.DataFrame) or by_event.empty or not by_event.columns.is_unique
            or required - set(by_event.columns)):
        raise ValueError("Expected tournament IDs, match counts and both Brier scores")
    ids = by_event["tournament_id"]
    if ids.isna().any() or ids.astype(str).str.strip().eq("").any() or ids.duplicated().any():
        raise ValueError("Expected one summary per distinct tournament ID")
    counts = by_event["matches"].to_numpy(dtype=float, na_value=np.nan)
    if not np.isfinite(counts).all() or (counts <= 0).any() or (counts % 1 != 0).any():
        raise ValueError("Each tournament needs a positive integer match count")
    scores = by_event[[reference, candidate]].to_numpy(dtype=float, na_value=np.nan)
    if not np.isfinite(scores).all() or (scores < 0).any() or (scores > 1).any():
        raise ValueError("Brier scores must be finite and between zero and one")

    events = len(by_event)
    baseline, challenger = scores.T
    difference = np.average(baseline, weights=counts) - np.average(challenger, weights=counts)
    lower = upper = None
    if events > 1:
        indices = np.random.default_rng(seed).integers(0, events, size=(draws, events))
        # A tournament mean times its match count gives the total error.
        total_differences = (baseline - challenger) * counts
        samples = total_differences[indices].sum(axis=1) / counts[indices].sum(axis=1)
        lower, upper = np.quantile(samples, [0.025, 0.975]).tolist()
    return {"reference": reference, "candidate": candidate, "events": events,
            "matches": int(counts.sum()), "difference": float(difference),
            "lower": lower, "upper": upper, "draws": draws, "seed": seed}

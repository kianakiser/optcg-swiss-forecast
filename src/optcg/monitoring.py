"""Measure changes on completed tournament matches without fitting or choosing a model."""

from datetime import date, timedelta

import pandas as pd

from optcg.training.data import validate_frame
from optcg.training.evaluate import score_models
from optcg.training.final_test import MODEL_ARTIFACT
from optcg.training.model import MatchupModel
from optcg.training.rotation import VALIDATION_WEEKS, read_protocol, weekly_protocol


WEEK = timedelta(days=7)
SHIFT_ALERT_PP = 5.0


def first_score_date(version: str, protocol: dict) -> date | None:
    """Keep the MS3 benchmark closed. For newer versions check the producer's split."""
    base = read_protocol()
    if version == MODEL_ARTIFACT:
        return date.fromisoformat(base["final_test_end_exclusive"])
    if not isinstance(protocol, dict) or protocol.get("rotation") != "weekly":
        return None
    # Earlier weekly producers used one validation week and omitted this field.
    # Check the saved split against its own schedule, even after the change to 12.
    weeks = protocol.get("validation_weeks", 1)
    if type(weeks) is not int:
        return None
    try:
        end = date.fromisoformat(protocol["final_test_end_exclusive"])
        expected = weekly_protocol(base, end + timedelta(days=2), validation_weeks=weeks)
    except (KeyError, ValueError, TypeError, OverflowError):
        return None
    dates = ("train_before", "validation_before", "final_test_start", "final_test_end_exclusive")
    if any(protocol.get(key) != expected[key] for key in dates):
        return None
    return date.fromisoformat(expected["final_test_start"])


def biggest_change(previous: pd.DataFrame, current: pd.DataFrame) -> dict:
    """Each match contributes two Leader appearances, including in a mirror."""
    def shares(rows):
        return pd.concat([rows.leader_1, rows.leader_2]).value_counts(normalize=True) * 100

    before, now = shares(previous).align(shares(current), fill_value=0)
    difference = now - before
    leader = difference.abs().sort_index().idxmax()
    return {"leader": str(leader), "before_pct": float(before[leader]),
            "now_pct": float(now[leader]), "change_pp": float(difference[leader])}


def weekly_results(frame: pd.DataFrame, model: MatchupModel, eligible: date | None,
                   today: date) -> list[dict]:
    """Use the same Tuesday–Monday periods as the last eight Thursday slots."""
    cutoff = weekly_protocol(read_protocol(), today)["final_test_end_exclusive"]
    end = date.fromisoformat(cutoff)
    history = frame.loc[frame.date < cutoff].copy()
    validate_frame(history)

    def week(start):
        return history.loc[(history.date >= start.isoformat()) &
                           (history.date < (start + WEEK).isoformat())]

    # Four earlier weeks provide a reference for the first displayed week.
    weeks = [week(end - n * WEEK) for n in range(12, 0, -1)]
    results = []
    for i in range(4, len(weeks)):
        start = end - (12 - i) * WEEK
        rows, prior = weeks[i], weeks[i - 4:i]
        item = {"start": start.isoformat(), "end": (start + WEEK - timedelta(days=1)).isoformat(),
                "matches": len(rows), "events": int(rows.tournament_id.nunique())}
        if len(rows) and all(len(part) for part in prior):
            item["shift"] = biggest_change(pd.concat(prior), rows)
        if (rows.leader_1 != rows.leader_2).any():
            methods = {"leader": MatchupModel("leader"), "pair": MatchupModel("pair")}
            # A selected rule is also a baseline. Score it once, and only mark
            # it as selected in weeks outside its training and validation data.
            selected = eligible is not None and start >= eligible
            key = model.kind if model.kind in methods else "model"
            if selected:
                methods[key] = model
            scores, _, _ = score_models(methods, rows)
            item.update({name: values["brier"] for name, values in scores.items()})
            if selected and key != "model":
                item["model"] = item[key]
        results.append(item)
    return results


def warnings_for(results: list[dict]) -> list[str]:
    """Flag individual observations for review. These checks never promote a model."""
    current, prior = results[-1], results[-5:-1]
    warnings = []
    if not current["matches"]:
        return ["No matches in the latest week. Check the daily runs and tournament coverage."]
    if "shift" not in current:
        warnings.append("At least one of the four reference weeks is empty. Leader change unavailable.")
    else:
        # Small tournament pools can move by five points every week.
        change = abs(current["shift"]["change_pp"])
        previous = [abs(row["shift"]["change_pp"]) for row in prior if "shift" in row]
        if change >= SHIFT_ALERT_PP and len(previous) == 4 and change > max(previous):
            warnings.append("The biggest Leader share change exceeded each of the prior four weeks "
                            "and reached at least five percentage points.")
    if "pair" not in current:
        warnings.append("Only mirror matches this week. No scores to compare.")
    elif "model" not in current:
        warnings.append("No verified test period for this model this week. Only rules were scored.")
    else:
        for method in ("pair", "leader"):
            if current["model"] > current[method]:
                warnings.append(f"The {method.title()} rule had a lower Brier score this week.")
        if len(prior) == 4 and all("model" in row for row in prior):
            average = sum(r["model"] * r["matches"] for r in prior) / sum(r["matches"] for r in prior)
            if current["model"] > average:
                warnings.append(f"Model error rose above its previous four weeks ({average:.6f}).")
    return warnings

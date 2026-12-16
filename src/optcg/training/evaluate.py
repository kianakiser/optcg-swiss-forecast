"""Compare every rule on the same untouched physical validation matches."""

from decimal import Decimal

import pandas as pd

from optcg.features.store import KEYS
from optcg.training.model import BASE_FEATURES, MatchupModel, fit_model


def evaluate(train: pd.DataFrame, validation: pd.DataFrame,
             incumbent: MatchupModel | None = None) -> tuple[dict, dict, pd.DataFrame, pd.DataFrame]:
    models = {name: MatchupModel(name) for name in ("constant", "leader", "pair")}
    models["boosted"] = fit_model(train)
    models["boosted_without_recent_pair"] = fit_model(train, BASE_FEATURES)
    if incumbent is not None:
        models["incumbent"] = incumbent

    metrics, predictions, by_event = score_models(models, validation)
    return models, metrics, predictions, by_event


def score_models(models: dict[str, MatchupModel], matches: pd.DataFrame) -> tuple[dict, pd.DataFrame, pd.DataFrame]:
    predictions = matches[KEYS + ["date", "leader_1", "leader_2", "label"]].copy()
    nonmirror = predictions["leader_1"] != predictions["leader_2"]
    if not nonmirror.any():
        raise ValueError("Evaluation needs non-mirror matches")
    losses = pd.DataFrame(index=predictions.index)
    metrics = {}
    for name, model in models.items():
        predictions[name] = model.probabilities(matches)
        losses[name] = (predictions[name] - predictions["label"]) ** 2
        metrics[name] = {"brier": float(losses[name].mean()),
                         "nonmirror_brier": float(losses.loc[nonmirror, name].mean())}

    event = predictions[["tournament_id", "date"]]
    grouped = event.assign(matches=1, nonmirror_matches=nonmirror.astype(int))
    event_results = grouped.groupby(["tournament_id", "date"]).sum()
    for name in models:
        event_results[name] = event.assign(loss=losses[name]).groupby(["tournament_id", "date"])["loss"].mean()
        event_results[f"{name}_nonmirror"] = (
            event.loc[nonmirror].assign(loss=losses.loc[nonmirror, name])
            .groupby(["tournament_id", "date"])["loss"].mean()
        )
    return metrics, predictions, event_results.reset_index()


def select_model(metrics: dict, margin: float) -> tuple[str, str]:
    # Compare the recorded decimal scores so an exact gain of 0.0025 qualifies.
    threshold = Decimal(str(margin))
    scores = {name: Decimal(str(result["brier"])) for name, result in metrics.items()}
    baseline = min(("constant", "leader", "pair"), key=scores.__getitem__)
    qualifies = scores["leader"] - scores["boosted"] >= threshold and scores["boosted"] < scores[baseline]
    if "incumbent" in scores:
        if qualifies and scores["incumbent"] - scores["boosted"] >= threshold:
            return "boosted", "replace_incumbent"
        return "incumbent", "retain_incumbent"
    if qualifies:
        return "boosted", "initial_candidate"
    return baseline, "initial_baseline"

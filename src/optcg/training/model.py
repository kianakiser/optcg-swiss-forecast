"""A small fixed model, with the same orientation rules as the baselines."""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingClassifier


BASE_FEATURES = (
    "leader_1_win_rate", "leader_2_win_rate", "matchup_win_rate",
    "leader_1_recent_win_rate", "leader_2_recent_win_rate",
    "leader_1_matches", "leader_2_matches", "matchup_matches",
    "leader_1_recent_matches", "leader_2_recent_matches",
)
RECENT_PAIR_FEATURES = ("matchup_recent_win_rate", "matchup_recent_matches")
FEATURES = BASE_FEATURES + RECENT_PAIR_FEATURES
MODEL_SETTINGS = dict(n_estimators=100, max_depth=2, min_samples_leaf=20,
                      learning_rate=0.05, random_state=42)


def swap(frame: pd.DataFrame) -> pd.DataFrame:
    """Swap the two Leaders; a pair's match count does not change."""
    other = frame.copy()
    for name in frame:
        if name.startswith("leader_1"):
            second = name.replace("leader_1", "leader_2", 1)
            if second in frame:
                other[name], other[second] = frame[second], frame[name]
    for name in ("matchup_win_rate", "matchup_recent_win_rate"):
        if name in other:
            other[name] = 1 - frame[name]
    if "label" in other:
        other["label"] = 1 - frame["label"]
    return other


def inputs(frame: pd.DataFrame, features: tuple[str, ...]) -> pd.DataFrame:
    values = frame.loc[:, list(features)].apply(pd.to_numeric, errors="raise")
    if not np.isfinite(values.to_numpy()).all():
        raise ValueError("Model inputs must be finite numbers")
    for name in features:
        column = values[name]
        if "win_rate" in name and not column.between(0, 1).all():
            raise ValueError(f"Invalid probability: {name}")
        if "matches" in name and ((column < 0).any() or (column % 1 != 0).any()):
            raise ValueError(f"Invalid match count: {name}")
    return values


@dataclass
class MatchupModel:
    kind: str
    estimator: GradientBoostingClassifier | None = None
    features: tuple[str, ...] = FEATURES

    def probabilities(self, frame: pd.DataFrame) -> np.ndarray:
        if self.kind == "leader":
            probability = ((frame["leader_1_win_rate"] + 1 - frame["leader_2_win_rate"]) / 2).to_numpy(copy=True)
        elif self.kind == "pair":
            probability = frame["matchup_win_rate"].to_numpy(dtype=float, copy=True)
        elif self.kind == "constant":
            probability = np.full(len(frame), 0.5)
        elif self.kind == "gradient_boosting" and self.estimator is not None:
            forward = self.estimator.predict_proba(inputs(frame, self.features))[:, 1]
            reverse = self.estimator.predict_proba(inputs(swap(frame), self.features))[:, 1]
            probability = (forward + 1 - reverse) / 2
        else:
            raise ValueError("Unknown or unfitted matchup model")
        probability = np.asarray(probability, dtype=float)
        probability[frame["leader_1"].to_numpy() == frame["leader_2"].to_numpy()] = 0.5
        if not np.isfinite(probability).all() or ((probability < 0) | (probability > 1)).any():
            raise ValueError("Model returned an invalid probability")
        return probability


def fit_model(frame: pd.DataFrame, features: tuple[str, ...] = FEATURES) -> MatchupModel:
    """Augment only the training partition; splits are made before this call."""
    if set(frame["label"].unique()) != {0, 1}:
        raise ValueError("Training requires both winner labels")
    augmented = pd.concat([frame, swap(frame)], ignore_index=True)
    estimator = GradientBoostingClassifier(**MODEL_SETTINGS)
    estimator.fit(inputs(augmented, features), augmented["label"])
    return MatchupModel("gradient_boosting", estimator, features)

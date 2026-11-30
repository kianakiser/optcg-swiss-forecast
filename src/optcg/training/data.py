"""Read a defined feature view; keep identities/dates out of model inputs."""

import pandas as pd

from optcg.features.store import KEYS
from optcg.training.model import FEATURES, inputs


VIEW_NAME = "matchup_training"
VIEW_VERSION = 1
HELPERS = ["date", "leader_1", "leader_2", "source_fetched_at"]


def read_feature_view(project, before: str) -> tuple[pd.DataFrame, dict]:
    store = project.get_feature_store()
    group = store.get_feature_group(name="match_features", version=1)
    view = store.get_or_create_feature_view(
        name=VIEW_NAME, version=VIEW_VERSION, query=group.select_all(),
        labels=["label"], training_helper_columns=HELPERS,
        description="Matchup inputs with date-grouped history; historical publication timing unverified.",
    )
    features, labels = view.training_data(
        end_time=before, primary_key=True, event_time=True,
        training_helper_columns=True, statistics_config=False,
    )
    if labels is None or not features.index.equals(labels.index):
        raise ValueError("Feature-view labels are missing or not aligned")
    frame = features.copy()
    frame["label"] = labels["label"].to_numpy()
    validate_frame(frame)
    if (frame["date"] >= before).any():
        raise ValueError("Feature view returned rows beyond its exclusive cutoff")
    return frame, {"feature_group": "match_features", "feature_group_version": 1,
                   "feature_view": VIEW_NAME, "feature_view_version": VIEW_VERSION,
                   "training_dataset_version": view.get_last_accessed_training_dataset(),
                   "end_exclusive": before, "historical_publication_times_verified": False}


def validate_frame(frame: pd.DataFrame) -> None:
    required = set(KEYS + HELPERS + ["label"]) | set(FEATURES)
    if frame.empty or required - set(frame.columns):
        raise ValueError("Training frame is empty or missing required columns")
    if frame[list(required)].isna().any().any():
        raise ValueError("Training frame has missing required values")
    if frame.duplicated(KEYS).any():
        raise ValueError("Duplicate physical match in training data")
    days = pd.to_datetime(frame["date"], errors="raise")
    if not (days.dt.strftime("%Y-%m-%d") == frame["date"]).all():
        raise ValueError("Training dates must use YYYY-MM-DD")
    if (frame.groupby("tournament_id")["date"].nunique() > 1).any():
        raise ValueError("A tournament has conflicting dates")
    if not frame["label"].isin([0, 1]).all():
        raise ValueError("Winner labels must be zero or one")
    inputs(frame, FEATURES)


def split_by_date(frame: pd.DataFrame, train_before: str,
                  validation_before: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Exclusive cutoffs keep every physical match and date in one partition."""
    if train_before >= validation_before:
        raise ValueError("Training cutoff must precede validation cutoff")
    validate_frame(frame)
    train = frame.loc[frame["date"] < train_before].copy()
    validation = frame.loc[(frame["date"] >= train_before) & (frame["date"] < validation_before)].copy()
    if train.empty or validation.empty:
        raise ValueError("Historical coverage is insufficient for the fixed date split")
    return train, validation

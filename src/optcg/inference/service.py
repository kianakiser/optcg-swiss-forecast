"""Build a checked history and model together. Save each forecast before returning it."""

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Literal
from uuid import uuid4

import pandas as pd
from pydantic import BaseModel, Field
from wandb.errors import AuthenticationError

from optcg.features.compute import MIN_PAIR_MATCHES, MatchHistory, build_history
from optcg.features.store import connect
from optcg.training.data import VIEW_NAME, VIEW_VERSION, validate_frame
from optcg.training.model import FEATURES, MatchupModel
from optcg.training.tracking import read_incumbent


class SnapshotInfo(BaseModel):
    mode: Literal["live", "replay"]
    revision: str
    model_version: str
    model_kind: str
    as_of: date
    latest_match_date: date
    last_result_fetched_at: datetime
    loaded_at: datetime
    history_size: int
    warnings: list[str]
    refresh_error: str | None = None


class Forecast(SnapshotInfo):
    forecast_id: str
    predicted_at: datetime
    leader_1: str
    leader_2: str
    probability: float = Field(ge=0, le=1)
    direct_matches: int
    recent_direct_matches: int


@dataclass
class Snapshot:
    info: SnapshotInfo
    model: MatchupModel
    history: MatchHistory
    source: dict


def make_snapshot(frame, source, model, version, *, as_of: date, mode: str) -> Snapshot:
    if not isinstance(model, MatchupModel) or not re.fullmatch(r".+:v[0-9]+", version or ""):
        raise ValueError("A specific model version is required")
    if tuple(model.features) != FEATURES:
        raise ValueError("The registered model expects different features")
    loaded_at = datetime.now(UTC)
    if frame.empty or (frame["date"] >= as_of.isoformat()).any():
        raise ValueError("Expected completed matches from strictly earlier dates")
    fetched = pd.to_datetime(frame["source_fetched_at"], format="mixed", utc=True)
    if fetched.isna().any() or (fetched > loaded_at).any():
        raise ValueError("Invalid result collection time")
    latest = date.fromisoformat(frame["date"].max())
    warnings = []
    if mode == "replay":
        warnings.append("Historical demonstration using saved MS3 data.")
    elif as_of - latest > timedelta(days=2):
        warnings.append("The latest match is over two days old. New results may be missing.")
    # A new read can return the same matches in a different order. Keep open
    # forecasts visible unless the inputs, cutoff or selected model changed.
    results = frame[["date", "leader_1", "leader_2", "label"]]
    hashes = pd.util.hash_pandas_object(results, index=False).sort_values()
    revision = sha256(f"{as_of}|{version}|".encode() + hashes.to_numpy().tobytes()).hexdigest()
    info = SnapshotInfo(mode=mode, revision=revision, model_version=version, model_kind=model.kind,
                        as_of=as_of, latest_match_date=latest, loaded_at=loaded_at,
                        last_result_fetched_at=fetched.max().to_pydatetime(),
                        history_size=len(frame), warnings=warnings)
    rows = results.to_dict("records")
    history = build_history(rows, as_of)
    # Detect an incompatible or unfitted model before reporting readiness.
    a, b = rows[0]["leader_1"], rows[0]["leader_2"]
    model.probabilities(pd.DataFrame([{"leader_1": a, "leader_2": b, **history.features(a, b)}]))
    return Snapshot(info, model, history, source)


class StartupError(RuntimeError):
    """Fixed, public startup messages only. SDK details can contain credentials."""


def _load_registered_model(retry_wandb: Callable[[], str] | None):
    for attempt in range(3):
        try:
            with TemporaryDirectory() as directory:
                return read_incumbent(Path(directory), initial=False)
        except Exception as error:
            # The SDK can report HTTP failures during the first project lookup.
            if not isinstance(error, AuthenticationError) and not re.search(
                r"\b401\b|unauthorized|unauthenticated", str(error), re.IGNORECASE
            ):
                raise StartupError(
                    "Match history loaded. Could not load the selected model from W&B. "
                    "Check your connection and access to the model registry."
                ) from error
            if retry_wandb is None or attempt == 2:
                raise StartupError(
                    "Match history loaded. W&B sign-in failed. "
                    "Restart with the full W&B API key from the creation screen."
                ) from error
        # Only a local launcher at startup can ask for a key. Never take one over HTTP.
        os.environ["WANDB_API_KEY"] = retry_wandb().strip()


def load_snapshot(*, retry_wandb: Callable[[], str] | None = None) -> Snapshot:
    """Read Hopsworks again and resolve W&B best to a specific version on every call."""
    if not os.getenv("HOPSWORKS_API_KEY", "").strip():
        raise StartupError("The local Hopsworks API key is missing. Enter it and restart.")
    if not os.getenv("WANDB_API_KEY", "").strip():
        raise StartupError("The local W&B API key is missing. Enter it and restart.")
    today = datetime.now(UTC).date()
    try:
        store = connect().get_feature_store()
        view = store.get_feature_view(name=VIEW_NAME, version=VIEW_VERSION)
        # Read the original query without registering a training dataset on each start.
        frame = view.query.read(dataframe_type="pandas")
    except Exception as error:
        raise StartupError(
            "Could not read the match history from Hopsworks. Check your connection "
            "and Hopsworks project access."
        ) from error
    try:
        frame = frame.loc[frame["date"] < today.isoformat()]
        validate_frame(frame)
    except (ValueError, KeyError, TypeError) as error:
        raise StartupError("The Hopsworks rows failed validation. Check the daily update.") from error
    source = {"feature_view": VIEW_NAME, "feature_view_version": VIEW_VERSION,
              "end_exclusive": today.isoformat()}
    model, version = _load_registered_model(retry_wandb)
    try:
        return make_snapshot(frame, source, model, version, as_of=today, mode="live")
    except (ValueError, KeyError, TypeError) as error:
        raise StartupError(
            "The match history and model loaded, but the prediction check failed. "
            "Check the model inputs and match dates."
        ) from error


def _save_to_bucket(bucket: str, result: Forecast, features: dict, source: dict, elapsed_ms: float):
    """Create one private forecast object using the Cloud Run service account."""
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]", bucket):
        raise ValueError("Expected a Cloud Storage bucket name")
    day = result.predicted_at.astimezone(UTC).date()
    name = f"forecasts/{day}/{result.forecast_id}.json"
    record = {"response": result.model_dump(mode="json"), "features": features,
              "source": source, "compute_ms": elapsed_ms}
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/devstorage.read_write"])
    with AuthorizedSession(credentials) as session:
        response = session.post(
            f"https://storage.googleapis.com/upload/storage/v1/b/{bucket}/o",
            # A generation of zero requires a new object. Never overwrite a forecast.
            params={"uploadType": "media", "name": name, "ifGenerationMatch": 0, "fields": "name"},
            json=record, timeout=5, max_allowed_time=12, allow_redirects=False,
        )
        response.raise_for_status()
        if response.status_code != 200 or response.json().get("name") != name:
            raise RuntimeError("Cloud Storage did not confirm the forecast")


def save_forecast(path: Path, result: Forecast, features: dict, source: dict, elapsed_ms: float):
    bucket = os.getenv("OPTCG_FORECAST_BUCKET")
    if result.mode == "live" and (bucket is not None or os.getenv("K_SERVICE")):
        # A Cloud Run container can disappear. Never fall back to its local disk.
        return _save_to_bucket(bucket or "", result, features, source, elapsed_ms)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS forecasts (
            forecast_id TEXT PRIMARY KEY, predicted_at TEXT, leader_1 TEXT, leader_2 TEXT,
            model_version TEXT, probability REAL, as_of TEXT, features TEXT,
            source TEXT, response TEXT, compute_ms REAL)""")
        db.execute("""INSERT INTO forecasts
            (forecast_id, predicted_at, leader_1, leader_2, model_version, probability,
             as_of, features, source, response, compute_ms)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (result.forecast_id, result.predicted_at.isoformat(), result.leader_1,
             result.leader_2, result.model_version, result.probability, result.as_of.isoformat(),
             json.dumps(features, allow_nan=False), json.dumps(source, default=str),
             result.model_dump_json(), elapsed_ms))


class UnknownLeader(ValueError):
    """A requested Leader has no history in this snapshot."""


def predict(snapshot: Snapshot, leader_1: str, leader_2: str, path: Path) -> Forecast:
    started = perf_counter()
    now = datetime.now(UTC)
    if snapshot.info.mode == "live" and snapshot.info.as_of != now.date():
        raise RuntimeError("Refresh the snapshot for the new UTC date")
    if any(leader not in snapshot.history.games for leader in (leader_1, leader_2)):
        raise UnknownLeader("Choose two Leader IDs from the available history.")
    features = snapshot.history.features(leader_1, leader_2)
    row = pd.DataFrame([{"leader_1": leader_1, "leader_2": leader_2, **features}])
    probability = float(snapshot.model.probabilities(row)[0])
    result = Forecast(**snapshot.info.model_dump(), forecast_id=uuid4().hex,
                      predicted_at=now, leader_1=leader_1, leader_2=leader_2,
                      probability=probability, direct_matches=features["matchup_matches"],
                      recent_direct_matches=features["matchup_recent_matches"])
    if leader_1 == leader_2:
        result.warnings.append("Identical Leaders always get 50%.")
    elif result.direct_matches < MIN_PAIR_MATCHES and result.model_kind == "pair":
        result.warnings.append(
            f"Fewer than {MIN_PAIR_MATCHES} direct matches. The Pair rule uses the average "
            "of Leader 1’s win rate and Leader 2’s loss rate."
        )
    elif result.direct_matches < MIN_PAIR_MATCHES and result.model_kind == "gradient_boosting":
        result.warnings.append("Few direct matches. The pair rate uses both Leaders’ overall records.")
    save_forecast(path, result, features, snapshot.source, (perf_counter() - started) * 1000)
    return result

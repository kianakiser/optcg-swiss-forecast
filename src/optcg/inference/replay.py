"""Explicit, retrospective local demo. Never used as a fallback for live data."""

import json
from datetime import date
from pathlib import Path

import joblib
import pandas as pd

from optcg.inference.service import Snapshot, make_snapshot
from optcg.training.data import validate_frame
from optcg.training.final_test import sha256


def load_replay() -> Snapshot:
    folder = Path("models/final_test")
    manifest = folder / "review.json"
    expected = json.loads(Path("docs/MS3_FINAL_TEST_RESULTS.json").read_text())
    if sha256(manifest) != expected["manifest_sha256"]:
        raise ValueError("Unrecognised review manifest")
    info = json.loads(manifest.read_text())
    model, data = folder / "model.joblib", folder / "development.csv"
    if (sha256(model) != info["model_file_sha256"]
            or sha256(data) != info["ablation_development_sha256"]):
        raise ValueError("Saved MS3 files do not match the review")
    frame = pd.read_csv(data)
    validate_frame(frame)
    # All development matches precede the benchmark. The test file stays closed.
    day = date.fromisoformat(info["start_inclusive"])
    source = {"development_sha256": info["ablation_development_sha256"]}
    return make_snapshot(frame, source, joblib.load(model), info["model_artifact"],
                         as_of=day, mode="replay")

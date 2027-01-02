"""Compare the running app with a fresh read of the feature view and W&B best."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

import pandas as pd

from check_service import URL
from optcg.inference.service import load_snapshot, predict
from optcg.training.model import MatchupModel


def main():
    if os.getenv("K_SERVICE") or "OPTCG_FORECAST_BUCKET" in os.environ:
        raise RuntimeError("Run this check on a runner without cloud forecast storage")
    snapshot = load_snapshot()
    with urlopen(URL, timeout=120) as response:
        live = json.load(response)
    if (live["refresh_error"] or live["revision"] != snapshot.info.revision
            or live["model_version"] != snapshot.info.model_version
            or live["model_kind"] != snapshot.model.kind):
        raise RuntimeError("Live data or version differs from Hopsworks and W&B. Check the next refresh.")

    # Use the two most active Leaders. No test outcomes or registry writes.
    a, b = sorted(snapshot.history.games, key=lambda i: (-snapshot.history.games[i], i))[:2]
    features = snapshot.history.features(a, b)
    row = pd.DataFrame([{"leader_1": a, "leader_2": b, **features}])
    pair = MatchupModel("pair").probabilities(row)[0]
    if pair != features["matchup_win_rate"]:
        raise RuntimeError("Pair disagrees with the stored feature definition")
    with TemporaryDirectory() as directory:
        result = predict(snapshot, a, b, Path(directory) / "check.sqlite3")
    if result.model_kind == "pair" and result.probability != pair:
        raise RuntimeError("Registered Pair disagrees with the Pair rule")
    print(f"Verified {result.history_size:,} matches and {result.model_version} against live health.")
    print(f"Temporary forecast for {a} vs {b}. Selected {result.probability:.4%}. Pair {pair:.4%}.")


if __name__ == "__main__":
    main()

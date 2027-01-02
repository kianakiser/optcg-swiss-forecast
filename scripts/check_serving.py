"""Compare the running app with a fresh read of the feature view and W&B best."""

import argparse
from datetime import UTC, datetime
import json
import math
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

import pandas as pd

from check_service import URL, check
from optcg.inference.service import load_snapshot, predict
from optcg.training.model import MatchupModel


def fetch(url, payload=None):
    request = url if payload is None else Request(
        url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=120) as response:
        if getattr(response, "url", url) != url:
            raise RuntimeError("Unexpected redirect from the deployment under test")
        return response.read()


def verify_snapshot(live, expected):
    fields = ("mode", "as_of", "history_size", "latest_match_date", "revision", "model_version", "model_kind")
    if live["refresh_error"] or any(live[key] != expected[key] for key in fields):
        raise RuntimeError("Live data or version differs from Hopsworks and W&B. Check the next refresh.")


def verify_prediction(url, snapshot, result, features, record):
    homepage = Path(__file__).resolve().parents[1] / "src/optcg/inference/index.html"
    if fetch(url + "/") != homepage.read_bytes():
        raise RuntimeError("Deployed homepage differs from this checkout")
    picker = json.loads(fetch(url + "/leaders"))
    cards = picker["cards"]
    if (picker["revision"] != result.revision or picker["leaders"] != sorted(snapshot.history.games)
            or not cards or not set(cards).issubset(picker["leaders"])
            or any(not card["name"] for card in cards.values())):
        raise RuntimeError("Deployed Leader picker or card labels are inconsistent")

    # One real request writes a forecast. Only the two public Leader IDs are sent.
    leaders = {"leader_1": result.leader_1, "leader_2": result.leader_2}
    forecast = json.loads(fetch(url + "/predict", leaders))
    expected = result.model_dump(mode="json")
    verify_snapshot(forecast, expected)
    fields = ("leader_1", "leader_2", "direct_matches", "recent_direct_matches")
    if (any(forecast[key] != expected[key] for key in fields)
            or not math.isclose(forecast["probability"], result.probability, rel_tol=0, abs_tol=1e-12)
            or not re.fullmatch("[a-f0-9]{32}", forecast["forecast_id"])
            or datetime.fromisoformat(forecast["predicted_at"]).date() != result.as_of):
        raise RuntimeError("Deployed prediction differs from the local check")
    if record:
        # Private scratch file for comparing the two requests. Never log it.
        with os.fdopen(os.open(record, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as output:
            json.dump({"response": forecast, "features": features}, output)
    print("Verified the deployed homepage, Leader picker and prediction.")


def main(argv=()):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=URL.removesuffix("/health"), help="Cloud Run service or preview URL")
    parser.add_argument("--predict", action="store_true", help="Check the UI and save one real forecast")
    parser.add_argument("--record", type=Path, help="New private file for comparing the forecast with cloud storage")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)*\.run\.app/?", args.url):
        parser.error("Expected an HTTPS Cloud Run base URL")
    if args.record and not args.predict:
        parser.error("--record requires --predict")
    url = args.url.removesuffix("/")
    if os.getenv("K_SERVICE") or "OPTCG_FORECAST_BUCKET" in os.environ:
        raise RuntimeError("Run this check on a runner without cloud forecast storage")
    snapshot = load_snapshot()
    live = json.loads(fetch(url + "/health"))
    verify_snapshot(live, snapshot.info.model_dump(mode="json"))
    for warning in check(live, datetime.now(UTC)):
        print(f"::warning::{warning}")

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
    if args.predict:
        verify_prediction(url, snapshot, result, features, args.record)


if __name__ == "__main__":
    main(sys.argv[1:])

"""Prepare or train the fixed MS3 matchup benchmark."""

import argparse
import json
from pathlib import Path

import pandas as pd

from optcg.features.store import connect
from optcg.training.data import read_feature_view, validate_frame


PROTOCOL = Path("config/training_protocol.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--csv", type=Path, help="Use a local feature snapshot instead of Hopsworks")
    args = parser.parse_args()
    protocol = json.loads(PROTOCOL.read_text())
    cutoff = protocol["validation_before"]
    if not args.prepare_only:
        parser.error("Use --prepare-only while the feature-view read is being verified")
    if args.csv:
        frame = pd.read_csv(args.csv).loc[lambda rows: rows["date"] < cutoff]
        validate_frame(frame)
        source = {"source": "local_csv", "end_exclusive": cutoff}
    else:
        frame, source = read_feature_view(connect(), cutoff)
    months = frame.groupby(frame["date"].str[:7]).agg(
        matches=("date", "size"), events=("tournament_id", "nunique")
    )
    print(json.dumps({"source": source, "months": months.to_dict("index"),
                      "matches": len(frame), "events": frame["tournament_id"].nunique(),
                      "model_fitted": False, "final_test_scored": False}, sort_keys=True))


if __name__ == "__main__":
    main()

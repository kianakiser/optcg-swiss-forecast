"""Prepare or train the MS3 benchmark or a rotating weekly model."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
from uuid import uuid4

import joblib
import pandas as pd

from optcg.features.store import KEYS, connect
from optcg.training.data import read_feature_view, split_by_date, validate_frame
from optcg.training.evaluate import evaluate, select_model
from optcg.training.model import MODEL_SETTINGS
from optcg.training.rotation import partitions, test_scores, weekly_protocol
from optcg.training.tracking import read_incumbent, track


PROTOCOL = Path("config/training_protocol.json")


def coverage(frame: pd.DataFrame) -> dict:
    return {"matches": len(frame), "events": frame["tournament_id"].nunique(),
            "first_date": frame["date"].min(), "last_date": frame["date"].max(),
            "months": frame.groupby(frame["date"].str[:7]).agg(
                matches=("date", "size"), events=("tournament_id", "nunique")).to_dict("index")}


def save_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def train_run(frame: pd.DataFrame, source: dict, protocol: dict, output: Path,
              tracking: bool, initial: bool) -> dict:
    frame = frame.sort_values(["date"] + KEYS).reset_index(drop=True)
    weekly = protocol.get("rotation") == "weekly"
    if weekly:
        train, validation, test = partitions(frame, protocol)
    else:
        train, validation = split_by_date(frame, protocol["train_before"], protocol["validation_before"])
        expected_months = pd.period_range(protocol["train_before"], periods=3, freq="M").astype(str)
        if set(expected_months) != set(validation["date"].str[:7]):
            raise ValueError("The benchmark requires matches in each of the three validation months")

    run_id = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid4().hex[:8]}"
    directory = output / run_id
    directory.mkdir(parents=True, mode=0o700, exist_ok=False)
    source_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    incumbent, incumbent_version = read_incumbent(directory, initial) if tracking else (None, None)
    models, scores, predictions, by_event = evaluate(train, validation, incumbent)
    chosen, selection = select_model(scores, protocol["practical_gain_over_leader"])

    snapshot = directory / "dataset.csv"
    frame.reindex(sorted(frame.columns), axis=1).to_csv(snapshot, index=False)
    event_list = pd.concat([subset.groupby(["date", "tournament_id"]).size()
                            .rename("matches").reset_index().assign(split=name)
                            for name, subset in (("train", train), ("validation", validation))])
    event_list.to_csv(directory / "events.csv", index=False)
    save_json(directory / "protocol.json", protocol)
    predictions.to_csv(directory / "predictions.csv", index=False)
    by_event.to_csv(directory / "per_event.csv", index=False)
    for name in dict.fromkeys(["boosted", chosen]):
        if name != "incumbent":
            joblib.dump(models[name], directory / f"{name}.joblib")

    report = {"source": source, "source_commit": source_commit, "protocol": protocol,
              "snapshot_sha256": hashlib.sha256(snapshot.read_bytes()).hexdigest(),
              "train": coverage(train), "validation": coverage(validation),
              "validation_mirrors": int((validation["leader_1"] == validation["leader_2"]).sum()),
              "scores": scores, "chosen_model": chosen, "selection": selection,
              "incumbent": incumbent_version, "final_test_scored": False,
              "recent_pair_brier_gain": scores["boosted_without_recent_pair"]["brier"] - scores["boosted"]["brier"],
              "leader_brier_gain": scores["leader"]["brier"] - scores["boosted"]["brier"]}
    if weekly:
        report["test"] = coverage(test)
        report["test_scores"] = test_scores(models, chosen, test)
    save_json(directory / "metrics.json", report)
    print(f"Local run files: {directory}", flush=True)
    print(json.dumps(report, sort_keys=True), flush=True)
    if tracking:
        tracked = track(directory, report)
        save_json(directory / "tracking.json", tracked)
        print(json.dumps(tracked, sort_keys=True), flush=True)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weekly", action="store_true", help="Rotate training, validation and test dates")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--csv", type=Path, help="Use a local feature snapshot instead of Hopsworks")
    parser.add_argument("--output", type=Path, default=Path("models/ms3"))
    parser.add_argument("--track", action="store_true", help="Use the W&B project and model registry")
    parser.add_argument("--initial-registration", action="store_true", help="Allow the first registry version")
    args = parser.parse_args()
    protocol = json.loads(PROTOCOL.read_text())
    cutoff = protocol["validation_before"]
    if protocol["final_test_scored"] or cutoff != protocol["final_test_start"] or protocol["settings"] != MODEL_SETTINGS:
        raise ValueError("Benchmark settings conflict with the frozen training protocol")
    if args.weekly:
        protocol = weekly_protocol(protocol, datetime.now(timezone.utc).date())
        cutoff = protocol["final_test_end_exclusive"]
    if args.initial_registration and (not args.track or args.prepare_only):
        parser.error("--initial-registration requires tracked training")
    if args.csv:
        frame = pd.read_csv(args.csv, float_precision="round_trip").loc[lambda rows: rows["date"] < cutoff]
        validate_frame(frame)
        source = {"source": "local_csv", "end_exclusive": cutoff}
    else:
        frame, source = read_feature_view(connect(), cutoff)
    if args.prepare_only:
        if args.weekly:
            partitions(frame, protocol)
        print(json.dumps({**coverage(frame), "source": source, "model_fitted": False,
                          "final_test_scored": False}, sort_keys=True))
        return
    train_run(frame, source, protocol, args.output, args.track, args.initial_registration)


if __name__ == "__main__":
    main()

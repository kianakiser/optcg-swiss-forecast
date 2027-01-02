"""Prepare or train the MS3 benchmark or a rotating weekly model."""

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

import joblib
import pandas as pd

from optcg.features.store import KEYS, connect
from optcg.training.data import read_feature_view, split_by_date, validate_frame
from optcg.training.evaluate import evaluate, select_model
from optcg.training.promotion import select_weekly
from optcg.training.rotation import partitions, read_protocol, test_scores, weekly_protocol
from optcg.training.tracking import read_incumbent, track


def coverage(frame: pd.DataFrame) -> dict:
    return {"matches": len(frame), "events": frame["tournament_id"].nunique(),
            "first_date": frame["date"].min(), "last_date": frame["date"].max(),
            "months": frame.groupby(frame["date"].str[:7]).agg(
                matches=("date", "size"), events=("tournament_id", "nunique")).to_dict("index")}


def save_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def train_run(frame: pd.DataFrame, source: dict, protocol: dict, output: Path,
              tracking: bool, initial: bool) -> dict:
    weekly = protocol.get("rotation") == "weekly"
    if weekly and tracking and protocol["train_before"] < read_protocol()["final_test_end_exclusive"]:
        raise ValueError("Weekly promotion requires validation dates after the MS3 test")
    frame = frame.sort_values(["date"] + KEYS).reset_index(drop=True)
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
    incumbent, incumbent_version = None, None
    if tracking:
        incumbent, incumbent_version = read_incumbent(
            directory, initial, validation_start=protocol["train_before"] if weekly else None)
    models, scores, predictions, by_event = evaluate(train, validation, incumbent)
    if weekly:
        decision = select_weekly(by_event, incumbent.kind if incumbent else None)
        chosen, selection = decision["chosen_model"], decision["selection"]
    else:
        chosen, selection = select_model(scores, protocol["practical_gain_over_leader"])

    snapshot = directory / "dataset.csv"
    frame.reindex(sorted(frame.columns), axis=1).to_csv(snapshot, index=False)
    splits = {"train": train, "validation": validation}
    if weekly:
        splits["test"] = test
    event_list = pd.concat([subset.groupby(["date", "tournament_id"]).size()
                            .rename("matches").reset_index().assign(split=name)
                            for name, subset in splits.items()])
    event_list.to_csv(directory / "events.csv", index=False)
    save_json(directory / "protocol.json", protocol)
    predictions.to_csv(directory / "predictions.csv", index=False)
    by_event.to_csv(directory / "per_event.csv", index=False)
    candidates = ["boosted", "pair"] if weekly else ["boosted", chosen]
    for name in dict.fromkeys(candidates):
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
        report.update(decision)
        report["test"] = coverage(test)
        report["test_scores"] = test_scores(models, chosen, test)
    save_json(directory / "metrics.json", report)
    print(f"Local run files: {directory}", flush=True)
    print(json.dumps(report, sort_keys=True), flush=True)
    if tracking:
        tracked = track(directory, report)
        save_json(directory / "tracking.json", tracked)
        print(json.dumps(tracked, sort_keys=True), flush=True)
        if weekly and os.getenv("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
                print(f"### Weekly training · {selection}\n"
                      f"- Validation starts {protocol['train_before']}. Test starts {protocol['validation_before']}.\n"
                      f"- Matches: {len(train):,} training, {len(validation):,} validation, {len(test):,} test\n"
                      f"- Verified best: {tracked['best_artifact']}\n"
                      f"- New model: {tracked['candidate_artifact']}\n"
                      f"- Pair rule: {tracked['pair_candidate_artifact']}\n"
                      f"- {report['selection_reason']}\n"
                      f"- Validation Brier (lower is better): " + ", ".join(
                          f"{name} {scores[name]['brier']:.6f}"
                          for name in ("boosted", "incumbent", "pair") if name in scores), file=summary)
                for name, interval in report["uncertainty"].items():
                    low, high = interval["lower"], interval["upper"]
                    bounds = f"[{low:+.6f}, {high:+.6f}]" if low is not None else "unavailable"
                    print(f"- {name.replace('_', ' ')} · 95% interval {bounds}", file=summary)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weekly", action="store_true", help="Rotate training, validation and test dates")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--check-next", action="store_true", help="Check the upcoming Thursday data and registry without training")
    parser.add_argument("--csv", type=Path, help="Use a local feature snapshot instead of Hopsworks")
    parser.add_argument("--output", type=Path, default=Path("models/ms3"))
    parser.add_argument("--track", action="store_true", help="Use the W&B project and model registry")
    parser.add_argument("--initial-registration", action="store_true", help="Allow the first registry version")
    args = parser.parse_args()
    protocol = read_protocol()
    cutoff = protocol["validation_before"]
    if args.check_next:
        if args.track or args.initial_registration or args.csv:
            parser.error("--check-next reads the live feature view and cannot publish")
        check_next(protocol, datetime.now(timezone.utc).date())
        return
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


def check_next(base: dict, today: date) -> None:
    """Check the Thursday run once its test week is complete. Never fit or register."""
    thursday = today + timedelta(days=(3 - today.weekday()) % 7)
    protocol = weekly_protocol(base, thursday)
    cutoff = protocol["final_test_end_exclusive"]
    if cutoff > today.isoformat():
        raise ValueError(f"The next test week is incomplete. Check again from {cutoff} UTC.")
    frame, _ = read_feature_view(connect(), cutoff)
    train, validation, test = partitions(frame, protocol)
    if set(train["label"].unique()) != {0, 1}:
        raise ValueError("Training needs both winner labels")
    lines = [f"Thursday {thursday} UTC. Data cutoff {cutoff} (exclusive)."]
    for name, rows in (("Training", train), ("Validation", validation), ("Test", test)):
        if not (rows["leader_1"] != rows["leader_2"]).any():
            raise ValueError(f"{name} needs non-mirror matches")
        lines.append(f"{name}: {len(rows)} matches in {rows['tournament_id'].nunique()} tournaments, "
                     f"{rows['date'].min()} to {rows['date'].max()}.")
    with TemporaryDirectory() as tmp:
        model, version = read_incumbent(Path(tmp), initial=False, validation_start=protocol["train_before"])
        model.probabilities(validation.drop(columns="label").head(1))
    lines.append(f"Loaded best: {version}. Prediction check passed. No model fitted or published.")
    print("\n".join(lines))
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            print("\n\n".join(lines), file=summary)


if __name__ == "__main__":
    main()

"""Review a frozen July–September benchmark and score it after explicit approval."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path

import joblib
import pandas as pd

from optcg.features.store import KEYS, connect
from optcg.training.data import HELPERS, validate_frame
from optcg.training.evaluate import score_models
from optcg.training.model import BASE_FEATURES, FEATURES, MODEL_SETTINGS, MatchupModel, fit_model


PROTOCOL = Path("config/training_protocol.json")
MODEL_ARTIFACT = "kiana-kiser-hochschule-luzern/optcg-swiss-forecast/optcg-boosted:v0"
DEVELOPMENT_ARTIFACT = "kiana-kiser-hochschule-luzern/optcg-swiss-forecast/ms3-matchup-benchmark:v0"
DEVELOPMENT_SHA256 = "fe36749c0c8dc47d0cd2142a5e2f6f25fc7e1f2df9208570234e1e55eb8f7c87"
RULES = ("constant", "leader", "pair", "boosted", "boosted_without_recent_pair")
REVIEWED_FILES = (
    "config/training_protocol.json", "uv.lock", "pyproject.toml",
    "src/optcg/training/final_test.py", "src/optcg/training/model.py",
    "src/optcg/training/evaluate.py", "src/optcg/training/data.py", "src/optcg/features/store.py",
)


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def export_snapshot(project, output: Path) -> None:
    protocol = json.loads(PROTOCOL.read_text())
    start, end = protocol["final_test_start"], protocol["final_test_end_exclusive"]
    group = project.get_feature_store().get_feature_group(name="match_features", version=1)
    columns = KEYS + HELPERS + list(FEATURES) + ["label"]
    rows = group.select(columns).filter((group["date"] >= start) & (group["date"] < end)).read()
    if rows.empty or not rows["date"].between(start, end, inclusive="left").all():
        raise ValueError("Hopsworks returned no rows or dates outside the test window")
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", newline="") as stream:
        rows[columns].sort_values(["date"] + KEYS).to_csv(stream, index=False)


def make_ablation(development: Path, output: Path) -> None:
    """Rebuild the ablated comparator using the archived development data alone."""
    if sha256(development) != DEVELOPMENT_SHA256:
        raise ValueError("Use the exact W&B development snapshot from the initial run")
    protocol = json.loads(PROTOCOL.read_text())
    if protocol["settings"] != MODEL_SETTINGS:
        raise ValueError("Model settings differ from the training protocol")
    frame = pd.read_csv(development, float_precision="round_trip")
    if (frame["date"] >= protocol["validation_before"]).any():
        raise ValueError("Development artifact contains rows from the test period")
    train = frame.loc[frame["date"] < protocol["train_before"]]
    validate_frame(train)
    train = train.sort_values(["date"] + KEYS)
    model = fit_model(train, BASE_FEATURES)
    with output.open("xb") as stream:
        joblib.dump(model, stream)


def review_manifest(snapshot: Path, model: Path, ablation: Path, development: Path,
                    dataset_source: str, model_artifact_digest: str) -> dict:
    protocol = json.loads(PROTOCOL.read_text())
    start, end = protocol["final_test_start"], protocol["final_test_end_exclusive"]
    # Only identities and dates are parsed during review. The hash locks the full CSV.
    rows = pd.read_csv(snapshot, usecols=["date"] + KEYS, dtype={"tournament_id": str})
    if rows.empty or rows.isna().any().any() or rows.duplicated(KEYS).any():
        raise ValueError("Test snapshot is empty or has missing or repeated match keys")
    days = pd.to_datetime(rows["date"], errors="raise")
    if not (days.dt.strftime("%Y-%m-%d") == rows["date"]).all():
        raise ValueError("Test dates must use YYYY-MM-DD")
    if not rows["date"].between(start, end, inclusive="left").all():
        raise ValueError("Use a snapshot containing only rows in the final-test window")
    if (rows.groupby("tournament_id")["date"].nunique() > 1).any():
        raise ValueError("A test tournament has conflicting dates")
    months = pd.period_range(start, pd.Timestamp(end) - pd.Timedelta(days=1), freq="M").astype(str)
    if set(rows["date"].str[:7]) != set(months):
        raise ValueError("The test snapshot needs matches in every month of the test window")
    if sha256(development) != DEVELOPMENT_SHA256:
        raise ValueError("Use the exact W&B development snapshot from the initial run")
    development_events = pd.read_csv(development, usecols=["tournament_id"], dtype=str)
    if rows["tournament_id"].isin(development_events["tournament_id"]).any():
        raise ValueError("A final-test tournament also occurs in the development snapshot")
    events = rows.groupby(["date", "tournament_id"]).size().rename("matches").reset_index()
    return {
        "start_inclusive": start, "end_exclusive": end, "rules": list(RULES),
        "practical_gain_over_leader": protocol["practical_gain_over_leader"],
        "dataset_source": dataset_source, "snapshot_sha256": sha256(snapshot),
        "model_artifact": MODEL_ARTIFACT, "model_artifact_digest": model_artifact_digest,
        "model_file_sha256": sha256(model), "ablation_model_file_sha256": sha256(ablation),
        "ablation_development_artifact": DEVELOPMENT_ARTIFACT,
        "ablation_development_sha256": DEVELOPMENT_SHA256,
        "reviewed_file_sha256": {name: sha256(Path(name)) for name in REVIEWED_FILES},
        "events": events.to_dict("records"), "matches": len(rows),
    }


def score_final(manifest_path: Path, approved_sha256: str, snapshot: Path,
                model: Path, ablation: Path, development: Path) -> Path:
    if sha256(manifest_path) != approved_sha256:
        raise ValueError("Manifest does not match the approved checksum")
    manifest = json.loads(manifest_path.read_text())
    current = review_manifest(snapshot, model, ablation, development,
                              manifest["dataset_source"], manifest["model_artifact_digest"])
    if current != manifest:
        raise ValueError("Test inputs or evaluation code changed after review")

    rows = pd.read_csv(snapshot, float_precision="round_trip", dtype={"tournament_id": str})
    validate_frame(rows)
    models = {name: MatchupModel(name) for name in RULES[:3]}
    for name, path, features in zip(RULES[3:], (model, ablation), (FEATURES, BASE_FEATURES), strict=True):
        trained = joblib.load(path)
        if not isinstance(trained, MatchupModel) or trained.kind != "gradient_boosting" or trained.features != features:
            raise ValueError(f"Unexpected model or feature set for {name}")
        models[name] = trained

    result = manifest_path.parent / "result"
    result.mkdir(mode=0o700, exist_ok=False)
    scores, predictions, by_event = score_models(models, rows)
    leader_gain = scores["leader"]["brier"] - scores["boosted"]["brier"]
    pair_gain = scores["pair"]["brier"] - scores["boosted"]["brier"]
    by_event["booster_gain_over_leader"] = by_event["leader"] - by_event["boosted"]
    by_event["booster_gain_over_pair"] = by_event["pair"] - by_event["boosted"]
    report = {
        "manifest_sha256": approved_sha256, "final_test_scored": True,
        "scores": scores, "matches": len(rows), "events": len(manifest["events"]),
        "nonmirror_matches": int((rows["leader_1"] != rows["leader_2"]).sum()),
        "booster_gain_over_leader": leader_gain, "booster_gain_over_pair": pair_gain,
        "clears_leader_margin": leader_gain >= manifest["practical_gain_over_leader"],
    }
    predictions.to_csv(result / "predictions.csv", index=False)
    by_event.to_csv(result / "per_event.csv", index=False)
    (result / "metrics.json").write_text(json.dumps(report, indent=2) + "\n")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    snapshot = commands.add_parser("snapshot", help="Export a private feature snapshot without scoring")
    snapshot.add_argument("--output", type=Path, required=True)
    ablation = commands.add_parser("ablation", help="Build the comparison model on archived training rows")
    ablation.add_argument("--development", type=Path, required=True)
    ablation.add_argument("--output", type=Path, required=True)

    prepare = commands.add_parser("prepare", help="Build a review manifest without scoring")
    score = commands.add_parser("score", help="Score once using the approved manifest")
    for command in (prepare, score):
        for arg in ("manifest", "snapshot", "model", "ablation", "development"):
            command.add_argument(f"--{arg}", type=Path, required=True)
    prepare.add_argument("--dataset-source", required=True)
    prepare.add_argument("--model-artifact-digest", required=True)
    score.add_argument("--approved-manifest-sha256", required=True)
    args = parser.parse_args()

    if args.command == "snapshot":
        export_snapshot(connect(), args.output)
        print(f"Saved private snapshot SHA-256: {sha256(args.output)}")
    elif args.command == "ablation":
        make_ablation(args.development, args.output)
    elif args.command == "prepare":
        manifest = review_manifest(args.snapshot, args.model, args.ablation, args.development,
                                   args.dataset_source, args.model_artifact_digest)
        with args.manifest.open("x") as stream:
            json.dump(manifest, stream, indent=2)
            stream.write("\n")
        print(f"Review manifest SHA-256: {sha256(args.manifest)}")
        print(f"{len(manifest['events'])} events, {manifest['matches']} matches. No test scores calculated.")
    else:
        print(score_final(args.manifest, args.approved_manifest_sha256, args.snapshot,
                          args.model, args.ablation, args.development))


if __name__ == "__main__":
    main()

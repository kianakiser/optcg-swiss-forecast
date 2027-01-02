"""Keep experiment files in the private W&B project and link model versions."""

from datetime import date
import json
import os
from pathlib import Path

import joblib
import wandb

from optcg.training.final_test import MODEL_ARTIFACT, PROTOCOL
from optcg.training.model import MatchupModel


ENTITY = "kiana-kiser-hochschule-luzern"
PROJECT = "optcg-swiss-forecast"
ORG = "kiana-kiser-hochschule-luzern-org"
COLLECTION = "optcg-matchups"
TARGET = f"{ORG}/wandb-registry-model/{COLLECTION}"
MODEL_KINDS = {f"{ENTITY}/{PROJECT}/optcg-{name}": kind for name, kind in (
    ("boosted", "gradient_boosting"), ("pair", "pair"), ("leader", "leader"), ("constant", "constant"))}


def producer_protocol(api, version: str) -> dict:
    """Find the training split for this exact source version, if available."""
    if version == MODEL_ARTIFACT:
        return json.loads(PROTOCOL.read_text())
    source = api.artifact(version, type="model")
    if source.source_qualified_name != version:
        raise ValueError("Could not confirm the incumbent model version")
    producer = source.logged_by()
    protocol = producer.config.get("protocol") if producer and producer.job_type == "train" else None
    return protocol if isinstance(protocol, dict) else {}


def read_incumbent(directory: Path, initial: bool,
                   validation_start: str | None = None) -> tuple[MatchupModel | None, str | None]:
    key = os.getenv("WANDB_API_KEY", "").strip()
    if not key:
        raise ValueError("Set WANDB_API_KEY to use online tracking")
    # A local retry must use the newly entered key even if the SDK has a session.
    api = wandb.Api(api_key=key, overrides={"entity": ENTITY, "project": PROJECT})
    if not api.project(PROJECT, entity=ENTITY).id:
        raise RuntimeError("Cannot confirm the existing W&B project")
    registries = [item for item in api.registries(organization=ORG)
                  if item.full_name.lower() == "wandb-registry-model"]
    if len(registries) != 1:
        raise RuntimeError("Cannot confirm access to the built-in W&B model registry")
    collections = list(registries[0].collections(filter={"name": COLLECTION}))
    if not collections:
        if initial:
            return None, None
        raise RuntimeError("Registry collection is empty. Use --initial-registration for the first run.")
    if len(collections) != 1:
        raise RuntimeError("Cannot uniquely identify the registry collection")
    if initial:
        raise RuntimeError("The registry collection already exists. Run normal training.")
    artifact = api.artifact(f"{TARGET}:best", type="model")
    source, _, version = artifact.source_qualified_name.rpartition(":")
    if source not in MODEL_KINDS or not version.startswith("v") or not version[1:].isdigit():
        raise ValueError("Unexpected source for the registered model")
    if validation_start is not None and MODEL_KINDS[source] == "gradient_boosting":
        # A recently fitted model may overlap a newly widened validation window.
        protocol = producer_protocol(api, artifact.source_qualified_name)
        try:
            cutoff = date.fromisoformat(protocol["train_before"])
        except (TypeError, KeyError, ValueError) as error:
            raise ValueError("Could not verify the incumbent training dates") from error
        if cutoff > date.fromisoformat(validation_start):
            raise ValueError("Incumbent training overlaps the validation period")
    saved = Path(artifact.download(root=str(directory / "incumbent")))
    model = joblib.load(saved / "model.joblib")
    if not isinstance(model, MatchupModel):
        raise TypeError("The incumbent is not an optcg MatchupModel")
    if model.kind != MODEL_KINDS[source]:
        raise ValueError("The registered model kind does not match its source artifact")
    return model, artifact.source_qualified_name


def track(directory: Path, report: dict) -> dict:
    weekly = "test_scores" in report
    chosen = report["chosen_model"]
    if not weekly and chosen != "incumbent" and report.get("incumbent"):
        api = wandb.Api(overrides={"entity": ENTITY, "project": PROJECT})
        if producer_protocol(api, report["incumbent"]) != report["protocol"]:
            raise ValueError("The MS3 benchmark cannot replace a model from a different protocol")
    prefix = "weekly-matchup" if weekly else "ms3-matchup"
    config = {key: report[key] for key in ("protocol", "source", "source_commit")}
    if weekly and "promotion_policy" in report:
        config["promotion_policy"] = report["promotion_policy"]
    with wandb.init(entity=ENTITY, project=PROJECT, job_type="train",
                    name=("Weekly " if weekly else "") + directory.name, config=config,
                    mode="online", settings=wandb.Settings(disable_git=True, save_code=False)) as run:
        scores = {f"validation/{model}/{name}": value
                  for model, metrics in report["scores"].items() for name, value in metrics.items()}
        if weekly:
            for comparison, interval in report.get("uncertainty", {}).items():
                for key in ("difference", "lower", "upper", "events", "matches"):
                    if interval[key] is not None:
                        scores[f"validation/uncertainty/{comparison}/{key}"] = interval[key]
            scores.update({f"test/{name}/brier": metrics["brier"]
                           for name, metrics in report["test_scores"].items()})
            run.log(scores)
        run.summary.update({**scores, "selection": report["selection"],
                            "chosen_model": report["chosen_model"], "snapshot_sha256": report["snapshot_sha256"]})
        if weekly and "selection_reason" in report:
            run.summary["selection_reason"] = report["selection_reason"]
        dataset = wandb.Artifact(f"{prefix}-benchmark", type="dataset",
                                 metadata={"sha256": report["snapshot_sha256"], "source": report["source"]})
        for name in ("dataset.csv", "events.csv", "protocol.json"):
            dataset.add_file(str(directory / name))
        dataset = run.log_artifact(dataset).wait()

        evidence = wandb.Artifact(f"{prefix}-evaluation", type="evaluation",
                                  metadata={"dataset": dataset.qualified_name})
        for name in ("metrics.json", "predictions.csv", "per_event.csv"):
            evidence.add_file(str(directory / name))
        evidence = run.log_artifact(evidence).wait()

        candidates = {"boosted": "candidate"}
        models = list(dict.fromkeys([chosen, "boosted"]))
        if weekly:
            candidates["pair"] = "pair-candidate"
            # Publish the winner last so a failed alternative upload cannot move best.
            models = sorted(candidates, key=lambda model: model == chosen)
        versions = {}
        for model in models:
            if model == "incumbent":
                continue
            artifact = wandb.Artifact(f"optcg-{model}", type="model",
                                      metadata={"model": model, "dataset": dataset.qualified_name,
                                                "source_commit": report["source_commit"], "scores": report["scores"][model]})
            artifact.add_file(str(directory / f"{model}.joblib"), name="model.joblib")
            if weekly:
                # The Pair model can be byte-identical across different validation periods.
                artifact.add_file(str(directory / "protocol.json"))
            artifact = run.log_artifact(artifact).wait()
            aliases = ["best"] if model == chosen else []
            if model in candidates:
                aliases.append(candidates[model])
            run.link_artifact(artifact, TARGET, aliases=aliases)
            versions[model] = artifact.qualified_name

        # Resolve aliases again from the server to confirm the registered source model.
        expected = report["incumbent"] if chosen == "incumbent" else versions[chosen]
        api = wandb.Api(overrides={"entity": ENTITY, "project": PROJECT})
        best = api.artifact(f"{TARGET}:best", type="model")
        if best.source_qualified_name != expected:
            raise RuntimeError("Registry best alias does not match the selected model")
        tracked = {"run_url": run.url, "dataset_artifact": dataset.qualified_name,
                   "evaluation_artifact": evidence.qualified_name, "registry": TARGET,
                   "best_artifact": best.source_qualified_name}
        for model, alias in candidates.items():
            linked = api.artifact(f"{TARGET}:{alias}", type="model")
            if linked.source_qualified_name != versions[model]:
                raise RuntimeError(f"Registry {alias} alias does not match the {model} model")
            tracked[alias.replace("-", "_") + "_artifact"] = versions[model]
        return tracked

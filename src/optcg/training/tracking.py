"""Keep experiment files in the private W&B project and link model versions."""

import os
from pathlib import Path

import joblib
import wandb

from optcg.training.model import MatchupModel


ENTITY = "kiana-kiser-hochschule-luzern"
PROJECT = "optcg-swiss-forecast"
ORG = "kiana-kiser-hochschule-luzern-org"
COLLECTION = "optcg-matchups"
TARGET = f"{ORG}/wandb-registry-model/{COLLECTION}"


def read_incumbent(directory: Path, initial: bool) -> tuple[MatchupModel | None, str | None]:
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
    saved = Path(artifact.download(root=str(directory / "incumbent")))
    model = joblib.load(saved / "model.joblib")
    if not isinstance(model, MatchupModel):
        raise TypeError("The incumbent is not an optcg MatchupModel")
    return model, artifact.source_qualified_name


def track(directory: Path, report: dict) -> dict:
    weekly = "test_scores" in report
    prefix = "weekly-matchup" if weekly else "ms3-matchup"
    with wandb.init(entity=ENTITY, project=PROJECT, job_type="train",
                    name=("Weekly " if weekly else "") + directory.name, config={key: report[key] for key in ("protocol", "source", "source_commit")},
                    mode="online", settings=wandb.Settings(disable_git=True, save_code=False)) as run:
        scores = {f"validation/{model}/{name}": value
                  for model, metrics in report["scores"].items() for name, value in metrics.items()}
        if weekly:
            scores.update({f"test/{name}/brier": metrics["brier"]
                           for name, metrics in report["test_scores"].items()})
            run.log(scores)
        run.summary.update({**scores, "selection": report["selection"],
                            "chosen_model": report["chosen_model"], "snapshot_sha256": report["snapshot_sha256"]})
        dataset = wandb.Artifact(f"{prefix}-benchmark", type="dataset",
                                 metadata={"sha256": report["snapshot_sha256"], "source": report["source"]})
        for name in ("dataset.csv", "events.csv", "protocol.json"):
            dataset.add_file(str(directory / name))
        dataset = run.log_artifact(dataset).wait()

        chosen = report["chosen_model"]
        evidence = wandb.Artifact(f"{prefix}-evaluation", type="evaluation",
                                  metadata={"dataset": dataset.qualified_name})
        for name in ("metrics.json", "predictions.csv", "per_event.csv"):
            evidence.add_file(str(directory / name))
        evidence = run.log_artifact(evidence).wait()

        promoted = None
        candidate = None
        for model in dict.fromkeys([chosen, "boosted"]):
            if model == "incumbent":
                continue
            artifact = wandb.Artifact(f"optcg-{model}", type="model",
                                      metadata={"model": model, "dataset": dataset.qualified_name,
                                                "source_commit": report["source_commit"], "scores": report["scores"][model]})
            artifact.add_file(str(directory / f"{model}.joblib"), name="model.joblib")
            artifact = run.log_artifact(artifact).wait()
            aliases = (["best"] if model == chosen else []) + (["candidate"] if model == "boosted" else [])
            run.link_artifact(artifact, TARGET, aliases=aliases)
            if model == "boosted":
                candidate = artifact.qualified_name
            if model == chosen:
                promoted = artifact.qualified_name

        # Resolve aliases again from the server to confirm the registered source model.
        expected = promoted or report["incumbent"]
        api = wandb.Api(overrides={"entity": ENTITY, "project": PROJECT})
        best = api.artifact(f"{TARGET}:best", type="model")
        if best.source_qualified_name != expected and best.qualified_name != expected:
            raise RuntimeError("Registry best alias does not match the selected model")
        linked_candidate = api.artifact(f"{TARGET}:candidate", type="model")
        if linked_candidate.source_qualified_name != candidate:
            raise RuntimeError("Registry candidate alias does not match the fitted boosting model")
        return {"run_url": run.url, "dataset_artifact": dataset.qualified_name,
                "evaluation_artifact": evidence.qualified_name,
                "candidate_artifact": candidate, "registry": TARGET, "best_artifact": best.source_qualified_name}

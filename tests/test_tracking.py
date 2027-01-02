"""Exercise registry publication and readback without signing in or making requests."""

from datetime import date, timedelta
import json
from unittest.mock import MagicMock, Mock, call

import joblib
import pandas as pd
import pytest

from optcg.features.store import prepare_frame
from optcg.training import tracking
from optcg.training.model import MatchupModel
from optcg.training.rotation import read_protocol, weekly_protocol
from optcg.training.run import train_run


PAIR = f"{tracking.ENTITY}/{tracking.PROJECT}/optcg-pair:v1"
BOOSTED = f"{tracking.ENTITY}/{tracking.PROJECT}/optcg-boosted:v1"


@pytest.fixture
def registry(monkeypatch):
    sdk = MagicMock()
    monkeypatch.setattr(tracking, "wandb", sdk)
    monkeypatch.setenv("WANDB_API_KEY", "test-only")
    run = sdk.init.return_value.__enter__.return_value
    run.url = "https://example.invalid/run"
    run.summary = {}
    api = sdk.Api.return_value
    registry = Mock(full_name="wandb-registry-model")
    registry.collections.return_value = [tracking.COLLECTION]
    api.registries.return_value = [registry]
    linked = {"best": tracking.MODEL_ARTIFACT}

    def artifact(name, **kwargs):
        obj = Mock(qualified_name=f"{tracking.ENTITY}/{tracking.PROJECT}/{name}:v1")
        obj.wait.return_value = obj
        return obj

    def link(obj, target, aliases):
        assert target == tracking.TARGET
        for alias in aliases:
            linked[alias] = obj.qualified_name

    sdk.Artifact.side_effect = artifact
    run.log_artifact.side_effect = lambda obj: obj
    run.link_artifact.side_effect = link
    api.artifact.side_effect = lambda path, **kw: Mock(source_qualified_name=linked[path.split(":")[-1]])
    return run, api, linked


def report(chosen):
    scores = {"boosted": {"brier": 0.241}, "pair": {"brier": 0.242}}
    return {"protocol": {"rotation": "weekly"}, "source_commit": "abc", "snapshot_sha256": "def",
            "source": {}, "scores": scores, "test_scores": scores, "chosen_model": chosen,
            "selection": "example", "selection_reason": "test reason", "incumbent": None,
            "promotion_policy": {"draws": 10000}, "uncertainty": {
                "boosted_vs_pair": {"events": 20, "matches": 100, "difference": .001,
                                    "lower": -.002, "upper": .004}}}


@pytest.mark.parametrize("chosen, expected", [("pair", PAIR), ("boosted", BOOSTED),
                                               ("incumbent", tracking.MODEL_ARTIFACT)])
def test_weekly_tracks_both_and_moves_best_only_for_a_winner(registry, tmp_path, chosen, expected):
    run, _, aliases = registry
    data = report(chosen)
    if chosen == "incumbent":
        data["incumbent"] = expected
    result = tracking.track(tmp_path, data)
    assert aliases == {"candidate": BOOSTED, "pair-candidate": PAIR, "best": expected}
    assert result["candidate_artifact"] == BOOSTED and result["pair_candidate_artifact"] == PAIR
    assert result["best_artifact"] == expected
    assert run.link_artifact.call_count == 2
    for invocation in run.link_artifact.call_args_list:
        model = invocation.args[0]
        name = "pair" if model.qualified_name == PAIR else "boosted"
        model.add_file.assert_has_calls([call(str(tmp_path / f"{name}.joblib"), name="model.joblib"),
                                         call(str(tmp_path / "protocol.json"))])
        if chosen == "incumbent":
            assert "best" not in invocation.kwargs["aliases"]
    assert tracking.wandb.init.call_args.kwargs["config"]["promotion_policy"] == data["promotion_policy"]
    assert run.summary["selection_reason"] == "test reason"
    for field, value in data["uncertainty"]["boosted_vs_pair"].items():
        metric = f"validation/uncertainty/boosted_vs_pair/{field}"
        assert run.log.call_args.args[0][metric] == run.summary[metric] == value


@pytest.mark.parametrize("bad_alias", ["best", "candidate", "pair-candidate"])
def test_alias_mismatch_fails_the_run(registry, tmp_path, bad_alias):
    _, api, _ = registry
    lookup = api.artifact.side_effect
    api.artifact.side_effect = lambda path, **kw: (
        Mock(source_qualified_name="stale") if path == f"{tracking.TARGET}:{bad_alias}" else lookup(path))
    with pytest.raises(RuntimeError, match=f"{bad_alias} alias"):
        tracking.track(tmp_path, report("pair"))


def test_missing_bounds_are_not_charted_as_zero_when_retaining_pair(registry, tmp_path):
    run, _, aliases = registry
    saved = aliases["best"] = PAIR.replace(":v1", ":v0")
    data = report("incumbent")
    data["incumbent"] = saved
    data["uncertainty"]["boosted_vs_pair"].update(events=1, lower=None, upper=None)
    result = tracking.track(tmp_path, data)
    assert aliases["best"] == result["best_artifact"] == saved
    assert aliases["pair-candidate"] == PAIR
    assert "validation/uncertainty/boosted_vs_pair/lower" not in run.summary
    assert "validation/uncertainty/boosted_vs_pair/upper" not in run.log.call_args.args[0]


def test_failed_alternative_upload_leaves_best_alone(registry, tmp_path):
    run, _, aliases = registry

    def upload(artifact):
        if artifact.qualified_name == PAIR:
            raise RuntimeError("upload failed")
        return artifact

    run.log_artifact.side_effect = upload
    with pytest.raises(RuntimeError, match="upload failed"):
        tracking.track(tmp_path, report("boosted"))
    assert aliases == {"best": tracking.MODEL_ARTIFACT}


def test_initial_training_to_registered_pair_and_back(registry, tmp_path, monkeypatch):
    run, api, aliases = registry
    collections = api.registries.return_value[0].collections
    collections.return_value = []
    plan = weekly_protocol(read_protocol(), date(2027, 1, 7))
    start = date.fromisoformat(plan["train_before"])
    days = [(start + timedelta(weeks=i)).isoformat() for i in range(-1, 13)]
    rows = [dict(tournament_id=day, date=day, phase=1, round=1, table=i+1,
                 leader_1="A", leader_2="B", label=i%2) for day in days for i in range(40)]
    frame = prepare_frame(rows).assign(source_fetched_at="2027-01-07")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    data = train_run(frame, {}, plan, tmp_path, tracking=True, initial=True)
    record = next(tmp_path.glob("*/tracking.json"))
    assert data["chosen_model"] == "pair" and (record.parent / "boosted.joblib").is_file()
    assert json.loads(record.read_text())["best_artifact"] == aliases["pair-candidate"] == PAIR
    assert run.summary["selection_reason"] == data["selection_reason"]
    assert "validation/uncertainty/pair_minus_boosted/lower" in run.summary
    assert "Pair rule" in (tmp_path / "summary.md").read_text()

    collections.return_value = [tracking.COLLECTION]
    api.artifact.side_effect = None
    api.artifact.return_value = Mock(source_qualified_name=PAIR)
    api.artifact.return_value.download.return_value = str(tmp_path)
    (tmp_path / "model.joblib").write_bytes((record.parent / "pair.joblib").read_bytes())
    model, version = tracking.read_incumbent(tmp_path, initial=False, validation_start="2026-10-01")
    assert version == PAIR
    frame = pd.DataFrame([{"leader_1": "A", "leader_2": "B", "matchup_win_rate": .61}])
    assert model.probabilities(frame)[0] == .61
    joblib.dump(MatchupModel("leader"), tmp_path / "model.joblib")
    with pytest.raises(ValueError, match="kind"):
        tracking.read_incumbent(tmp_path, initial=False)


def test_refuse_unknown_source_before_download(registry, tmp_path):
    _, api, _ = registry
    artifact = Mock(source_qualified_name="different/project/optcg-pair:v1")
    api.artifact.side_effect = [artifact]
    with pytest.raises(ValueError, match="source"):
        tracking.read_incumbent(tmp_path, initial=False)
    artifact.download.assert_not_called()


def test_check_fit_dates_before_widening_validation(registry, tmp_path):
    _, api, _ = registry
    api.artifact.side_effect = None
    artifact = api.artifact.return_value
    artifact.source_qualified_name = BOOSTED
    artifact.download.return_value = str(tmp_path)
    artifact.logged_by.return_value = Mock(job_type="train", config={"protocol": {"train_before": "2026-10-01"}})
    with pytest.raises(ValueError, match="overlaps"):
        tracking.read_incumbent(tmp_path, initial=False, validation_start="2026-09-30")
    artifact.download.assert_not_called()
    joblib.dump(MatchupModel("gradient_boosting"), tmp_path / "model.joblib")
    tracking.read_incumbent(tmp_path, initial=False, validation_start="2026-10-01")
    artifact.logged_by.return_value = None
    with pytest.raises(ValueError, match="training dates"):
        tracking.read_incumbent(tmp_path, initial=False, validation_start="2026-10-01")
    artifact.source_qualified_name = tracking.MODEL_ARTIFACT
    tracking.read_incumbent(tmp_path, initial=False, validation_start="2026-04-01")


def test_legacy_ms3_uses_one_candidate_and_cannot_replace_weekly_best(registry, tmp_path):
    run, api, aliases = registry
    data = report("boosted")
    del data["test_scores"]
    data["protocol"] = {"train_before": "2026-04-01"}
    result = tracking.track(tmp_path, data)
    assert aliases == {"best": BOOSTED, "candidate": BOOSTED}
    assert "pair_candidate_artifact" not in result
    run.log.assert_not_called()
    data["incumbent"] = PAIR
    source = Mock(source_qualified_name=PAIR)
    source.logged_by.return_value = Mock(job_type="train", config={"protocol": {"rotation": "weekly"}})
    api.artifact.side_effect = [source]
    with pytest.raises(ValueError, match="different protocol"):
        tracking.track(tmp_path, data)
    assert run.link_artifact.call_count == 1

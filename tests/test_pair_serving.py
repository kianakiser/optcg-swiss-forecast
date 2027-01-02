"""Exercise the registry, prediction and monitoring paths entirely offline."""

from contextlib import closing
from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
from unittest.mock import Mock

from fastapi.testclient import TestClient
import joblib
import pytest

from optcg.features.store import prepare_frame
from optcg.inference import service
from optcg.inference.api import create_app
from optcg.monitoring import first_score_date
from optcg.training import tracking
from optcg.training.model import MatchupModel, fit_model
from optcg.training.rotation import read_protocol, weekly_protocol


PAIR = {"leader_1": "OP01-001", "leader_2": "OP02-002"}


def match(day, table, label, opponent=PAIR["leader_2"]):
    return {**PAIR, "leader_2": opponent, "label": label, "date": str(day),
            "tournament_id": str(day), "phase": 1, "round": 1, "table": table,
            "source_fetched_at": str(day)}


@pytest.mark.parametrize("name", ["pair", "boosted"])
def test_best_artifact_to_saved_forecast(name, tmp_path, monkeypatch):
    today = datetime.now(UTC).date()
    games = [match(today - timedelta(days=35), i, int(i < 45)) for i in range(60)]
    games.append(match(today - timedelta(days=1), 1, 0, "OP03-003"))
    frame = prepare_frame(games)
    model = MatchupModel("pair") if name == "pair" else fit_model(frame)
    version = f"{tracking.ENTITY}/{tracking.PROJECT}/optcg-{name}:v3"
    joblib.dump(model, tmp_path / "model.joblib")

    # Only the services are mocked. The registry reader still validates the
    # artifact name, loads the fitted object and passes it to the live API.
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.delenv("OPTCG_FORECAST_BUCKET", raising=False)
    monkeypatch.setenv("WANDB_API_KEY", "dummy")
    monkeypatch.setenv("HOPSWORKS_API_KEY", "dummy")
    project = Mock()
    view = project.get_feature_store.return_value.get_feature_view.return_value
    view.query.read.return_value = frame
    monkeypatch.setattr(service, "connect", lambda: project)
    registry = Mock(full_name="wandb-registry-model")
    registry.collections.return_value = [Mock()]
    api = Mock()
    api.registries.return_value = [registry]
    api.artifact.return_value.source_qualified_name = version
    api.artifact.return_value.download.return_value = str(tmp_path)
    monkeypatch.setattr(tracking.wandb, "Api", lambda **kwargs: api)

    path = tmp_path / "forecasts.sqlite3"
    with TestClient(create_app(log_path=path, refresh_loader=None)) as client:
        health = client.get("/health").json()
        forecast = client.post("/predict", json=PAIR).json()
        if name == "pair":
            rare = client.post("/predict", json={**PAIR, "leader_2": "OP03-003"}).json()
            assert rare["probability"] == pytest.approx(45 / 61 / 2)
            assert "Pair rule" in rare["warnings"][0]
    api.artifact.assert_called_once_with(f"{tracking.TARGET}:best", type="model")
    with closing(sqlite3.connect(path)) as db:
        saved = db.execute("SELECT response FROM forecasts WHERE forecast_id=?",
                           (forecast["forecast_id"],)).fetchone()
    assert json.loads(saved[0]) == forecast
    assert health["model_version"] == forecast["model_version"] == version
    assert health["model_kind"] == forecast["model_kind"] == model.kind
    # A new row built by the feature pipeline must get the same probability.
    row = prepare_frame([*games, match(today, 1, 0)]).tail(1).drop(columns="label")
    assert forecast["probability"] == pytest.approx(model.probabilities(row)[0])
    assert forecast["direct_matches"] == 60 and forecast["recent_direct_matches"] == 0


def test_cloud_switches_between_trees_and_pair_without_restart(monkeypatch):
    today = datetime.now(UTC).date()
    games = [match(today - timedelta(days=2), i, int(i < 45)) for i in range(60)]
    frame = prepare_frame(games)
    trees, pair = fit_model(frame), MatchupModel("pair")

    def snapshot(model, name):
        return service.make_snapshot(frame, {}, model, f"team/project/optcg-{name}:v1",
                                     as_of=today, mode="live")

    first, second = snapshot(trees, "boosted"), snapshot(pair, "pair")
    assert first.info.revision != second.info.revision
    monkeypatch.setenv("K_SERVICE", "forecast")
    monkeypatch.setenv("OPTCG_FORECAST_BUCKET", "test-forecasts")
    save = Mock()
    monkeypatch.setattr(service, "_save_to_bucket", save)
    app = create_app(lambda: first, refresh_loader=Mock(side_effect=[second, first]))
    with TestClient(app) as client:
        for index, expected in enumerate([first, second, first]):
            if index:
                app.state.due = datetime.now(UTC) - timedelta(seconds=1)
            result = client.post("/predict", json=PAIR).json()
            assert result["model_kind"] == expected.model.kind
            assert result["model_version"] == expected.info.model_version
            assert result["revision"] == client.get("/leaders").json()["revision"] == expected.info.revision
            assert save.call_args.args[1].model_dump(mode="json") == result
            if expected is second:
                assert result["probability"] == save.call_args.args[2]["matchup_win_rate"]
    assert save.call_count == 3


def test_serving_check_uses_only_temporary_storage_and_requires_live_revision(monkeypatch):
    from io import BytesIO

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import check_serving

    today = datetime.now(UTC).date()
    frame = prepare_frame([match(today - timedelta(days=1), 1, 1)])
    snapshot = service.make_snapshot(frame, {}, MatchupModel("pair"), "team/project/optcg-pair:v1",
                                     as_of=today, mode="live")
    info = snapshot.info.model_dump(mode="json")
    monkeypatch.setattr(check_serving, "load_snapshot", lambda: snapshot)
    monkeypatch.setattr(check_serving, "urlopen", lambda *a, **kw: BytesIO(json.dumps(info).encode()))
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.delenv("OPTCG_FORECAST_BUCKET", raising=False)
    predict = Mock(wraps=service.predict)
    monkeypatch.setattr(check_serving, "predict", predict)
    check_serving.main()
    assert not predict.call_args.args[-1].exists()
    info["revision"] = "old"
    with pytest.raises(RuntimeError, match="differs"):
        check_serving.main()
    monkeypatch.setenv("OPTCG_FORECAST_BUCKET", "production")
    with pytest.raises(RuntimeError, match="storage"):
        check_serving.main()
    predict.assert_called_once()


def test_monitor_checks_each_versions_validation_dates():
    plan = weekly_protocol(read_protocol(), date(2027, 1, 7))
    start = date(2026, 12, 29)
    assert plan["validation_weeks"] == 12
    assert first_score_date("optcg-pair:v0", plan) == start
    legacy = {**read_protocol(), "rotation": "weekly", "train_before": "2026-12-22",
              "validation_before": str(start), "final_test_start": str(start),
              "final_test_end_exclusive": "2027-01-05"}
    assert first_score_date("optcg-boosted:v1", legacy) == start
    for weeks in (1, 4, None, True):
        assert first_score_date("optcg-pair:v0", dict(plan, validation_weeks=weeks)) is None
    assert first_score_date("optcg-boosted:v1", dict(legacy, validation_weeks=12)) is None


def test_pair_monitor_keeps_test_cutoff_and_draws_only_one_pair_line(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import monitor_report as report

    clock = Mock()
    clock.now.return_value = datetime(2027, 1, 14, tzinfo=UTC)
    monkeypatch.setattr(report, "datetime", clock)
    days = ["2026-12-28", "2026-12-29", "2027-01-05"]
    frame = prepare_frame([match(day, 1, 1) for day in days])
    project = Mock()
    project.get_feature_store.return_value.get_feature_view.return_value.query.read.return_value = frame
    monkeypatch.setattr(report, "connect", lambda: project)
    version = "team/project/optcg-pair:v1"
    monkeypatch.setattr(report, "read_incumbent", lambda *a, **kw: (MatchupModel("pair"), version))
    plan = weekly_protocol(read_protocol(), date(2027, 1, 7))
    api = Mock()
    api.artifact.return_value.source_qualified_name = version
    api.artifact.return_value.logged_by.return_value = Mock(job_type="train", config={"protocol": plan})
    monkeypatch.setattr(report.wandb, "Api", lambda: api)
    monkeypatch.setenv("SERVED_VERSION", version)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    publish = Mock()
    monkeypatch.setattr(report, "publish", publish)
    report.main()

    rows, source, kind, notes, warnings = publish.call_args.args
    assert source == version and kind == "pair"
    assert any("Pair rule" in note for note in notes)
    assert "pair" in rows[-3] and "model" not in rows[-3]
    assert all(row["model"] == row["pair"] for row in rows[-2:])
    assert not any("Pair rule had a lower" in warning for warning in warnings)
    history = list(report.points(rows))
    assert report.brier_series(history, kind) == ["brier/pair", "brier/leader"]
    assert "brier/model" in report.brier_series(history, "gradient_boosting")

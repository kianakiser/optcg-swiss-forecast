from contextlib import closing
from datetime import UTC, datetime, timedelta
import json
import sqlite3
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pandas as pd
import pytest
from wandb.errors import AuthenticationError

from optcg.features.store import prepare_frame
from optcg.inference import api, service
from optcg.inference.api import create_app
from optcg.training import tracking
from optcg.training.model import FEATURES, MatchupModel


PAIR = {"leader_1": "OP01-001", "leader_2": "OP02-002"}
VERSION = "team/project/optcg-pair:v4"


def history(day, age=1):
    rows = [{**PAIR, "label": int(i < 5)} for i in range(6)]
    rows.append({**PAIR, "leader_2": "ST01-003", "label": 0})
    return pd.DataFrame(rows).assign(date=(day - timedelta(days=age)).isoformat(),
                                     source_fetched_at=f"{day}T00:00:00Z")


@pytest.fixture
def snapshot():
    today = datetime.now(UTC).date()
    return service.make_snapshot(history(today), {"feature_view": "matchup_training"},
                                 MatchupModel("pair"), VERSION, as_of=today, mode="live")


def test_live_startup_loads_both_once_and_persists_each_request(tmp_path, monkeypatch):
    today = datetime.now(UTC).date()
    for name in ("HOPSWORKS_API_KEY", "WANDB_API_KEY"):
        monkeypatch.setenv(name, "dummy")
    rows = history(today).to_dict("records") + history(today, age=0).to_dict("records")
    for i, row in enumerate(rows):
        row.update(tournament_id=row["date"], phase=1, round=1, table=i)
    store = Mock()
    get_view = store.return_value.get_feature_store.return_value.get_feature_view
    get_view.return_value.query.read.return_value = prepare_frame(rows)
    model = MatchupModel("pair")
    spy = Mock(wraps=model.probabilities)
    model.probabilities = spy
    registry = Mock(return_value=(model, VERSION))
    monkeypatch.setattr(service, "connect", store)
    monkeypatch.setattr(service, "read_incumbent", registry)
    path = tmp_path / "log.sqlite3"
    with TestClient(create_app(log_path=path)) as client:
        assert client.get("/").status_code == 200
        monkeypatch.setattr(api, "CARD_LABELS", {
            "OP01-001": {"name": "Roronoa Zoro", "colors": "Red"},
            "OP02-002": {"name": "Monkey.D.Garp", "colors": "Red/Black"},
            "OP99-099": {"name": "Unplayed card", "colors": "Red"},
        })
        choices = client.get("/leaders").json()
        # Names and colours help pick a card. Only IDs from match history are eligible.
        assert choices["leaders"] == ["OP01-001", "OP02-002", "ST01-003"]
        assert choices["cards"]["OP01-001"] == {"name": "Roronoa Zoro", "colors": "Red"}
        assert set(choices["cards"]) == {"OP01-001", "OP02-002"}
        assert not path.exists()
        assert client.get("/health").json()["model_version"] == VERSION
        first = client.post("/predict", json=PAIR).json()
        reverse = client.post("/predict", json=dict(zip(PAIR, reversed(PAIR.values())))).json()
        assert first["forecast_id"] != reverse["forecast_id"]
        assert first["model_version"] == VERSION
        assert datetime.fromisoformat(first["predicted_at"]).tzinfo == UTC
        assert first["as_of"] == today.isoformat()
        assert first["direct_matches"] == first["recent_direct_matches"] == 6
        assert first["probability"] == pytest.approx((5 + 64 * (5/7 + 5/6) / 2) / 70)
        assert first["probability"] + reverse["probability"] == pytest.approx(1)
    get_view.assert_called_once_with(name="matchup_training", version=1)
    get_view.return_value.query.read.assert_called_once_with(dataframe_type="pandas")
    registry.assert_called_once()
    assert registry.call_args.kwargs == {"initial": False}
    assert set(spy.call_args.args[0].columns) == set(FEATURES) | set(PAIR)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0] == 2
        row = db.execute("SELECT model_version, response, features, source FROM forecasts "
                         "WHERE forecast_id = ?", (first["forecast_id"],)).fetchone()
    assert row[0] == VERSION and json.loads(row[1]) == first
    assert set(json.loads(row[2])) == set(FEATURES)
    assert json.loads(row[3])["feature_view_version"] == 1


def test_new_pair_and_mirror(snapshot, tmp_path):
    with TestClient(create_app(lambda: snapshot, tmp_path / "log")) as client:
        unseen = client.post("/predict", json={**PAIR, "leader_1": "ST01-003"}).json()
        assert unseen["warnings"] and unseen["direct_matches"] == 0
        mirror = client.post("/predict", json={**PAIR, "leader_2": PAIR["leader_1"]}).json()
        assert mirror["probability"] == 0.5
        assert snapshot.info.warnings == []


@pytest.mark.parametrize("change", [{"label": 1}, {"leader_2": ""}, {"as_of": "2019-01-01"},
                                    {"leader_1": "OP99-099"}, {"leader_1": 1}])
def test_bad_requests_are_never_saved(change, snapshot, tmp_path):
    with TestClient(create_app(lambda: snapshot, tmp_path / "log")) as client:
        assert client.post("/predict", json={**PAIR, **change}).status_code == 422
    assert not (tmp_path / "log").exists()


def test_startup_failure_never_falls_back_or_leaks(caplog, tmp_path):
    def broken():
        raise RuntimeError("private detail")

    with TestClient(create_app(broken, tmp_path / "log")) as client:
        for response in (client.get("/health"), client.get("/leaders"), client.post("/predict", json=PAIR)):
            assert response.status_code == 503
            assert "private detail" not in response.text + caplog.text
    assert not (tmp_path / "log").exists()


@pytest.fixture
def live_view(monkeypatch):
    monkeypatch.setenv("HOPSWORKS_API_KEY", "fake-history-key")
    monkeypatch.setenv("WANDB_API_KEY", "fake-model-key")
    events = history(datetime.now(UTC).date()).to_dict("records")
    for i, row in enumerate(events):
        row.update(tournament_id="cup", phase=1, round=1, table=i)
    login = Mock()
    query = login.return_value.get_feature_store.return_value.get_feature_view.return_value.query
    query.read.return_value = prepare_frame(events)
    monkeypatch.setattr(service, "connect", login)
    return query


@pytest.mark.parametrize("stage", ["history", "rows", "auth", "model"])
def test_live_errors_name_the_failing_stage_without_leaking(live_view, monkeypatch, caplog, tmp_path, stage):
    model = Mock(side_effect=RuntimeError("private detail"))
    monkeypatch.setattr(service, "read_incumbent", model)
    if stage == "history":
        live_view.read.side_effect = ConnectionError("private detail")
        expected = "from Hopsworks"
    elif stage == "rows":
        live_view.read.return_value = pd.DataFrame()
        expected = "failed validation"
    elif stage == "auth":
        model.side_effect = AuthenticationError("private detail")
        expected = "W&B sign-in failed"
    else:
        expected = "selected model from W&B"
    with TestClient(create_app(log_path=tmp_path / "log")) as client:
        for response in (client.get("/health"), client.get("/leaders"), client.post("/predict", json=PAIR)):
            assert response.status_code == 503
            assert expected in response.json()["detail"]
            assert "private detail" not in response.text + caplog.text
    assert model.call_count == int(stage in {"auth", "model"})
    assert not (tmp_path / "log").exists()


def test_retry_only_wandb_keeps_history_and_uses_updated_key(live_view, monkeypatch):
    registry = Mock(side_effect=[AuthenticationError("failed"), (MatchupModel("pair"), VERSION)])
    monkeypatch.setattr(service, "read_incumbent", registry)
    prompt = Mock(return_value=" replacement ")
    snapshot = service.load_snapshot(retry_wandb=prompt)
    assert snapshot.info.mode == "live" and snapshot.info.model_version == VERSION
    live_view.read.assert_called_once()
    prompt.assert_called_once_with()
    assert registry.call_count == 2
    # Check that the next SDK client explicitly receives the replacement.
    api = Mock(side_effect=AuthenticationError("stop before network"))
    monkeypatch.setattr(tracking.wandb, "Api", api)
    with pytest.raises(AuthenticationError):
        tracking.read_incumbent(None, initial=False)
    assert api.call_args.kwargs["api_key"] == "replacement"


def test_wandb_retries_are_bounded(live_view, monkeypatch):
    registry = Mock(side_effect=RuntimeError("HTTP 401 Unauthorized"))
    monkeypatch.setattr(service, "read_incumbent", registry)
    prompt = Mock(return_value="invalid")
    with pytest.raises(service.StartupError, match="W&B sign-in failed"):
        service.load_snapshot(retry_wandb=prompt)
    assert registry.call_count == 3 and prompt.call_count == 2
    live_view.read.assert_called_once()


def test_no_unlogged_prediction(snapshot, tmp_path):
    with TestClient(create_app(lambda: snapshot, tmp_path)) as client:
        assert client.post("/predict", json=PAIR).status_code == 503


def test_invalid_snapshot_and_freshness(snapshot, tmp_path):
    day = snapshot.info.as_of
    def build(frame, version=VERSION):
        return service.make_snapshot(frame, {}, snapshot.model, version, as_of=day, mode="live")

    with pytest.raises(ValueError, match="specific model"):
        build(history(day), "project/model:best")
    with pytest.raises(ValueError, match="earlier dates"):
        build(history(day, age=0))
    with pytest.raises(ValueError, match="collection time"):
        build(history(day).assign(source_fetched_at=f"{day + timedelta(days=1)}T00:00:00Z"))
    assert build(history(day, age=5)).info.warnings
    snapshot.info.as_of -= timedelta(days=1)
    with TestClient(create_app(lambda: snapshot, tmp_path / "log")) as client:
        assert client.get("/health").status_code == client.post("/predict", json=PAIR).status_code == 503


def test_unfitted_model_cannot_pass_readiness():
    day = datetime.now(UTC).date()
    with pytest.raises(ValueError, match="unfitted"):
        service.make_snapshot(history(day), {}, MatchupModel("gradient_boosting"),
                              VERSION, as_of=day, mode="live")


def wait_for_health(client, condition):
    deadline = monotonic() + 4
    while monotonic() < deadline:
        response = client.get("/health")
        if response.is_success and condition(response.json()):
            return response.json()
        sleep(0.01)
    pytest.fail(f"Refresh timed out. Last status {response.status_code}")


def test_refresh_reloads_hopsworks_and_selected_version_together(live_view, monkeypatch, tmp_path):
    # Hold W&B after the new history arrives. A concurrent forecast must still
    # use the old pair of sources, and a page check must not start a second read.
    entered, release = Event(), Event()
    original = live_view.read.return_value
    new = original.iloc[[0]].assign(table=50, leader_2="OP03-003")
    live_view.read.side_effect = [original, pd.concat([original, new], ignore_index=True)]

    def registry(directory, initial):
        assert not initial
        if live_view.read.call_count == 1:
            return MatchupModel("pair"), VERSION
        entered.set()
        assert release.wait(4)
        return MatchupModel("constant"), "team/project/optcg-constant:v5"

    monkeypatch.setattr(service, "read_incumbent", registry)
    log = tmp_path / "log"
    app = create_app(log_path=log, refresh_seconds=0.15)
    with TestClient(app) as client:
        try:
            assert entered.wait(4)
            before = client.post("/predict", json=PAIR).json()
            assert before["model_version"] == VERSION and before["history_size"] == 7
            assert before["probability"] != 0.5
            assert "OP03-003" not in client.get("/leaders").json()["leaders"]
            assert live_view.read.call_count == 2
            live_view.read.side_effect = None
            live_view.read.return_value = pd.concat([original, new], ignore_index=True)
        finally:
            release.set()
        after = wait_for_health(client, lambda info: info["history_size"] == 8)
        assert after["model_version"] == "team/project/optcg-constant:v5"
        leaders = client.get("/leaders").json()
        assert "OP03-003" in leaders["leaders"]
        assert leaders["revision"] == after["revision"] != before["revision"]
        result = client.post("/predict", json=PAIR).json()
        assert result["probability"] == 0.5
        assert result["model_version"] == after["model_version"]
    with closing(sqlite3.connect(log)) as db:
        saved = db.execute("SELECT model_version FROM forecasts ORDER BY rowid").fetchall()
        assert saved == [(VERSION,), (after["model_version"],)]


@pytest.mark.parametrize("unavailable", ["Hopsworks", "W&B"])
def test_failed_refresh_keeps_checked_snapshot_then_recovers(
        unavailable, snapshot, live_view, monkeypatch, tmp_path, caplog):
    registry = Mock(return_value=(MatchupModel("pair"), "team/project/optcg-pair:v5"))
    monkeypatch.setattr(service, "read_incumbent", registry)
    failing = live_view.read if unavailable == "Hopsworks" else registry
    failing.side_effect = RuntimeError("private detail")
    with TestClient(create_app(lambda: snapshot, tmp_path / "log",
                               refresh_seconds=0.04, retry_seconds=0.05)) as client:
        failure = wait_for_health(client, lambda info: info["refresh_error"])
        assert failure["model_version"] == VERSION
        forecast = client.post("/predict", json=PAIR).json()
        assert forecast["refresh_error"] == failure["refresh_error"]
        assert "private detail" not in json.dumps(forecast) + caplog.text
        failing.side_effect = None
        fresh = wait_for_health(client, lambda info: not info["refresh_error"])
        assert fresh["model_version"].endswith(":v5")
        assert snapshot.info.refresh_error is None


def test_empty_start_recovers_automatically(snapshot, tmp_path):
    first = Mock(side_effect=ConnectionError("offline"))
    with TestClient(create_app(first, tmp_path / "log", refresh_loader=lambda: snapshot,
                               retry_seconds=0.05)) as client:
        assert client.get("/health").status_code == 503
        wait_for_health(client, lambda info: info["model_version"] == VERSION)
        assert client.post("/predict", json=PAIR).status_code == 200


def test_midnight_rolls_history_and_never_serves_yesterday(monkeypatch, tmp_path):
    class Clock(datetime):
        current = datetime(2026, 12, 31, 23, 59, 59, 900000, tzinfo=UTC)

        @classmethod
        def now(cls, tz):
            return cls.current

    monkeypatch.setattr(api, "datetime", Clock)
    monkeypatch.setattr(service, "datetime", Clock)
    day = Clock.current.date()
    midnight = datetime(2027, 1, 1, tzinfo=UTC)
    assert api.next_check(Clock.current, 1800) == midnight
    assert api.next_check(midnight, 1800) == midnight + timedelta(minutes=30)
    frame = history(day, age=28)

    def read():
        return service.make_snapshot(frame, {}, MatchupModel("pair"), VERSION,
                                     as_of=Clock.current.date(), mode="live")

    remote = Mock(side_effect=ConnectionError("offline"))
    with TestClient(create_app(read, tmp_path / "log", refresh_loader=remote,
                               retry_seconds=0.05)) as client:
        before = client.post("/predict", json=PAIR).json()
        assert before["recent_direct_matches"] == 6
        Clock.current = midnight
        assert client.post("/predict", json=PAIR).status_code == 503
        deadline = monotonic() + 4
        while not client.app.state.load_error and monotonic() < deadline:
            sleep(0.01)
        assert remote.called and client.get("/health").status_code == 503
        remote.side_effect = read
        Clock.current += timedelta(seconds=1)
        info = wait_for_health(client, lambda data: data["as_of"] == "2027-01-01")
        assert info["revision"] != before["revision"]
        after = client.post("/predict", json=PAIR).json()
        assert after["direct_matches"] == 6 and after["recent_direct_matches"] == 0


def test_revision_changes_for_corrected_results_but_not_read_order(snapshot):
    day = snapshot.info.as_of
    frame = history(day)

    def revision(rows):
        return service.make_snapshot(rows, {}, snapshot.model, VERSION, as_of=day, mode="live").info.revision

    assert revision(frame.iloc[::-1]) == snapshot.info.revision
    frame.loc[0, "label"] = 0
    assert revision(frame) != snapshot.info.revision


def test_historical_preview_never_refreshes(snapshot, tmp_path):
    snapshot.info.mode = "replay"
    refresh = Mock()
    with TestClient(create_app(lambda: snapshot, tmp_path / "log", refresh_loader=refresh,
                               refresh_seconds=0.01)) as client:
        sleep(0.04)
        assert client.get("/health").json()["mode"] == "replay"
    refresh.assert_not_called()


def test_cloud_checks_after_idle_once_for_concurrent_visitors(snapshot, monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setenv("K_SERVICE", "optcg-ms4")
    fresh = snapshot.info.model_copy(update={"model_version": "team/project/pair:v5"})
    refresh = Mock(return_value=service.Snapshot(fresh, snapshot.model, snapshot.history, {}))
    app = create_app(lambda: snapshot, tmp_path / "log", refresh_loader=refresh)
    with TestClient(app) as client:
        assert client.get("/health").json()["model_version"] == VERSION
        app.state.due = datetime.now(UTC) - timedelta(hours=1)
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(client.get, ["/health"] * 4))
        assert all(r.json()["model_version"] == fresh.model_version for r in responses)
        refresh.assert_called_once()
        assert client.get("/openapi.json").status_code == 404


def test_cloud_failure_hides_key_instructions_and_retries_on_request(snapshot, monkeypatch, tmp_path):
    monkeypatch.setenv("K_SERVICE", "optcg-ms4")
    broken = Mock(side_effect=service.StartupError("W&B sign-in failed."))
    app = create_app(broken, tmp_path / "log", refresh_loader=lambda: snapshot)
    with TestClient(app) as client:
        result = client.get("/health")
        assert result.status_code == 503 and "W&B" not in result.text
        app.state.due = datetime.now(UTC) - timedelta(minutes=1)
        assert client.get("/leaders").json()["revision"] == snapshot.info.revision

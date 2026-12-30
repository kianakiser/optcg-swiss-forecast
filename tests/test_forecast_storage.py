"""Check Cloud Storage requests without sending them or loading any real keys."""

from contextlib import closing
from datetime import UTC, datetime, timedelta
import json
import sqlite3
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
import google.auth
from google.auth.credentials import AnonymousCredentials
import pandas as pd
import pytest
import requests

from optcg.inference.api import create_app
from optcg.inference.service import make_snapshot
from optcg.training.model import FEATURES, MatchupModel


PAIR = {"leader_1": "OP01-001", "leader_2": "OP02-002"}


@pytest.fixture
def snapshot():
    day = datetime.now(UTC).date()
    yesterday = (day - timedelta(days=1)).isoformat()
    history = pd.DataFrame([{**PAIR, "date": yesterday, "label": 1,
                             "source_fetched_at": f"{yesterday}T12:00:00Z"}])
    return make_snapshot(history, {"feature_view": "matchup_training"}, MatchupModel("pair"),
                         "team/project/optcg-pair:v4", as_of=day, mode="live")


@pytest.fixture
def uploads(monkeypatch):
    monkeypatch.setenv("OPTCG_FORECAST_BUCKET", "example-forecasts")
    monkeypatch.setattr(google.auth, "default", lambda **kwargs: (AnonymousCredentials(), None))
    calls = []

    def send(session, request, **kwargs):
        calls.append((request, kwargs))
        name = parse_qs(urlsplit(request.url).query)["name"][0]
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps({"name": name}).encode()
        return response

    monkeypatch.setattr(requests.Session, "send", send)
    return calls


def test_cloud_forecast_creates_one_object_per_request(snapshot, uploads, tmp_path):
    path = tmp_path / "local.sqlite3"
    with TestClient(create_app(lambda: snapshot, path)) as client:
        result = client.post("/predict", json=PAIR)
    assert result.status_code == 200
    forecast = result.json()
    assert not path.exists()
    [(request, options)] = uploads
    assert request.method == "POST" and options["timeout"] > 0
    assert options["allow_redirects"] is False
    assert request.headers["Content-Type"] == "application/json"
    url = urlsplit(request.url)
    assert url.scheme == "https" and url.netloc == "storage.googleapis.com"
    assert url.path == "/upload/storage/v1/b/example-forecasts/o"
    params = parse_qs(url.query)
    assert params["name"] == [f"forecasts/{forecast['predicted_at'][:10]}/{forecast['forecast_id']}.json"]
    assert params["ifGenerationMatch"] == ["0"]
    assert params["uploadType"] == ["media"]
    record = json.loads(request.body)
    assert record["response"] == forecast
    assert record["source"] == snapshot.source
    assert record["compute_ms"] >= 0
    assert set(record["features"]) == set(FEATURES)
    assert record["features"] == snapshot.history.features(*PAIR.values())


@pytest.mark.parametrize("failure", [403, 412, "wrong object", "timeout"])
def test_failed_upload_blocks_forecast(snapshot, uploads, tmp_path, monkeypatch, failure, caplog):
    def fail(*args, **kwargs):
        if failure == "timeout":
            raise requests.Timeout("private detail")
        response = requests.Response()
        response.status_code = failure if isinstance(failure, int) else 200
        response._content = b'{"name":"private detail"}'
        return response

    monkeypatch.setattr(requests.Session, "send", fail)
    path = tmp_path / "local.sqlite3"
    with TestClient(create_app(lambda: snapshot, path)) as client:
        result = client.post("/predict", json=PAIR)
    assert result.status_code == 503 and not path.exists()
    assert "private detail" not in result.text + caplog.text


def test_cloud_run_without_bucket_cannot_silently_use_disk(snapshot, uploads, tmp_path, monkeypatch):
    monkeypatch.setenv("K_SERVICE", "test-inference")
    monkeypatch.delenv("OPTCG_FORECAST_BUCKET")
    path = tmp_path / "local.sqlite3"
    with TestClient(create_app(lambda: snapshot, path)) as client:
        assert client.post("/predict", json=PAIR).status_code == 503
    assert not uploads and not path.exists()


def test_replay_always_keeps_separate_local_log(snapshot, uploads, tmp_path):
    snapshot.info.mode = "replay"
    path = tmp_path / "replay.sqlite3"
    with TestClient(create_app(lambda: snapshot, path)) as client:
        result = client.post("/predict", json=PAIR)
    assert result.status_code == 200 and not uploads
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT forecast_id FROM forecasts").fetchone()[0] == result.json()["forecast_id"]

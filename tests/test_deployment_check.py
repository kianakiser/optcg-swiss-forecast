"""Exercise the preview checks with an in-process app and no cloud connections."""

from datetime import UTC, datetime, timedelta
from io import BytesIO
import json
from pathlib import Path
from urllib.request import Request

from fastapi.testclient import TestClient
import pytest

from optcg.features.store import prepare_frame
from optcg.inference import api, service
from optcg.training.model import MatchupModel, fit_model


PREVIEW = "https://preview---forecast-12345.europe-west6.run.app"
LEADERS = {"leader_1": "OP01-001", "leader_2": "OP02-002"}


@pytest.fixture
def serving(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import check_serving

    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.delenv("OPTCG_FORECAST_BUCKET", raising=False)
    monkeypatch.setattr(check_serving, "load_snapshot", lambda: pytest.fail("Unexpected access to providers"))
    return check_serving


@pytest.mark.parametrize("args", [
    ["--url", "http://preview.run.app"], ["--url", "https://preview.run.app.example.com"],
    ["--url", PREVIEW + "/health"], ["--record", "file.json"],
])
def test_bad_arguments_fail_before_loading_data(serving, args):
    with pytest.raises(SystemExit) as error:
        serving.main(args)
    assert error.value.code == 2


@pytest.mark.parametrize("model", ["pair", "boosted"])
def test_preview_checks_live_api_and_creates_private_readback_file(serving, monkeypatch, tmp_path, model, capsys):
    today = datetime.now(UTC).date()
    day = str(today - timedelta(days=1))
    frame = prepare_frame([
        {**LEADERS, "label": int(i < 40), "date": day, "source_fetched_at": day,
         "tournament_id": "event", "phase": 1, "round": 1, "table": i} for i in range(60)
    ])
    method = MatchupModel("pair") if model == "pair" else fit_model(frame)
    snapshot = service.make_snapshot(frame, {}, method, f"team/project/optcg-{model}:v1",
                                     as_of=today, mode="live")
    monkeypatch.setattr(serving, "load_snapshot", lambda: snapshot)
    monkeypatch.setattr(api, "CARD_LABELS", {leader: {"name": leader} for leader in LEADERS.values()})
    output = tmp_path / "private.json"
    args = ["--url", PREVIEW + "/", "--predict", "--record", str(output)]
    calls = []
    overrides = {}

    with TestClient(api.create_app(lambda: snapshot, tmp_path / "app.db", refresh_loader=None)) as client:
        def read(request, timeout):
            assert timeout == 120
            url = request.full_url if isinstance(request, Request) else request
            assert url.startswith(PREVIEW + "/")
            path = url.removeprefix(PREVIEW)
            calls.append(path)
            if path == "/predict":
                assert request.get_method() == "POST" and json.loads(request.data) == LEADERS
                response = client.post(path, json=LEADERS)
            else:
                response = client.get(path)
            assert response.status_code == 200
            if path not in overrides:
                return BytesIO(response.content)
            if path == "/":
                return BytesIO(b"Old UI")
            return BytesIO(json.dumps({**response.json(), **overrides[path]}).encode())

        monkeypatch.setattr(serving, "urlopen", read)
        serving.main(args)
        assert calls == ["/health", "/", "/leaders", "/predict"]
        record = json.loads(output.read_text())
        assert output.stat().st_mode & 0o777 == 0o600
        assert record["features"] == snapshot.history.features(*LEADERS.values())
        assert record["response"]["model_version"] == snapshot.info.model_version
        assert record["response"]["forecast_id"] not in capsys.readouterr().out
        output.unlink()

        for path, changes in [
            ("/", {}), ("/leaders", {"cards": {}}), ("/leaders", {"revision": "older"}),
            ("/predict", {"model_version": "team/project/optcg-pair:v2"}),
            ("/predict", {"probability": 0.1234}), ("/predict", {"forecast_id": "../invalid"}),
        ]:
            overrides = {path: changes}
            with pytest.raises(RuntimeError, match="differs|picker"):
                serving.main(args)
            assert not output.exists()

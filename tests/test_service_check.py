from datetime import UTC, datetime, timedelta
from io import BytesIO
import json
from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.fixture
def service(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import check_service

    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    return check_service


def live(now):
    return {"mode": "live", "as_of": now.date().isoformat(), "history_size": 42,
            "latest_match_date": (now.date() - timedelta(days=2)).isoformat(),
            "model_version": "team/project/trees:v3", "loaded_at": now.isoformat(),
            "refresh_error": None}


@pytest.mark.parametrize("field,value", [
    ("mode", "replay"), ("as_of", "2026-12-31"), ("latest_match_date", "2027-01-01"),
    ("model_version", "team/project/trees:best"), ("model_version", "team/project/trees:v2\nmore=value"),
    ("history_size", 0), ("history_size", True), ("loaded_at", "2027-01-01T00:00:00"),
])
def test_invalid_or_stale_snapshot_fails(service, field, value):
    now = datetime(2027, 1, 1, tzinfo=UTC)
    with pytest.raises(ValueError):
        service.check({**live(now), field: value}, now)


def test_service_warnings_are_safe(service, monkeypatch, tmp_path, capsys):
    now = datetime(2027, 1, 1, 8, tzinfo=UTC)
    clock = Mock(wraps=datetime)
    clock.now.return_value = now
    monkeypatch.setattr(service, "datetime", clock)
    info = live(now)
    assert service.check(info, now) == []
    info.update(refresh_error="private details", latest_match_date="2020-01-01",
                loaded_at=(now - timedelta(hours=1)).isoformat())

    def read(url, timeout):
        assert url.endswith("/health") and timeout == 120
        return BytesIO(json.dumps(info).encode())

    monkeypatch.setattr(service, "urlopen", read)
    assert service.main() == 0
    output = capsys.readouterr().out
    summary = (tmp_path / "summary").read_text()
    assert output.count("::warning::") == 3 and "refresh failed" in summary
    assert "private details" not in output + summary
    assert (tmp_path / "output").read_text() == "model_version=team/project/trees:v3\n"


def test_unavailable_service_fails_closed(service, monkeypatch, tmp_path, capsys):
    def unavailable(*args, **kwargs):
        raise TimeoutError("private details")

    monkeypatch.setattr(service, "urlopen", unavailable)
    assert service.main() == 1
    output = capsys.readouterr().out
    assert "::error::" in output and "private details" not in output
    assert "unavailable" in (tmp_path / "summary").read_text()
    assert not (tmp_path / "output").exists()

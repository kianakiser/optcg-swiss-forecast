"""Offline request monitoring tests. Never call gcloud during a test."""

from datetime import UTC, datetime
import json
from pathlib import Path
import subprocess
from unittest.mock import Mock

import pytest


@pytest.fixture
def monitor(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import monitor_requests

    runner = Mock(return_value=subprocess.CompletedProcess([], 0, stdout="[]"))
    monkeypatch.setattr(monitor_requests.subprocess, "run", runner)
    clock = Mock()
    clock.now.return_value = datetime(2027, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(monitor_requests, "datetime", clock)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    return monitor_requests


def entry(revision, status=200, latency="0.010s"):
    request = {"status": status}
    if latency is not None:
        request["latency"] = latency
    return {"resource": {"labels": {"revision_name": revision}}, "httpRequest": request}


def test_empty_day_still_checks_only_scoped_projected_logs(monitor, tmp_path):
    assert monitor.main() == 0
    command = monitor.subprocess.run.call_args.args[0]
    assert command[:3] == ["gcloud", "logging", "read"]
    assert 'timestamp >= "2026-12-31T00:00:00Z"' in command[3]
    assert 'timestamp < "2027-01-01T00:00:00Z"' in command[3]
    assert 'httpRequest.requestMethod="POST"' in command[3] and "/predict" in command[3]
    assert "https://optcg-leader-matchup-" in command[3]  # No tagged previews.
    assert "--resource-names=projects/optcg-mlops-hs26/locations/global/buckets/_Default/views/optcg-requests" in command
    assert "--format=json(resource.labels.revision_name,httpRequest.status,httpRequest.latency)" in command
    assert "--limit=10001" in command
    assert "No prediction requests" in (tmp_path / "summary").read_text()


def test_p95_and_error_counts_by_revision(monitor, tmp_path, capsys):
    rows = [entry("old") for _ in range(18)]
    rows += [entry("old", 422, "0.020s"), entry("old", 200, "0.300s"),
             entry("new", 503, None), entry("new", 200, "1.25s"), entry("", 429, None)]
    monitor.subprocess.run.return_value.stdout = json.dumps(rows)
    assert monitor.main() == 0
    assert "::warning::The /predict endpoint returned HTTP 5xx" in capsys.readouterr().out
    text = (tmp_path / "summary").read_text()
    assert "| old | 20 | 1 | 0 | 20 | 20.0 ms |" in text
    assert "| new | 2 | 0 | 1 | 1 | 1250.0 ms |" in text
    assert "| unassigned | 1 | 1 | 0 | 0 | — |" in text


@pytest.mark.parametrize("failure", [
    subprocess.CalledProcessError(1, ["private"]), subprocess.TimeoutExpired("private", 1),
    "private", "{}", json.dumps([entry("private|bad")]), json.dumps([entry("a", "private")]),
    json.dumps([entry("a", 200, "private")]), json.dumps([entry("private")] * 3),
])
def test_query_failure_or_incomplete_output_is_not_an_empty_day(monitor, failure, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(monitor, "MAX_REQUESTS", 2)
    if isinstance(failure, Exception):
        monitor.subprocess.run.side_effect = failure
    else:
        monitor.subprocess.run.return_value.stdout = failure
    assert monitor.main() == 1
    text = capsys.readouterr().out + (tmp_path / "summary").read_text()
    assert "::error::" in text and "unavailable" in text
    assert "private" not in text and "No prediction requests" not in text

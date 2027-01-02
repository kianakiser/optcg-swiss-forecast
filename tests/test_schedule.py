"""GitHub schedule checks use synthetic histories and never trigger a workflow."""

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import subprocess

import pytest


THU = datetime(2027, 1, 7, 6, 43, tzinfo=UTC)
WED = datetime(2027, 1, 6, 21, 17, tzinfo=UTC)


def run(at, **changes):
    return dict({"event": "schedule", "head_branch": "main", "created_at": at.isoformat(),
                 "status": "completed", "conclusion": "success", "run_attempt": 1,
                 "html_url": "https://example.org/job", "run_started_at": at.isoformat(),
                 "updated_at": (at + timedelta(minutes=2)).isoformat()}, **changes)


@pytest.fixture
def schedule(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import check_schedule
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/project")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "outputs"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    return check_schedule


@pytest.mark.parametrize("hours, expected", [(1, "warning"), (12, "error")])
@pytest.mark.parametrize("pending", [[], [run(THU, status="queued", conclusion=None)]])
def test_manual_branch_and_older_rerun_cannot_clear_the_slot(schedule, hours, expected, pending):
    old = run(THU - timedelta(weeks=1), run_started_at=THU.isoformat(), run_attempt=2)
    ignored = [old, run(THU, event="workflow_dispatch"), run(THU, head_branch="topic")]
    ready, level, detail = schedule.assess(ignored + pending, THU, THU + timedelta(hours=hours))
    assert not ready and level == expected
    assert ("queued" if pending else "No scheduled run") in detail


def test_real_failures_and_duplicate_runs_need_review_even_during_grace(schedule):
    for history in ([run(THU, conclusion="failure")], [run(THU), run(THU + timedelta(minutes=5))]):
        assert schedule.assess(history, THU, THU + timedelta(minutes=10))[:2] == (False, "error")


def test_late_retry_is_reported_as_recovered(schedule):
    friday = THU + timedelta(days=1)
    history = [run(THU, run_started_at=friday.isoformat(), run_attempt=2)]
    ready, level, message = schedule.assess(history, THU, friday)
    assert ready and level == "warning" and "attempt 2" in message and "08 Jan" in message


@pytest.mark.parametrize("now,expected", [
    (THU - timedelta(minutes=1), "false"),
    (THU + timedelta(hours=1), "true"),
    (THU + timedelta(days=1), "true"),
])
def test_previous_thursday_cannot_unlock_the_new_test_week(schedule, now, expected, monkeypatch, tmp_path):
    def api(command, timeout):
        assert command[:2] == ["gh", "api"]
        assert "branch=main&event=schedule" in command[2]
        if "training.yml" in command[2]:
            rows = [run(THU - timedelta(weeks=1)), run(THU)]
        else:
            rows = [run(WED), run(WED + timedelta(days=1), event="workflow_dispatch")]
            if now > THU + timedelta(hours=20):
                rows.append(run(WED + timedelta(days=1)))
        return json.dumps({"workflow_runs": [r for r in rows if datetime.fromisoformat(r["created_at"]) < now]})

    monkeypatch.setattr(subprocess, "check_output", api)
    assert schedule.main(now) == 0
    assert (tmp_path / "outputs").read_text() == f"training_ready={expected}\n"
    assert "Last successful update" in (tmp_path / "summary").read_text()


def test_lookup_error_fails_closed_and_preserves_daily_evidence(schedule, monkeypatch, tmp_path):
    def api(workflow):
        if workflow == "training":
            raise subprocess.TimeoutExpired("gh", 30)
        return [run(WED)]
    monkeypatch.setattr(schedule, "runs", api)
    assert schedule.main(THU) == 1
    assert "training_ready=false" in (tmp_path / "outputs").read_text()
    assert "Last successful update" in (tmp_path / "summary").read_text()

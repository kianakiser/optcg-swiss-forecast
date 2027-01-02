"""Rebuild the history that had passed readback before a UTC date."""

from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from optcg.features.availability import event_versions, history_at, last_receipt, record_readback, receipt_name
from optcg.features.store import prepare_frame


DAY = date(2027, 1, 4)


def match(event, day, a="A", b="B", label=1):
    return {"tournament_id": event, "phase": 1, "round": 1, "table": 1, "date": str(day),
            "leader_1": a, "leader_2": b, "label": label}


@pytest.fixture
def data():
    # Dec 31 was downloaded after Jan 4. The Jan 4 labels cannot enter their own inputs.
    known = [match("one", "2027-01-01"), match("two", "2027-01-02")]
    full = prepare_frame(known + [match("late", "2026-12-31", label=0),
                                  match("target", DAY), match("unknown", DAY, b="C")])
    full["source_fetched_at"] = "2027-01-05T05:00:00Z"
    receipt = {"schema": 1, "run_id": "example_12345678", "verified_at": "2027-01-03T23:59:59+00:00",
               "events": event_versions(prepare_frame(known)), "matches": 2}
    return full, receipt


def test_versions_ignore_repeated_downloads_but_reject_changed_results(data):
    frame, receipt = data
    versions = event_versions(frame)
    assert versions == event_versions(frame.iloc[::-1].assign(source_fetched_at="later", matchup_win_rate=0))
    history = history_at(frame, versions, receipt, DAY)
    values = history.features("A", "B")
    assert values["leader_1_matches"] == 2 and values["leader_1_win_rate"] == 1
    assert values["matchup_win_rate"] == 1
    assert frame.loc[frame.tournament_id == "target", "matchup_win_rate"].item() == pytest.approx(2/3)
    frame.loc[frame.tournament_id == "two", "label"] = 0
    assert history_at(frame, event_versions(frame), receipt, DAY) is None
    assert history_at(frame, versions, None, DAY) is None
    with pytest.raises(ValueError, match="too late"):
        history_at(frame, versions, receipt, DAY - timedelta(days=1))
    with pytest.raises(ValueError, match="count"):
        history_at(frame, versions, dict(receipt, matches=3), DAY)


def test_remote_receipt_uses_verification_time_even_when_job_crosses_midnight(data):
    frame, receipt = data
    files = {}

    def upload(path, dest, overwrite):
        assert not overwrite
        files[f"/{dest}/{Path(path).name}"] = Path(path).read_text()

    def download(path, local_path, overwrite):
        assert not overwrite
        Path(local_path).write_text(files[path])
        return local_path

    api = SimpleNamespace(upload=upload, download=download)
    written = record_readback(api, frame, "20261230T170000_88888888", "commit")
    assert last_receipt(api, files) == written
    assert set(written) == {"run_id", "schema", "source_commit", "events", "matches", "verified_at"}
    assert "leader_1" not in next(iter(files.values()))
    later = dict(receipt, verified_at="2027-01-04T00:00:00+00:00")
    files = {"Resources/" + receipt_name(item): json.dumps(item) for item in (later, receipt)}
    files["Resources/optcg_source_snapshot_20261230T170000_eeeeeeee.json"] = "invalid"
    assert last_receipt(api, files) == later
    assert last_receipt(api, files, DAY) == receipt
    assert last_receipt(api, files, DAY - timedelta(days=1)) is None
    files["Resources/" + receipt_name(later)] = json.dumps(receipt)
    with pytest.raises(ValueError, match="Invalid verification"):
        last_receipt(api, files)


@pytest.fixture
def monitor(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import check_history
    return check_history


def test_replay_uses_identical_matches_and_skips_unavailable_days(monitor, data):
    frame, receipt = data
    start = DAY - timedelta(days=6)
    lookup = lambda d: receipt if d == DAY else None
    lines = monitor.replay_week(frame, event_versions(frame), lookup, start)
    assert "Compared 1 of 5" in lines[0]
    assert "unknown Leaders: 1" in lines[1] and "2026-12-31" in lines[1]
    assert "Changed probabilities: 1." in lines[2]
    assert "0.000000" in lines[2] and "0.111111" in lines[2]
    missing = monitor.replay_week(frame, event_versions(frame), lambda d: None, start)
    assert "No scores" in missing[2]


def test_store_comparison_checks_latest_and_never_scores_early(monitor, data, monkeypatch):
    frame, receipt = data
    api = SimpleNamespace(list=lambda *a, **k: [])
    view = SimpleNamespace(query=SimpleNamespace(read=lambda **k: frame))
    project = SimpleNamespace(get_dataset_api=lambda: api, get_feature_store=lambda: SimpleNamespace(
        get_feature_view=lambda **k: view))
    latest = dict(receipt, matches=len(frame), events=event_versions(frame))
    monkeypatch.setattr(monitor, "last_receipt", lambda *args: latest)
    monkeypatch.setattr(monitor, "replay_week", lambda *args: pytest.fail("Scoring should be disabled"))
    now = datetime(2027, 1, 6, tzinfo=UTC)
    assert "36 hours" not in monitor.check(project, now, False)[0]
    assert "older than" in monitor.check(project, now, False)[1]
    latest["matches"] -= 1
    with pytest.raises(RuntimeError, match="differs"):
        monitor.check(project, now, False)

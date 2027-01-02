import csv
from copy import deepcopy
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from optcg.features import run
from optcg.features.discover import completed_records
from optcg.features.ingest_one import build_rows
from optcg.features.prepare import read_matches, write_features


LISTING_URL = "https://play.limitlesstcg.com/tournaments/completed?game=OP"
FIRST = "111111111111111111111111"
SECOND = "222222222222222222222222"
FETCHED = "2026-11-04T18:00:00+00:00"


def approval(event_id=FIRST):
    return {"id": event_id, "checked_on": "2026-11-04",
            "scope": "Completed individual Standard event",
            "event_url": f"https://play.limitlesstcg.com/tournament/{event_id}/details",
            "completion_url": "https://play.limitlesstcg.com/tournaments/completed?game=OP"}


def source(event_id=FIRST, label=1, tables=1):
    return {
        "details": {"id": event_id, "name": "Test event", "game": "OP", "players": 32,
                    "date": "2025-08-25T18:00:00Z", "phases": [{"phase": 1, "type": "SWISS"}]},
        "standings": [{"player": "p1", "name": "Unused name", "deck": {"id": "A"}},
                      {"player": "p2", "deck": {"id": "B"}}],
        "pairings": [{"phase": 1, "round": 1, "table": table, "player1": "p1", "player2": "p2",
                      "winner": "p1" if label else "p2", "unused": "not needed"}
                     for table in range(1, tables + 1)],
        "fetched_at": FETCHED, "requests": [],
    }


def matches(saved_source):
    return build_rows(saved_source["details"], saved_source["standings"],
                      saved_source["pairings"], confirmed_completed=True)[0]


def setup_run(tmp_path, monkeypatch, mode="backfill", publish=False):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    manifest = tmp_path / "approved.json"
    manifest.write_text(json.dumps([approval()]))
    monkeypatch.setattr(run, "APPROVED", manifest)
    data = tmp_path / "data"
    def candidates(*args):
        if mode != "daily":
            return [], []
        response = run.fetch(LISTING_URL)
        return [{"id": event_id, "completion_url": LISTING_URL}
                for event_id in completed_records(response.text)], [LISTING_URL]
    monkeypatch.setattr(run, "completed_candidates", candidates)
    monkeypatch.setattr(run, "assess_candidate", lambda candidate:
                        ("pending", {"id": candidate["id"], "reason": "Unclear format"}, None))
    args = ["run.py", "--mode", mode, "--data-dir", str(data)]
    if publish:
        args.append("--publish")
    monkeypatch.setattr("sys.argv", args)
    return data


def fake_project(monkeypatch, saved=None, resources=None):
    if saved is not None and not saved.empty and "source_fetched_at" not in saved:
        saved = saved.assign(source_fetched_at=FETCHED)
    groups = [] if saved is None else [SimpleNamespace(
        name=run.GROUP, version=run.GROUP_VERSION, read=lambda: pytest.fail("Listing summaries have no loaded features"))]
    group_lookups, group_reads = [], []
    uploads, published = [], []
    resources = {} if resources is None else resources.copy()
    downloads, listings = [], []

    def upload(path, destination, overwrite):
        uploads.append((path, destination, overwrite))
        remote = destination + "/" + Path(path).name
        assert remote not in resources and overwrite is False
        resources[remote] = json.loads(Path(path).read_text())
        return remote

    def list_files(path, offset, limit):
        listings.append((path, offset, limit))
        return list(resources)[offset:offset + limit]

    def download(path, local_path, overwrite):
        downloads.append(path)
        assert not Path(local_path).exists() and overwrite is False
        Path(local_path).write_text(json.dumps(resources[path]))
        return local_path

    def read_saved():
        group_reads.append(True)
        return saved

    def get_feature_group(name, version):
        assert saved is not None and (name, version) == (run.GROUP, run.GROUP_VERSION)
        group_lookups.append((name, version))
        return SimpleNamespace(read=read_saved)

    store = SimpleNamespace(get_feature_groups=lambda: groups, get_feature_group=get_feature_group,
                            group_lookups=group_lookups, group_reads=group_reads)
    project = SimpleNamespace(
        get_feature_store=lambda: store,
        get_dataset_api=lambda: SimpleNamespace(upload=upload, list=list_files, download=download,
                                                downloads=downloads, listings=listings),
    )
    monkeypatch.setattr(run, "connect", lambda: project)
    monkeypatch.setattr(run, "publish_frame", lambda actual_project, frame, name, version=1:
                        published.append((actual_project, frame.copy(), name)))
    return project, uploads, published


def test_replacing_an_event_keeps_other_events_and_repeating_does_not_duplicate():
    old = matches(source()) + matches(source(SECOND))
    replacement = matches(source(label=0))
    merged = run.merge_event(old, FIRST, replacement)
    assert len(merged) == 2
    assert next(row for row in merged if row["tournament_id"] == FIRST)["label"] == 0
    assert next(row for row in merged if row["tournament_id"] == SECOND)["label"] == 1
    assert run.merge_event(merged, FIRST, replacement) == merged


def test_an_event_cannot_silently_lose_previously_saved_matches():
    with pytest.raises(ValueError, match="lost previously stored"):
        run.merge_event(matches(source(tables=2)), FIRST, matches(source()))
    with pytest.raises(ValueError, match="lost previously stored"):
        run.merge_event([], FIRST, [])


@pytest.mark.parametrize("events", [[], [approval(), approval()],
                                    [{**approval(), "id": "not-an-id"}],
                                    [{**approval(), "completion_url": ""}]])
def test_invalid_approval_manifests_are_rejected(tmp_path, events):
    path = tmp_path / "approved.json"
    path.write_text(json.dumps(events))
    with pytest.raises(ValueError):
        run.approved_events(path)


def test_fetch_event_records_receipt_times_and_keeps_only_needed_player_fields(monkeypatch):
    payload = source()
    calls = []

    def fetch(url):
        calls.append(url)
        endpoint = url.rsplit("/", 1)[-1]
        return SimpleNamespace(json=lambda: deepcopy(payload[endpoint]),
                               headers={"ratelimit": '"default";r=45;t=120', "Other": "ignored"})

    monkeypatch.setattr(run, "fetch", fetch)
    monkeypatch.setattr(run, "utc_now", lambda: FETCHED)
    saved = run.fetch_event(FIRST)
    assert len(calls) == 3 and len(saved["requests"]) == 3
    assert saved["fetched_at"] == FETCHED
    assert all(item["fetched_at"] == FETCHED for item in saved["requests"])
    assert all(set(item["rate_limit"]) == {"ratelimit"} for item in saved["requests"])
    assert set(saved["standings"][0]) == {"player", "deck"}
    assert "unused" not in saved["pairings"][0]


def test_backfill_reuses_original_fetch_time_and_reruns_without_duplicate_rows(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch)
    cached = source()
    run.save_json(cached, data / "source_cache" / f"{FIRST}.json")
    monkeypatch.setattr(run, "fetch_event", lambda _: pytest.fail("Backfill should reuse this cache"))
    run.main()
    run.main()
    assert len(read_matches([data / "history.csv"])) == 1
    snapshots = list((data / "snapshots").glob("*.json"))
    assert len(snapshots) == 2
    assert any(json.loads(path.read_text())["events"].get(FIRST, {}).get("source", {}).get("fetched_at") == FETCHED
               for path in snapshots)
    with (data / "features" / "latest.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert rows[0]["source_fetched_at"] == FETCHED


def test_daily_fetches_missing_approved_event_and_queues_new_candidates(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch, mode="daily")
    run.save_json(source(), data / "source_cache" / f"{FIRST}.json")
    refreshed = {**source(label=0), "fetched_at": "2026-11-04T19:00:00+00:00"}
    calls = []

    def fetch_event(event_id):
        calls.append(event_id)
        return refreshed

    html = '<table class="completed-tournaments">' + "".join(
        f'<a href="/tournament/{event_id}/standings">Event</a>' for event_id in (FIRST, SECOND)) + '</table>'
    monkeypatch.setattr(run, "fetch_event", fetch_event)
    monkeypatch.setattr(run, "fetch", lambda _: SimpleNamespace(text=html, content=html.encode()))
    run.main()
    assert calls == [FIRST]
    assert read_matches([data / "history.csv"])[0]["label"] == 0
    assert json.loads((data / "pending_events.json").read_text())[0]["id"] == SECOND
    assert not (data / "source_cache" / f"{SECOND}.json").exists()
    snapshot = json.loads(next((data / "snapshots").glob("*.json")).read_text())
    assert snapshot["events"][FIRST]["source"]["fetched_at"] == refreshed["fetched_at"]


def test_daily_keeps_unreviewed_candidates_that_leave_the_latest_page(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch, mode="daily")
    run.save_json([{"id": SECOND, "url": "saved candidate", "reason": "Needs review"},
                   {"id": FIRST, "url": "now approved", "reason": "Already reviewed"}],
                  data / "pending_events.json")
    html = '<table class="completed-tournaments"></table>'
    monkeypatch.setattr(run, "fetch_event", lambda _: source())
    monkeypatch.setattr(run, "fetch", lambda _: SimpleNamespace(text=html, content=html.encode()))
    run.main()
    assert [item["id"] for item in json.loads((data / "pending_events.json").read_text())] == [SECOND]


@pytest.mark.parametrize("prefix", ["Resources/", "/Resources/"])
def test_fresh_daily_runner_restores_queue_and_uploads_unique_small_checkpoints(tmp_path, monkeypatch, prefix):
    data = setup_run(tmp_path, monkeypatch, mode="daily", publish=True)
    old_id = "3" * 24
    remote = prefix + "optcg_pending_events_20261103T180000_1234abcd.json"
    full = prefix + "optcg_source_snapshot_20261103T180000_1234abcd.json"
    queue = [{"id": event_id} for event_id in (old_id, FIRST, SECOND, SECOND)]
    project, uploads, _ = fake_project(monkeypatch, resources={remote: queue, full: {"pending_events": queue}})
    discovered = [SECOND] + [f"{index:024x}" for index in range(3, 102)]
    html = '<table class="completed-tournaments">' + "".join(
        f'<a href="/tournament/{event_id}/standings">Event</a>' for event_id in discovered) + '</table>'
    monkeypatch.setattr(run, "fetch_event", lambda _: source())
    monkeypatch.setattr(run, "fetch", lambda _: SimpleNamespace(text=html, content=html.encode()))
    run.main()
    pending_path = data / "pending_events.json"
    pending = json.loads(pending_path.read_text())
    assert {item["id"] for item in pending} == {old_id, *discovered}
    assert len(pending) == 101 and old_id not in discovered
    assert project.get_dataset_api().downloads == [remote]
    pending_path.unlink()  # The next runner has no local queue either.
    run.main()
    checkpoints = [path for path, _, _ in uploads if Path(path).name.startswith("optcg_pending_events_")]
    assert len(checkpoints) == len(set(checkpoints)) == 2
    assert all(destination == "Resources" and overwrite is False for _, destination, overwrite in uploads)
    recovered = json.loads(pending_path.read_text())
    assert {item["id"] for item in recovered} == {item["id"] for item in pending}
    assert sum(bool(item.get("requires_review")) for item in recovered) > sum(
        bool(item.get("requires_review")) for item in pending)


def test_daily_unions_remote_and_local_queue_and_removes_approved_ids(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch, mode="daily", publish=True)
    local_id, remote_id = "3" * 24, "4" * 24
    run.save_json([{"id": local_id}, {"id": FIRST}, {"id": SECOND}], data / "pending_events.json")
    fake_project(monkeypatch, resources={
        "Resources/optcg_pending_events_20261103T180000_1234abcd.json":
            [{"id": remote_id}, {"id": FIRST}, {"id": SECOND}],
    })
    html = f'<table class="completed-tournaments"><a href="/tournament/{SECOND}/details">Event</a></table>'
    monkeypatch.setattr(run, "fetch_event", lambda _: source())
    monkeypatch.setattr(run, "fetch", lambda _: SimpleNamespace(text=html, content=html.encode()))
    run.main()
    pending = json.loads((data / "pending_events.json").read_text())
    assert {item["id"] for item in pending} == {local_id, remote_id, SECOND}
    assert len(pending) == 3


@pytest.mark.parametrize("prefix", ["Resources/", "/Resources/"])
def test_remote_queue_restore_paginates_and_falls_back_past_backfill_snapshot(monkeypatch, prefix):
    old = prefix + "optcg_source_snapshot_20261102T180000_1234abcd.json"
    new = prefix + "optcg_source_snapshot_20261103T180000_1234abcd.json"
    resources = {f"Resources/unrelated_{index}.json": {} for index in range(1000)}
    resources.update({old: {"pending_events": [{"id": SECOND}]}, new: {"mode": "backfill"}})
    project, _, _ = fake_project(monkeypatch, resources=resources)
    dataset = project.get_dataset_api()
    assert run.restore_pending(dataset) == [{"id": SECOND}]
    assert dataset.downloads == [new, old]
    assert dataset.listings == [("Resources", 0, 1000), ("Resources", 1000, 1000)]


def test_first_daily_publish_without_a_remote_queue_starts_one(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch, mode="daily", publish=True)
    project, uploads, _ = fake_project(monkeypatch)
    html = '<table class="completed-tournaments"></table>'
    monkeypatch.setattr(run, "fetch_event", lambda _: source())
    monkeypatch.setattr(run, "fetch", lambda _: SimpleNamespace(text=html, content=html.encode()))
    run.main()
    assert json.loads((data / "pending_events.json").read_text()) == []
    assert project.get_feature_store().group_lookups == []
    assert project.get_dataset_api().downloads == []
    assert Path(uploads[0][0]).name.startswith("optcg_pending_events_")


@pytest.mark.parametrize("failure", ["listing", "download", "invalid_queue", "invalid_id", "invalid_listing"])
def test_failed_remote_queue_restore_preserves_local_queue(tmp_path, monkeypatch, failure):
    data = setup_run(tmp_path, monkeypatch, mode="daily", publish=True)
    pending_path = data / "pending_events.json"
    run.save_json([{"id": SECOND}], pending_path)
    original = pending_path.read_bytes()
    payload = {"id": SECOND} if failure == "invalid_queue" else [{"id": "invalid" if failure == "invalid_id" else FIRST}]
    project, uploads, _ = fake_project(monkeypatch, resources={
        "Resources/optcg_pending_events_20261103T180000_1234abcd.json": payload,
    })
    dataset = project.get_dataset_api()

    def fail(*args, **kwargs):
        raise RuntimeError("Remote access failed")

    if failure in ("listing", "download", "invalid_listing"):
        if failure == "invalid_listing":
            dataset.list = lambda *args, **kwargs: {"paths": []}
        else:
            setattr(dataset, "list" if failure == "listing" else "download", fail)
        monkeypatch.setattr(project, "get_dataset_api", lambda: dataset)
    html = '<table class="completed-tournaments"></table>'
    monkeypatch.setattr(run, "fetch_event", lambda _: source())
    monkeypatch.setattr(run, "fetch", lambda _: SimpleNamespace(text=html, content=html.encode()))
    with pytest.raises((RuntimeError, ValueError)):
        run.main()
    assert pending_path.read_bytes() == original
    assert uploads == []


def test_published_backfill_leaves_pending_queue_alone(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch, publish=True)
    pending_path = data / "pending_events.json"
    run.save_json([{"id": SECOND}], pending_path)
    original = pending_path.read_bytes()
    run.save_json(source(), data / "source_cache" / f"{FIRST}.json")
    project, uploads, _ = fake_project(monkeypatch)
    run.main()
    assert pending_path.read_bytes() == original
    assert project.get_dataset_api().listings == [("Resources", 0, 1000)]
    assert len(uploads) == 3 and Path(uploads[0][0]).name.startswith("optcg_source_snapshot_")
    assert Path(uploads[-1][0]).name.startswith("optcg_verified_")


def test_receipt_failure_explains_that_rows_already_passed_readback(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch, publish=True)
    run.save_json(source(), data / "source_cache" / f"{FIRST}.json")
    _, _, published = fake_project(monkeypatch)

    def unavailable(*args):
        assert len(published) == 1
        raise OSError("Unavailable")

    monkeypatch.setattr(run, "record_readback", unavailable)
    with pytest.raises(RuntimeError, match="Rows passed Hopsworks readback"):
        run.main()


@pytest.mark.parametrize("change", ["different_event", "naive_time"])
def test_invalid_cache_identity_or_timestamp_leaves_previous_history(tmp_path, monkeypatch, change):
    data = setup_run(tmp_path, monkeypatch)
    history = data / "history.csv"
    write_features(matches(source()), history)
    original = history.read_bytes()
    cached = source(SECOND) if change == "different_event" else {**source(), "fetched_at": "2026-11-04T18:00:00"}
    run.save_json(cached, data / "source_cache" / f"{FIRST}.json")
    with pytest.raises(ValueError):
        run.main()
    assert history.read_bytes() == original


def test_failed_refresh_preserves_history_and_previous_cache(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch, mode="daily")
    previous = source(tables=2)
    history, cache = data / "history.csv", data / "source_cache" / f"{FIRST}.json"
    write_features(matches(previous), history)
    run.save_json(previous, cache)
    old_history, old_cache = history.read_bytes(), cache.read_bytes()
    monkeypatch.setattr("sys.argv", [*sys.argv, "--refresh"])
    monkeypatch.setattr(run, "fetch_event", lambda _: source(tables=1))
    with pytest.raises(ValueError, match="lost previously stored"):
        run.main()
    assert history.read_bytes() == old_history and cache.read_bytes() == old_cache


def test_cloud_run_uploads_snapshot_and_uses_separate_draft_group(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch, publish=True)
    run.save_json(source(), data / "source_cache" / f"{FIRST}.json")
    project, uploads, published = fake_project(monkeypatch, pd.DataFrame())
    run.main()
    assert project.get_feature_store().group_lookups == [(run.GROUP, run.GROUP_VERSION)]
    assert project.get_feature_store().group_reads == [True]
    assert uploads[0][1:] == ("Resources", False)
    assert published[0][0] is project and published[0][2] == run.GROUP
    assert len(published[0][1]) == 1
    assert len(read_matches([data / "history.csv"])) == 1


@pytest.mark.parametrize("stage", ["get_feature_groups", "get_feature_group", "read"])
@pytest.mark.parametrize("status", [403, 404])
def test_remote_history_errors_preserve_local_history(tmp_path, monkeypatch, stage, status):
    data = setup_run(tmp_path, monkeypatch, publish=True)
    history = data / "history.csv"
    write_features(matches(source()), history)
    original = history.read_bytes()
    project, uploads, published = fake_project(monkeypatch, pd.DataFrame(matches(source())))
    store = project.get_feature_store()

    def fail(*args, **kwargs):
        raise run.requests.HTTPError(f"HTTP {status}")

    if stage == "read":
        monkeypatch.setattr(store, "get_feature_group", lambda **kwargs: SimpleNamespace(read=fail))
    else:
        monkeypatch.setattr(store, stage, fail)
    with pytest.raises(run.requests.HTTPError, match=str(status)):
        run.main()
    assert history.read_bytes() == original
    assert uploads == [] and published == []


def test_remote_unapproved_event_cannot_overwrite_local_history(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch, publish=True)
    history = data / "history.csv"
    write_features(matches(source()), history)
    original = history.read_bytes()
    fake_project(monkeypatch, pd.DataFrame(matches(source(SECOND))))
    with pytest.raises(ValueError, match="removed from the approved list"):
        run.main()
    assert history.read_bytes() == original
    assert not list(data.glob("restored_*.csv"))


def test_older_remote_copy_cannot_hide_matches_already_saved_locally(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch, publish=True)
    history = data / "history.csv"
    write_features(matches(source(tables=2)), history)
    original = history.read_bytes()
    monkeypatch.setattr("sys.argv", [*sys.argv, "--refresh"])
    monkeypatch.setattr(run, "fetch_event", lambda event_id: source(event_id, tables=1))
    fake_project(monkeypatch, pd.DataFrame(matches(source(tables=1))))
    with pytest.raises(ValueError, match="lost previously stored"):
        run.main()
    assert history.read_bytes() == original


def test_rate_limit_wait_uses_the_source_reset_and_small_sleep_chunks(monkeypatch):
    clock, calls, sleeps = [100.0], [], []
    headers = iter([{"ratelimit": '"default";r=0;t=12'}, {}])

    def get(url, timeout):
        calls.append(clock[0])
        return SimpleNamespace(headers=next(headers), raise_for_status=lambda: None)

    def sleep(seconds):
        sleeps.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(run, "next_request_at", 0)
    monkeypatch.setattr(run.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(run.time, "sleep", sleep)
    monkeypatch.setattr(run.requests, "get", get)
    run.fetch("https://example.invalid/first")
    run.fetch("https://example.invalid/second")
    assert calls == [100, 113]
    assert all(0 <= seconds <= 5 for seconds in sleeps)


def test_failed_json_write_preserves_previous_file(tmp_path):
    path = tmp_path / "state.json"
    run.save_json({"valid": True}, path)
    original = path.read_bytes()
    with pytest.raises(ValueError):
        run.save_json({"invalid": float("nan")}, path)
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


def test_automatic_admission_grows_history_and_reuses_it_on_the_next_job(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch)
    run.save_json(source(), data / 'source_cache' / f'{FIRST}.json')
    monkeypatch.setattr(run, 'completed_candidates', lambda *args:
                        ([{'id': SECOND, 'completion_url': 'completed/month'}], ['completed/month']))
    monkeypatch.setattr(run, 'assess_candidate', lambda item: ('approved', approval(SECOND), source(SECOND)['details']))
    calls = []
    def fetch_new(event_id, details=None):
        calls.append(event_id)
        return source(event_id)
    monkeypatch.setattr(run, 'fetch_event', fetch_new)
    run.main()
    assert len(read_matches([data / 'history.csv'])) == 2
    assert calls == [SECOND]
    run.main()
    assert calls == [SECOND]
    assert {item['id'] for item in json.loads((data / 'ingestion_state.json').read_text())['approved']} == {FIRST, SECOND}


def test_fresh_job_recovers_approved_state_and_history_without_refetching(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch, mode='daily', publish=True)
    frame = pd.DataFrame(matches(source()) + matches(source(SECOND)))
    state = {'approved': [approval(), approval(SECOND)], 'excluded': [], 'pending': []}
    project, uploads, published = fake_project(monkeypatch, frame, resources={
        'Resources/optcg_ingestion_state_20261130T120000_1234abcd.json': state,
    })
    monkeypatch.setattr(run, 'completed_candidates', lambda *args: ([], []))
    monkeypatch.setattr(run, 'fetch_event', lambda *args, **kwargs: pytest.fail('Stored events should not be downloaded again'))
    run.main()
    assert len(read_matches([data / 'history.csv'])) == 2
    assert len(published[0][1]) == 2
    recovered = json.loads((data / 'ingestion_state.json').read_text())['approved']
    assert {item['id'] for item in recovered} == {FIRST, SECOND}
    assert all(item['matches'] == 1 for item in recovered)


def test_failed_admission_or_publish_does_not_advance_local_history(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch, publish=True)
    run.save_json(source(), data / 'source_cache' / f'{FIRST}.json')
    write_features(matches(source()), data / 'history.csv')
    before = (data / 'history.csv').read_bytes()
    _, uploads, _ = fake_project(monkeypatch, pd.DataFrame(matches(source())))
    monkeypatch.setattr(run, 'publish_frame', lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError('write failed')))
    with pytest.raises(RuntimeError, match='write failed'):
        run.main()
    assert not any('optcg_verified_' in path for path, *_ in uploads)
    assert (data / 'history.csv').read_bytes() == before
    assert not (data / 'ingestion_state.json').exists()


def test_bad_new_event_stays_pending_while_a_valid_event_is_added(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch)
    run.save_json(source(), data / 'source_cache' / f'{FIRST}.json')
    third = '3' * 24
    monkeypatch.setattr(run, 'completed_candidates', lambda *args:
                        ([{'id': SECOND}, {'id': third}], []))
    monkeypatch.setattr(run, 'assess_candidate', lambda item:
                        ('approved', approval(item['id']), source(item['id'])['details']))
    calls = []
    def fetch_new(event_id, details=None):
        calls.append(event_id)
        value = source(event_id)
        if event_id == SECOND:
            value['pairings'][0]['table'] = None
        return value
    monkeypatch.setattr(run, 'fetch_event', fetch_new)
    run.main()
    assert {row['tournament_id'] for row in read_matches([data / 'history.csv'])} == {FIRST, third}
    pending = json.loads((data / 'pending_events.json').read_text())
    assert pending[0]['id'] == SECOND and pending[0]['requires_review']
    run.main()
    assert calls == [SECOND, third]


def test_approval_ahead_of_failed_publication_does_not_skip_missing_matches(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch, publish=True)
    state = {'approved': [approval(), {**approval(SECOND), 'matches': 2}], 'excluded': [], 'pending': []}
    # A failed insert left just one of the second event's two matches in storage.
    fake_project(monkeypatch, pd.DataFrame(matches(source()) + matches(source(SECOND))), resources={
        'Resources/optcg_ingestion_state_20261130T120000_1234abcd.json': state,
    })
    monkeypatch.setattr(run, 'fetch_event', lambda event_id: source(event_id, tables=2))
    run.main()
    assert len(read_matches([data / 'history.csv'])) == 3


def test_missing_receipt_time_does_not_invent_one_for_reused_history(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch)
    write_features(matches(source()), data / 'history.csv')
    with pytest.raises(ValueError, match='receipt times'):
        run.main()


def test_legacy_queue_cannot_undo_current_admission_decisions(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch, mode="daily", publish=True)
    excluded = "3" * 24
    undecided = "4" * 24
    review = {"id": SECOND, "requires_review": True, "policy_version": run.POLICY_VERSION}
    fake_project(monkeypatch, pd.DataFrame(matches(source())), resources={
        "Resources/optcg_ingestion_state_20261130T120000_1234abcd.json":
            {"approved": [approval()], "excluded": [{"id": excluded}], "pending": [review]},
        "Resources/optcg_pending_events_20261103T180000_1234abcd.json":
            [{"id": SECOND}, {"id": excluded}, {"id": undecided}],
    })
    monkeypatch.setattr(run, "completed_candidates", lambda *args: ([{"id": SECOND}], []))
    monkeypatch.setattr(run, "assess_candidate", lambda *args: pytest.fail("Existing review should be retained"))
    run.main()
    pending = json.loads((data / "pending_events.json").read_text())
    assert {item["id"]: item for item in pending} == {SECOND: review, undecided: {"id": undecided}}


@pytest.mark.parametrize("headers,wait,status", [
    ({"Retry-After": "3"}, 4, 200),
    ({"RateLimit": '"50-in-5min"; r=0; t=300'}, 301, 200),
    ({"Retry-After": "1"}, 2, 429),
    ({"Retry-After": "3600"}, None, 429),
    ({}, None, 429),
])
def test_throttled_fetch(monkeypatch, headers, wait, status):
    first, second = run.requests.Response(), run.requests.Response()
    first.status_code, second.status_code = 429, status
    first.headers.update(headers)
    replies = [first, second]
    sleeps = []
    monkeypatch.setattr(run, "next_request_at", 0)
    monkeypatch.setattr(run.requests, "get", lambda url, timeout: replies.pop(0))
    monkeypatch.setattr(run.time, "sleep", sleeps.append)
    if status == 200:
        assert run.fetch("https://example.invalid") is second
    else:
        with pytest.raises(run.requests.HTTPError):
            run.fetch("https://example.invalid")
    assert sleeps == ([] if wait is None else [wait])
    assert len(replies) == int(wait is None)


def test_daily_queue_keeps_old_deferred_events_only():
    old = {"id": FIRST, "date": "2025-08-01", "completion_url": LISTING_URL,
           "reason": "Waiting for next bounded ingestion run"}
    pending = {FIRST: old, SECOND: dict(old, id=SECOND, requires_review=True)}
    assert run.ordered_candidates([], pending, "daily") == [old]
    assert run.ordered_candidates([], pending, "backfill") == []
    fresh = dict(old, players=45)
    assert run.ordered_candidates([fresh], pending, "daily") == [fresh]


def test_backfill_refresh_replaces_a_cached_result(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch)
    run.save_json(source(label=1), data / "source_cache" / f"{FIRST}.json")
    run.main()
    monkeypatch.setattr("sys.argv", [*sys.argv, "--refresh"])
    monkeypatch.setattr(run, "fetch_event", lambda event_id: source(event_id, label=0))
    run.main()
    assert [row["label"] for row in read_matches([data / "history.csv"])] == [0]


@pytest.mark.parametrize("mode,start", [("daily", "2025-12-01"), ("backfill", "2024-09-01")])
def test_snapshot_records_actual_search_window_across_new_year(tmp_path, monkeypatch, mode, start):
    data = setup_run(tmp_path, monkeypatch, mode=mode)
    monkeypatch.setattr("sys.argv", [*sys.argv, "--end-date", "2026-01-02"])
    monkeypatch.setattr(run, "fetch_event", lambda event_id: source(event_id))
    calls = []

    def discover(fetch, first, last):
        calls.append((str(first), str(last)))
        return [], []

    monkeypatch.setattr(run, "completed_candidates", discover)
    run.main()
    snapshot = json.loads(next((data / "snapshots").glob("*.json")).read_text())
    assert calls == [(start, "2026-01-02")]
    assert snapshot["discovery"] == {"pages": [], "start": start, "end": "2026-01-02"}


def test_only_known_small_events_skip_the_detail_check(tmp_path, monkeypatch):
    data = setup_run(tmp_path, monkeypatch, mode="daily")
    monkeypatch.setattr(run, "fetch_event", lambda event_id: source(event_id))
    small = {"id": SECOND, "players": "31", "completion_url": LISTING_URL}
    unknown = {**small, "id": "3" * 24, "players": "unknown"}
    monkeypatch.setattr(run, "completed_candidates", lambda *args: ([small, unknown], []))
    run.main()
    state = json.loads((data / "ingestion_state.json").read_text())
    assert [entry["id"] for entry in state["excluded"]] == [SECOND]
    assert [entry["id"] for entry in state["pending"]] == [unknown["id"]]


def test_recovery_cannot_shrink_a_checkpoint_after_a_partial_write(tmp_path, monkeypatch):
    setup_run(tmp_path, monkeypatch, publish=True)
    state = {"approved": [approval(), {**approval(SECOND), "matches": 3}], "excluded": [], "pending": []}
    _, uploads, published = fake_project(monkeypatch, pd.DataFrame(matches(source()) + matches(source(SECOND))),
                                         resources={"Resources/optcg_ingestion_state_20261130T120000_1234abcd.json": state})
    monkeypatch.setattr(run, "fetch_event", lambda event_id: source(event_id, tables=2))
    with pytest.raises(ValueError, match="lost previously stored"):
        run.main()
    assert not uploads and not published


@pytest.mark.parametrize("first", [run.requests.Timeout(), run.requests.ConnectionError(), 502, 503, 504])
def test_retry_temporary_source_error_once(monkeypatch, first):
    from unittest.mock import Mock

    response = run.requests.Response()
    response.status_code = 200
    if isinstance(first, int):
        code, first = first, run.requests.Response()
        first.status_code = code
    get, sleep = Mock(side_effect=[first, response]), Mock()
    monkeypatch.setattr(run.requests, "get", get)
    monkeypatch.setattr(run.time, "sleep", sleep)
    assert run.get_with_retry("https://example.invalid") is response
    sleep.assert_called_once_with(5)
    assert get.call_count == 2


def test_retry_does_not_loop_or_ignore_server_wait(monkeypatch):
    from unittest.mock import Mock

    sleep = Mock()
    monkeypatch.setattr(run.time, "sleep", sleep)
    for status in (400, 401, 403, 404, 503):
        response = run.requests.Response()
        response.status_code = status
        if status == 503:
            response.headers["Retry-After"] = "900"
        get = Mock(return_value=response)
        monkeypatch.setattr(run.requests, "get", get)
        assert run.get_with_retry("https://example.invalid") is response
        assert get.call_count == 1
    sleep.assert_not_called()
    for error, calls in [(run.requests.Timeout(), 2), (run.requests.exceptions.SSLError(), 1)]:
        get = Mock(side_effect=error)
        monkeypatch.setattr(run.requests, "get", get)
        with pytest.raises(type(error)):
            run.get_with_retry("https://example.invalid")
        assert get.call_count == calls


def test_daily_summary_counts_only_actual_retries(tmp_path, monkeypatch):
    setup_run(tmp_path, monkeypatch, mode="daily", publish=True)
    pending = [{"id": "3"*24}, {"id": "4"*24, "requires_review": True}]
    fake_project(monkeypatch, pd.DataFrame(matches(source())), resources={
        "Resources/optcg_pending_events_20261103T180000_1234abcd.json": pending,
    })
    candidates = [{"id": "5"*24, "completion_url": LISTING_URL}, {"id": "6"*24, "completion_url": LISTING_URL}]
    monkeypatch.setattr(run, "completed_candidates", lambda *args: (candidates, []))
    monkeypatch.setattr("sys.argv", [*sys.argv, "--max-new-events", "1"])
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    run.main()
    assert "1 queued for the next daily run, 2 flagged for review, 1 older" in summary.read_text()

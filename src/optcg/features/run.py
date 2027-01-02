"""Collect eligible completed tournaments, calculate features and optionally store them.

Clear Standard-format cases enter by a recorded rule. Ambiguous cases stay pending.
Previously saved events are reused unless --refresh is explicitly requested.
"""

import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import uuid4

import requests

from optcg.features.discover import completed_candidates
from optcg.features.availability import record_readback
from optcg.features.admission import decide
from optcg.features.ingest_one import API, EARLIEST_DATE, MIN_PLAYERS, build_rows
from optcg.features.prepare import read_matches, write_features
from optcg.features.store import KEYS, connect, prepare_frame, publish_frame


APPROVED = Path("config/approved_events.json")
GROUP = "match_features"
GROUP_VERSION = 1
LEGACY_GROUP = "match_features_draft"
POLICY_VERSION = 2
next_request_at = 0.0


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def save_json(value: dict | list, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, indent=2, allow_nan=False)
            stream.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def approved_events(path: Path) -> list[dict]:
    events = json.loads(path.read_text())
    if not isinstance(events, list) or not events:
        raise ValueError("The approved-event list must be nonempty")
    ids = [event["id"] for event in events]
    if len(ids) != len(set(ids)) or any(not re.fullmatch(r"[0-9a-f]{24}", event) for event in ids):
        raise ValueError("Invalid or repeated approved tournament ID")
    for event in events:
        for field in ("checked_on", "scope", "event_url", "completion_url"):
            if not event.get(field):
                raise ValueError(f"Missing eligibility evidence: {field}")
    return events


def fetch(url: str) -> requests.Response:
    global next_request_at
    if time.monotonic() < next_request_at:
        print("Waiting for the source's reported rate-limit reset", flush=True)
    while time.monotonic() < next_request_at:
        time.sleep(max(0, min(5, next_request_at - time.monotonic())))
    response = get_with_retry(url)
    response.raise_for_status()
    rate = response.headers.get("ratelimit", "")
    remaining = re.search(r"(?:^|;)\s*r=(\d+)", rate)
    reset = re.search(r"(?:^|;)\s*t=(\d+)", rate)
    if remaining and remaining[1] == "0":
        if not reset:
            raise RuntimeError("API rate limit exhausted; no reset time supplied. Retry later.")
        next_request_at = time.monotonic() + int(reset[1]) + 1
    return response


def fetch_event(event_id: str, details: dict | None = None) -> dict:
    answers, requests_log = ({}, []) if details is None else ({"details": details}, [])
    for endpoint in (("details", "standings", "pairings") if details is None else ("standings", "pairings")):
        url = f"{API}/{event_id}/{endpoint}"
        response = fetch(url)
        answers[endpoint] = response.json()
        requests_log.append({
            "url": url, "fetched_at": utc_now(),
            "rate_limit": {key: value for key, value in response.headers.items() if "ratelimit" in key.lower()},
        })
    if answers["details"]["id"] != event_id:
        raise ValueError("API returned a different tournament")
    # Retain only source fields needed to join players to their Leaders.
    answers["standings"] = [{"player": row.get("player"), "deck": {"id": (row.get("deck") or {}).get("id")}}
                             for row in answers["standings"]]
    answers["pairings"] = [{key: row.get(key) for key in ("phase", "round", "table", "player1", "player2", "winner")}
                            for row in answers["pairings"]]
    return {**answers, "requests": requests_log, "fetched_at": utc_now()}


def merge_event(history: list[dict], event_id: str, rows: list[dict], expected: int = 0) -> list[dict]:
    old = {tuple(row[key] for key in KEYS) for row in history if row["tournament_id"] == event_id}
    new = {tuple(row[key] for key in KEYS) for row in rows}
    if not rows or old - new or len(new) < expected:
        raise ValueError("An event lost previously stored matches; review the source before replacing it")
    return [row for row in history if row["tournament_id"] != event_id] + rows


def pending_events(value):
    if not isinstance(value, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("id"), str)
        or not re.fullmatch(r"[0-9a-f]{24}", item["id"]) for item in value
    ):
        raise ValueError("Pending events must be a list of records with valid tournament IDs")
    return value


def resource_paths(dataset):
    """Read all pages so recent checkpoints are included even in large projects."""
    files, offset = [], 0
    while True:
        page = dataset.list("Resources", offset=offset, limit=1000)
        if not isinstance(page, list) or any(not isinstance(path, str) for path in page):
            raise ValueError("Resources listing must be a list of paths")
        files.extend(page)
        if len(page) < 1000:
            break
        offset += len(page)
    return files


def restore_pending(dataset):
    files = resource_paths(dataset)
    checkpoints = sorted(path for path in files if re.fullmatch(
        r"/?Resources/optcg_pending_events_\d{8}T\d{6}_[0-9a-f]{8}\.json", path))
    snapshots = sorted(path for path in files if re.fullmatch(
        r"/?Resources/optcg_source_snapshot_\d{8}T\d{6}_[0-9a-f]{8}\.json", path))
    with TemporaryDirectory() as directory:
        for remote in reversed(checkpoints[-1:] or snapshots):
            downloaded = dataset.download(remote, local_path=str(Path(directory) / Path(remote).name), overwrite=False)
            value = json.loads(Path(downloaded).read_text())
            if not checkpoints:
                if not isinstance(value, dict):
                    raise ValueError("Source snapshot must be a record")
                if "pending_events" not in value:
                    continue
                value = value["pending_events"]
            return pending_events(value)
    return []


def restore_state(dataset):
    files = resource_paths(dataset)
    states = sorted(path for path in files if re.fullmatch(
        r"/?Resources/optcg_ingestion_state_\d{8}T\d{6}_[0-9a-f]{8}\.json", path))
    if not states:
        return {"approved": [], "excluded": [], "pending": []}
    with TemporaryDirectory() as directory:
        local = dataset.download(states[-1], local_path=str(Path(directory) / "state.json"), overwrite=False)
        value = json.loads(Path(local).read_text())
    return validate_state(value)


def validate_state(value):
    if not isinstance(value, dict):
        raise ValueError("Ingestion state must be a record")
    for field in ("approved", "excluded", "pending"):
        pending_events(value[field])
    approved_ids = {item["id"] for item in value["approved"]}
    if approved_ids & {item["id"] for item in value["excluded"]}:
        raise ValueError("An event cannot be both approved and excluded")
    return value


def discovery_start(mode: str, start: date, end: date) -> date:
    """Daily runs revisit the previous and current calendar month for late results."""
    if mode == "daily":
        previous_month = end.replace(day=1) - timedelta(days=1)
        return previous_month.replace(day=1)
    return start


def assess_candidate(candidate: dict) -> tuple[str, dict, dict | None]:
    event_id = candidate["id"]
    response = fetch(f"{API}/{event_id}/details")
    details = response.json()
    if details.get("id") != event_id:
        raise ValueError("API returned a different candidate")
    event_url = f"https://play.limitlesstcg.com/tournament/{event_id}/details"
    page = fetch(event_url)
    status, reason = decide(details, page.text)
    record = {"id": event_id, "reason": reason, "checked_on": utc_now(),
              "scope": reason, "event_url": event_url,
              "completion_url": candidate["completion_url"],
              "completion_sha256": candidate.get("completion_sha256"),
              "page_sha256": hashlib.sha256(page.content).hexdigest()}
    return status, record, details


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("backfill", "daily"), required=True)
    parser.add_argument("--publish", action="store_true", help="Restore history from and write verified output to Hopsworks")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--start-date", type=date.fromisoformat, default=EARLIEST_DATE)
    parser.add_argument("--end-date", type=date.fromisoformat, default=date.today())
    parser.add_argument("--max-new-events", type=int, default=10,
                        help="Bound newly assessed events per run; repeat to resume the backlog")
    parser.add_argument("--refresh", action="store_true", help="Explicitly refetch saved events to check source corrections")
    args = parser.parse_args()
    if args.start_date > args.end_date or args.max_new_events < 1:
        parser.error("Use an ordered date range and a positive new-event limit")
    data = args.data_dir
    # Start with the manually checked events. Saved approvals extend this list.
    events = approved_events(APPROVED)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid4().hex[:8]
    snapshot = {"run_id": run_id, "started_at": utc_now(), "mode": args.mode, "events": {}}
    history_path = data / "history.csv"
    project = connect() if args.publish else None
    history = read_matches([history_path]) if history_path.exists() else []
    state_path = data / "ingestion_state.json"
    state = validate_state(json.loads(state_path.read_text())) if state_path.exists() else {"approved": [], "excluded": [], "pending": []}
    fetched_at = {}
    if project is not None:
        remote = restore_state(project.get_dataset_api())
        for field in ("approved", "excluded", "pending"):
            state[field] = list({item["id"]: item for item in remote[field] + state[field]}.values())
    events = list({item["id"]: item for item in events + state["approved"]}.values())
    ids = {event["id"] for event in events}
    for cached in (data / "source_cache").glob("*.json"):
        value = json.loads(cached.read_text())
        if value["details"]["id"] != cached.stem:
            raise ValueError("Cached source belongs to a different tournament")
        if datetime.fromisoformat(value["fetched_at"]).utcoffset() is None:
            raise ValueError("Source fetch time must include a timezone")
        fetched_at[cached.stem] = value["fetched_at"]

    if project is not None:
        store = project.get_feature_store()
        groups = {(group.name, group.version) for group in store.get_feature_groups()
                  if (group.name, group.version) in ((LEGACY_GROUP, 1), (GROUP, GROUP_VERSION))}
        # Restore legacy first; the current group takes precedence on matching keys.
        for name, version in sorted(groups, key=lambda item: item[0] == GROUP):
            saved = store.get_feature_group(name=name, version=version).read()
            if "source_fetched_at" in saved:
                fetched_at.update(dict(zip(saved["tournament_id"], saved["source_fetched_at"])))
            if not saved.empty:
                restored_path = data / f"restored_{run_id}.csv"
                try:
                    write_features(saved.to_dict("records"), restored_path)
                    restored = read_matches([restored_path])
                    combined = {tuple(row[key] for key in KEYS): row for row in history}
                    combined.update({tuple(row[key] for key in KEYS): row for row in restored})
                    history = list(combined.values())
                finally:
                    restored_path.unlink(missing_ok=True)
    if {row["tournament_id"] for row in history} - ids:
        raise ValueError("Stored history includes an event removed from the approved list; review before proceeding")

    processed = Counter(row["tournament_id"] for row in history)
    previous_count = len(history)
    for event in events:
        event_id = event["id"]
        if (event_id in processed and processed[event_id] == event.get("matches", processed[event_id])
                and not args.refresh):
            continue
        cached_path = data / "source_cache" / f"{event_id}.json"
        if args.mode == "backfill" and not args.refresh and cached_path.exists():
            source = json.loads(cached_path.read_text())
        else:
            source = fetch_event(event_id)
        if source["details"]["id"] != event_id:
            raise ValueError("Cached source belongs to a different tournament")
        if datetime.fromisoformat(source["fetched_at"]).utcoffset() is None:
            raise ValueError("Source fetch time must include a timezone")
        rows, skipped = build_rows(source["details"], source["standings"], source["pairings"], confirmed_completed=True)
        history = merge_event(history, event_id, rows, expected=event.get("matches", 0))
        fetched_at[event_id] = source["fetched_at"]
        save_json(source, cached_path)
        snapshot["events"][event_id] = {"eligibility": event, "source": source, "kept": len(rows), "skipped": dict(skipped)}
        print(f"{event_id}: {len(rows)} matches; excluded {dict(skipped)}", flush=True)

    start = discovery_start(args.mode, args.start_date, args.end_date)
    candidates, pages = completed_candidates(fetch, start, args.end_date)
    pending_path = data / "pending_events.json"
    previous = restore_pending(project.get_dataset_api()) if project is not None and args.mode == "daily" else []
    if pending_path.exists():
        previous += pending_events(json.loads(pending_path.read_text()))
    excluded = {item["id"]: item for item in state["excluded"] if item["id"] not in ids}
    # A compatibility queue must never erase a newer review or resurrect an exclusion.
    pending = {item["id"]: item for item in previous + state["pending"]
               if item["id"] not in ids and item["id"] not in excluded}
    count = 0
    for candidate in ordered_candidates(candidates, pending, args.mode):
        event_id = candidate["id"]
        if event_id in ids or event_id in excluded:
            continue
        if (pending.get(event_id, {}).get("requires_review")
                and pending[event_id].get("policy_version", 1) >= POLICY_VERSION and not args.refresh):
            continue
        # A missing or malformed count needs the API details before we can decide.
        players = str(candidate.get("players", ""))
        if players.isascii() and players.isdecimal() and int(players) < MIN_PLAYERS:
            excluded[event_id] = {"id": event_id, "reason": f"Fewer than {MIN_PLAYERS} players",
                                  "completion_url": candidate["completion_url"]}
            pending.pop(event_id, None)
            continue
        if count >= args.max_new_events:
            pending[event_id] = {**candidate, "reason": "Waiting for next bounded ingestion run"}
            continue
        count += 1
        status, record, details = assess_candidate(candidate)
        record["policy_version"] = POLICY_VERSION
        if status == "excluded":
            excluded[event_id] = record
            pending.pop(event_id, None)
        elif status == "pending":
            pending[event_id] = {**record, "requires_review": True}
        else:
            source = fetch_event(event_id, details=details)
            try:
                rows, skipped = build_rows(source["details"], source["standings"], source["pairings"], confirmed_completed=True)
            except ValueError as error:
                pending[event_id] = {**record, "requires_review": True, "reason": str(error)}
                snapshot["events"][event_id] = {"eligibility": record, "source": source, "validation_error": str(error)}
                continue
            if not rows:
                pending[event_id] = {**record, "requires_review": True, "reason": "No usable decided matches; review source"}
                continue
            history = merge_event(history, event_id, rows)
            save_json(source, data / "source_cache" / f"{event_id}.json")
            fetched_at[event_id] = source["fetched_at"]
            events.append(record)
            ids.add(event_id)
            pending.pop(event_id, None)
            snapshot["events"][event_id] = {"eligibility": record, "source": source, "kept": len(rows), "skipped": dict(skipped)}
            print(f"Admitted {event_id}: {len(rows)} matches", flush=True)
    pending = list(pending.values())
    counts = Counter(row["tournament_id"] for row in history)
    for event in events:
        event["matches"] = counts[event["id"]]
    state = {"approved": events, "excluded": list(excluded.values()), "pending": pending}
    snapshot["discovery"] = {"pages": pages, "start": str(start), "end": str(args.end_date)}
    snapshot["pending_events"] = pending
    review_count = sum(bool(item.get("requires_review")) for item in pending)
    deferred = sum(waiting_for_batch(item) for item in pending)
    queue = (f"Pending tournaments: {deferred} queued for the next daily run, "
             f"{review_count} flagged for review, {len(pending) - deferred - review_count} "
             "older records without an automatic retry.")
    print(queue, flush=True)

    frame = prepare_frame(history)
    frame["source_fetched_at"] = frame["tournament_id"].map(fetched_at)
    if frame["source_fetched_at"].isna().any():
        raise ValueError("History is missing source receipt times; recover its source snapshot first")
    snapshot["finished_at"] = utc_now()
    snapshot["rows"] = len(frame)
    snapshot_path = data / "snapshots" / f"optcg_source_snapshot_{run_id}.json"
    save_json(snapshot, snapshot_path)
    if project is not None:
        # Unique filenames preserve old source versions without delete permission.
        if args.mode == "daily":
            checkpoint = data / "snapshots" / f"optcg_pending_events_{run_id}.json"
            save_json(pending, checkpoint)
            project.get_dataset_api().upload(str(checkpoint), "Resources", overwrite=False)
        remote = project.get_dataset_api().upload(str(snapshot_path), "Resources", overwrite=False)
        print(f"Source snapshot saved to {remote}", flush=True)
        # Approval is independent of publication success: rows are considered
        # processed only when recovered from the verified feature table.
        checkpoint = data / "snapshots" / f"optcg_ingestion_state_{run_id}.json"
        save_json(state, checkpoint)
        project.get_dataset_api().upload(str(checkpoint), "Resources", overwrite=False)
        publish_frame(project, frame, GROUP, version=GROUP_VERSION)
        try:
            receipt = record_readback(project.get_dataset_api(), frame, run_id, os.getenv("GITHUB_SHA"))
        except Exception as error:
            raise RuntimeError("Rows passed Hopsworks readback but saving the verification receipt failed. "
                               "Check Resources before retrying. A retry will have its own time.") from error
        print(f"Verified history at {receipt['verified_at']}. Match count change {len(frame) - previous_count:+d}.")
    save_json(state, state_path)
    save_json(pending, pending_path)
    write_features(history, history_path)
    write_features(frame.to_dict("records"), data / "features" / "latest.csv")
    print(f"Saved {len(frame)} feature rows. Historical publication times remain unverified.", flush=True)
    if project is not None and os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            print(f"### Hopsworks verified · {len(frame):,} matches in {len(counts):,} tournaments\n"
                  f"- Verified readback (UTC): {receipt['verified_at']}\n"
                  f"- Net change since loading history: {len(frame) - previous_count:+d} matches\n"
                  f"- Completed listings: {len(pages)} pages, {len(candidates)} distinct events\n"
                  f"- Latest match date: {max(frame['date'])}\n"
                  f"- Newly assessed tournaments: {count} of {args.max_new_events} allowed\n"
                  f"- {queue}", file=summary)


def get_with_retry(url: str) -> requests.Response:
    """Retry one temporary source failure. Never repeat a write."""
    try:
        response = requests.get(url, timeout=30)
    except requests.exceptions.SSLError:
        raise
    except (requests.Timeout, requests.ConnectionError):
        wait = 5
    else:
        status = getattr(response, "status_code", None)
        if status not in (429, 502, 503, 504):
            return response
        delay = response.headers.get("Retry-After")
        if delay is None and status == 429:
            reset = re.search(r"(?:^|;)\s*t=(\d+)", response.headers.get("ratelimit", ""))
            delay = reset[1] if reset else ""
        if delay is None:
            wait = 5
        elif re.fullmatch(r"[0-9]{1,3}", delay) and int(delay) <= 300:
            wait = int(delay) + 1
        else:
            return response
    print(f"Temporary source error. Retrying this download once in {wait} seconds.", flush=True)
    time.sleep(wait)
    return requests.get(url, timeout=30)


def waiting_for_batch(event):
    return (event.get("reason") == "Waiting for next bounded ingestion run"
            and not event.get("requires_review") and bool(event.get("completion_url")))


def ordered_candidates(candidates, pending, mode):
    """Carry deferred events past the daily search window. Fresh listings take precedence."""
    queued = {}
    if mode == "daily":
        queued = {key: event for key, event in pending.items() if waiting_for_batch(event)}
    queued.update({event["id"]: event for event in candidates})
    return sorted(queued.values(), key=lambda item: (item.get("date", ""), item["id"]))


if __name__ == "__main__":
    main()

"""Evidence of a successful feature-store readback, separate from the match date."""

from datetime import UTC, date, datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from optcg.features.compute import build_history


# Use the raw match results. A new download time or a recalculated win rate
# does not make a different version of the tournament.
def event_versions(frame):
    fields = ["tournament_id", "phase", "round", "table", "date", "leader_1", "leader_2", "label"]
    games = {}
    for event, phase, rnd, table, day, a, b, outcome in frame[fields].itertuples(index=False, name=None):
        games.setdefault(event, []).append([int(phase), int(rnd), int(table), day, a, b, int(outcome)])
    return {event: sha256(json.dumps(sorted(rows), separators=(",", ":")).encode()).hexdigest()
            for event, rows in games.items()}


def receipt_name(receipt):
    stamp = datetime.fromisoformat(receipt["verified_at"])
    if stamp.utcoffset() != UTC.utcoffset(None) or receipt["schema"] != 1:
        raise ValueError("Expected a version 1 receipt with a UTC timestamp")
    return f"optcg_verified_{stamp:%Y%m%dT%H%M%S%f}_{receipt['run_id'][-8:]}.json"


def record_readback(dataset, frame, run_id, commit):
    """Call only after publish_frame has compared all saved keys and values."""
    receipt = {"schema": 1, "run_id": run_id, "source_commit": commit,
               "verified_at": datetime.now(UTC).isoformat(), "matches": len(frame),
               "events": event_versions(frame)}
    with TemporaryDirectory() as folder:
        path = Path(folder) / receipt_name(receipt)
        path.write_text(json.dumps(receipt, sort_keys=True))
        dataset.upload(str(path), "Resources", overwrite=False)
    return receipt


def last_receipt(dataset, paths, before: date | None = None):
    """Choose by verification time, never by the time the download job started."""
    pattern = r"/?Resources/optcg_verified_(\d{8})T\d{12}_[a-f0-9]{8}\.json"
    choices = []
    for path in paths:
        match = re.fullmatch(pattern, path)
        if match and (before is None or match[1] < before.strftime("%Y%m%d")):
            choices.append(path)
    if not choices:
        return None
    remote = max(choices, key=lambda p: Path(p).name)
    with TemporaryDirectory() as folder:
        local = dataset.download(remote, local_path=str(Path(folder) / "receipt.json"), overwrite=False)
        receipt = json.loads(Path(local).read_text())
    if (receipt_name(receipt) != Path(remote).name or not receipt["events"]
            or not isinstance(receipt["events"], dict)):
        raise ValueError("Invalid verification receipt")
    return receipt


def history_at(frame, versions, receipt, day):
    """Rebuild from the exact event versions last verified before midnight UTC."""
    if not receipt:
        return None
    if datetime.fromisoformat(receipt["verified_at"]).astimezone(UTC).date() >= day:
        raise ValueError("Receipt is too late for this forecast day")
    recorded = receipt["events"]
    if any(versions.get(event) != digest for event, digest in recorded.items()):
        # Today's copy has a correction or a missing event. Do not guess older outcomes.
        return None
    rows = frame.loc[frame.tournament_id.isin(recorded), ["date", "leader_1", "leader_2", "label"]]
    if len(rows) != receipt["matches"]:
        raise ValueError("Verified match count differs from the reconstructed event versions")
    return build_history(rows.to_dict("records"), day)

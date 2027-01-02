"""Count POST /predict requests on the two public service URLs over the last day."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
import json
from math import ceil
import os
import re
import subprocess


# Match the production URLs only. Cloud Run adds a tag before the name for previews.
FILTER = (
    'resource.type="cloud_run_revision" AND log_id("run.googleapis.com/requests") '
    'AND resource.labels.service_name="optcg-leader-matchup" AND httpRequest.requestMethod="POST" '
    'AND httpRequest.requestUrl=~"^https://optcg-leader-matchup-'
    '(508975903855[.]europe-west6|hpzrdgzchq-oa[.]a)[.]run[.]app/predict([?].*)?$"'
)
MAX_REQUESTS = 10_000
LOG_VIEW = "projects/optcg-mlops-hs26/locations/global/buckets/_Default/views/optcg-requests"


def read_requests(start, end):
    query = f'{FILTER} AND timestamp >= "{start}" AND timestamp < "{end}"'
    command = [
        "gcloud", "logging", "read", query, "--quiet", "--project=optcg-mlops-hs26",
        f"--resource-names={LOG_VIEW}", f"--limit={MAX_REQUESTS + 1}",
        "--format=json(resource.labels.revision_name,httpRequest.status,httpRequest.latency)",
    ]
    result = subprocess.run(command, capture_output=True, check=True, text=True, timeout=120)
    rows = json.loads(result.stdout)
    if not isinstance(rows, list) or len(rows) > MAX_REQUESTS:
        raise ValueError("Unexpected or incomplete log response")
    return rows


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        revision = row["resource"]["labels"].get("revision_name") or "unassigned"
        if not re.fullmatch(r"[a-z0-9-]{1,63}", revision):
            raise ValueError("Invalid revision")
        request = row["httpRequest"]
        if type(request["status"]) is not int or not 100 <= request["status"] < 600:
            raise ValueError("Invalid HTTP status")
        groups[revision].append(request)
    if not groups:
        return "No prediction requests found in the available logs. Check service health separately.", 0

    lines = ["| Cloud Run revision | Requests | 4xx | 5xx | Timed | p95 |",
             "|---|---:|---:|---:|---:|---:|"]
    failures = 0
    for revision, requests in sorted(groups.items()):
        client = sum(400 <= r["status"] < 500 for r in requests)
        server = sum(r["status"] >= 500 for r in requests)
        failures += server
        # A failed request may have no latency. Count it and show timing coverage.
        times = []
        for request in requests:
            if "latency" in request:
                if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?s", request["latency"]):
                    raise ValueError("Invalid Cloud Run latency")
                times.append(float(request["latency"][:-1]) * 1000)
        p95 = f"{sorted(times)[ceil(len(times) * 0.95) - 1]:.1f} ms" if times else "—"
        lines.append(f"| {revision} | {len(requests)} | {client} | {server} | {len(times)} | {p95} |")
    lines.append("\nIncludes automated checks on the public page. Preview requests are excluded. "
                 "p95 is the time within which at least 95% of timed requests finished.")
    return "\n".join(lines), failures


def main():
    now = datetime.now(UTC).replace(microsecond=0)
    start, end = ((now - timedelta(days=d)).strftime("%Y-%m-%dT%H:%M:%SZ") for d in (1, 0))
    title = f"### Public prediction requests\n\n{start} to {end}\n\n"
    try:
        message, failures = summarize(read_requests(start, end))
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError):
        # Never expose log entries, command output or credentials in public jobs.
        message = ("Request counts unavailable. Check Cloud Logging access, query response "
                   "and the 10,000-request reporting limit.")
        print(f"::error::{message}")
        status = 1
    else:
        if failures:
            print("::warning::The /predict endpoint returned HTTP 5xx. Check the summary and Cloud Run.")
        print(title + message)
        status = 0
    if path := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as output:
            print(title + message + "\n", file=output)
    return status


if __name__ == "__main__":
    raise SystemExit(main())

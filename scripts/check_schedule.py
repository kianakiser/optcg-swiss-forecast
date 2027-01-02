"""Read the scheduled jobs on main without retrying or publishing anything."""

from datetime import UTC, datetime, timedelta
import json
import os
import subprocess


GRACE = timedelta(hours=12)


def runs(workflow):
    repo = os.environ["GITHUB_REPOSITORY"]
    path = f"repos/{repo}/actions/workflows/{workflow}.yml/runs?branch=main&event=schedule&per_page=100"
    data = subprocess.check_output(["gh", "api", path], timeout=30)
    return json.loads(data)["workflow_runs"]


def assess(history, due, now):
    # A rerun keeps its original creation time. Its latest attempt may have started weeks later.
    scheduled = [r for r in history if r["event"] == "schedule" and r["head_branch"] == "main"]
    current = [r for r in scheduled if due <= datetime.fromisoformat(r["created_at"]) <= now]
    if len(current) > 1:
        return False, "error", f"{len(current)} scheduled runs. Inspect them before retrying."
    if current:
        run = current[0]
        state = run["conclusion"] or run["status"]
        detail = f"[{state}]({run['html_url']})"
        if run.get("run_attempt"):
            detail += f" on attempt {run['run_attempt']}"
        if run["status"] == "completed":
            if state != "success":
                return False, "error", detail + ". Inspect the failed step before retrying."
            started = datetime.fromisoformat(run["run_started_at"])
            level = "warning" if started >= due + GRACE or run.get("run_attempt", 1) > 1 else ""
            return True, level, f"{detail}. Start of this attempt {started:%d %b %H:%M} UTC."
    else:
        detail = "No scheduled run found"
    if now < due + GRACE:
        return False, "warning", f"{detail}. Allow for delay until {due + GRACE:%d %b %H:%M} UTC."
    return False, "error", f"{detail} after 12 hours. Check Actions before starting any recovery."


def main(now=None):
    now = now or datetime.now(UTC)
    daily = now.replace(hour=21, minute=17, second=0, microsecond=0)
    thursday = now.replace(hour=6, minute=43, second=0, microsecond=0) - timedelta(days=(now.weekday() - 3) % 7)
    ready = failed = False
    lines = ["### Scheduled jobs on main", "Manual starts do not count. All times are UTC."]
    for workflow, slot, period in (("training", thursday, 7), ("features", daily, 1)):
        due = slot if slot <= now else slot - timedelta(days=period)
        title = f"{workflow.title()} due {due:%d %b %H:%M}"
        try:
            history = runs(workflow)
            success, level, detail = assess(history, due, now)
            if workflow == "training":
                # The scoring window moves at midnight Thursday, before the timer fires.
                ready = success and now >= thursday
                if now < thursday:
                    detail += " Waiting for today's 06:43 run before scoring."
            else:
                latest = max((r for r in history if r["head_branch"] == "main"
                              and r["event"] == "schedule" and r["conclusion"] == "success"),
                             key=lambda r: r["updated_at"], default=None)
                if latest:
                    finished = datetime.fromisoformat(latest["updated_at"])
                    detail += f" [Last successful update]({latest['html_url']}) {finished:%d %b %H:%M} UTC."
                else:
                    detail += " No successful scheduled update in the retrieved history."
        except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError):
            level, detail = "error", "Could not verify the GitHub run history. Check Actions read access."
        failed |= level == "error"
        lines.append(f"- **{title}** · {detail}")
        print((f"::{level}::" if level else "") + f"{title} · {detail}")
    if path := os.getenv("GITHUB_OUTPUT"):
        with open(path, "a", encoding="utf-8") as out:
            print(f"training_ready={str(ready).lower()}", file=out)
    if path := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as summary:
            print("\n".join(lines), file=summary)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())

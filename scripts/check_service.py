"""Check the public forecast service without creating a forecast or using keys."""

from datetime import UTC, date, datetime, timedelta
from http.client import HTTPException
import json
import os
import re
from urllib.request import urlopen


URL = "https://optcg-leader-matchup-508975903855.europe-west6.run.app/health"


def check(info: dict, now: datetime) -> list[str]:
    today = now.date()
    latest = date.fromisoformat(info["latest_match_date"])
    loaded = datetime.fromisoformat(info["loaded_at"])
    size = info["history_size"]
    if (info["mode"] != "live" or info["as_of"] != today.isoformat()
            or latest >= today or type(size) is not int or size <= 0
            or loaded.tzinfo is None or loaded > now + timedelta(minutes=1)
            or not re.fullmatch(r"[\w.-]+/[\w.-]+/[\w.-]+:v[0-9]+", info["model_version"])):
        raise ValueError("Invalid live snapshot")

    warnings = []
    if today - latest > timedelta(days=2):
        warnings.append("The latest match is over two days old. Check the daily job and tournament dates.")
    if info["refresh_error"]:
        warnings.append("The last refresh failed. The page is using the previous verified copy.")
    # Allow five minutes beyond the normal 30-minute refresh interval.
    if now - loaded > timedelta(minutes=35):
        warnings.append("The service last loaded the data and model over 35 minutes ago.")
    return warnings


def main() -> int:
    try:
        with urlopen(URL, timeout=120) as response:
            info = json.load(response)
        warnings = check(info, datetime.now(UTC))
    except (OSError, HTTPException, ValueError, KeyError, TypeError):
        message = "The live forecast is unavailable or returned invalid data. Check Cloud Run and access to Hopsworks and W&B."
        print(f"::error::{message}")
        status = 1
    else:
        version = info["model_version"]
        message = (f"{info['history_size']:,} matches through {info['latest_match_date']}. "
                   f"Loaded {info['loaded_at']} with `{version}`.")
        print(message)
        for warning in warnings:
            print(f"::warning::{warning}")
            message += f"\n\n- {warning}"
        if os.getenv("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                print(f"model_version={version}", file=output)
        status = 0
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            print(f"### Live forecast\n\n{message}\n", file=summary)
    return status


if __name__ == "__main__":
    raise SystemExit(main())

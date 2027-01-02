"""Check feature history without fitting a model or changing the registry."""

import argparse
from datetime import UTC, date, datetime, timedelta
import os

import pandas as pd

from optcg.features.availability import event_versions, history_at, last_receipt
from optcg.features.run import resource_paths
from optcg.features.store import connect
from optcg.training.data import VIEW_NAME, VIEW_VERSION, validate_frame
from optcg.training.rotation import read_protocol, weekly_protocol


def replay_week(frame, versions, lookup, start):
    """Compare Pair on the same matches, changing only when earlier results count."""
    targets = frame.loc[(frame.date >= start.isoformat()) &
                        (frame.date < (start + timedelta(days=7)).isoformat())]
    compared, skipped_days, unknown = [], [], 0
    for day_string, rows in targets.groupby("date"):
        day = date.fromisoformat(day_string)
        history = history_at(frame, versions, lookup(day), day)
        if history is None:
            skipped_days.append(day_string)
            continue
        for row in rows.itertuples():
            if row.leader_1 not in history.games or row.leader_2 not in history.games:
                unknown += 1
                continue  # The website cannot offer a Leader it has never seen.
            values = history.features(row.leader_1, row.leader_2)
            compared.append((values["matchup_win_rate"], row.matchup_win_rate, row.label))

    lines = [f"Pair rule from {start} through {start + timedelta(days=6)}. "
             f"Compared {len(compared):,} of {len(targets):,} matches.",
             f"Dates without a reproducible earlier receipt: {', '.join(skipped_days) or 'none'}. "
             f"Matches skipped for unknown Leaders: {unknown}."]
    if compared:
        sample = pd.DataFrame(compared, columns=["verified", "by_date", "label"])
        scores = sample[["verified", "by_date"]].sub(sample.label, axis=0).pow(2).mean()
        changed = ((sample.verified - sample.by_date).abs() > 1e-12).sum()
        lines.append(f"Changed probabilities: {changed:,}. Brier with confirmed history "
                     f"{scores.verified:.6f}, with earlier match dates alone {scores.by_date:.6f}.")
    else:
        lines.append("No scores yet. Never infer earlier availability from later downloads.")
    lines.append("This compares two historical calculations. It does not score website visits or choose a model.")
    return lines


def check(project, now, compare):
    dataset = project.get_dataset_api()
    paths = resource_paths(dataset)
    latest = last_receipt(dataset, paths)
    if latest is None:
        raise RuntimeError("No verified readback stamp yet. Check the latest Daily features upload.")
    verified = datetime.fromisoformat(latest["verified_at"])
    if verified > now:
        raise ValueError("Verification time is in the future")
    view = project.get_feature_store().get_feature_view(name=VIEW_NAME, version=VIEW_VERSION)
    frame = view.query.read(dataframe_type="pandas")
    validate_frame(frame)
    versions = event_versions(frame)
    if versions != latest["events"] or len(frame) != latest["matches"]:
        raise RuntimeError("History differs from the last verified upload. Check for an in-progress or failed write.")
    lines = [f"Hopsworks verified {len(frame):,} matches in {len(versions):,} tournaments "
             f"at {verified:%Y-%m-%d %H:%M UTC}. Latest match date {frame.date.max()}."]
    if now - verified > timedelta(hours=36):
        print("::warning::No confirmed Hopsworks readback in 36 hours. Check Daily features.")
        lines.append("Verification is older than one daily interval plus 12 hours of delay.")
    if compare:
        protocol = weekly_protocol(read_protocol(), now.date())
        start = date.fromisoformat(protocol["final_test_start"])
        lines += replay_week(frame, versions, lambda day: last_receipt(dataset, paths, day), start)
    return lines


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", action="store_true", help="Compare the completed week after model selection")
    args = parser.parse_args()
    lines = check(connect(), datetime.now(UTC), args.compare)
    summary = "### Verified history\n\n" + "\n\n".join(lines)
    print(summary)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            print(summary, file=out)

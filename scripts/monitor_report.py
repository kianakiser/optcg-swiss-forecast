"""Publish weekly aggregate comparisons to GitHub and the private W&B project."""

from datetime import UTC, datetime
from math import isclose
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

import wandb

from optcg.features.store import connect
from optcg.monitoring import first_score_date, warnings_for, weekly_results
from optcg.training.data import VIEW_NAME, VIEW_VERSION
from optcg.training.tracking import ENTITY, PROJECT, producer_protocol, read_incumbent


def score_table(rows):
    lines = ["| Week | Dates | Tournaments | Matches | Selected | Pair | Leader | Largest share change |",
             "|---|---|---|---|---|---|---|---|"]
    for number, row in enumerate(rows, 1):
        shift = row.get("shift")
        change = f"{shift['leader']} {shift['change_pp']:+.2f} pp" if shift else "—"
        scores = [f"{row[k]:.6f}" if k in row else "—" for k in ("model", "pair", "leader")]
        cells = [number, f"{row['start']} to {row['end']}", row["events"], row["matches"], *scores, change]
        lines.append("| " + " | ".join(map(str, cells)) + " |")
    return "\n".join(lines)


def points(rows):
    for index, row in enumerate(rows, 1):
        values = {"week": index, "matches": row["matches"], "tournaments": row["events"]}
        for name in ("model", "pair", "leader"):
            if name in row:
                values[f"brier/{name}"] = row[name]
        if "shift" in row:
            values["largest_change_pp"] = abs(row["shift"]["change_pp"])
        yield values


def same_history(run, expected):
    # Read these eight points directly, without reusing a cached history scan.
    saved = [row for row in run.history(samples=100, pandas=False) if "week" in row]
    if len(saved) != len(expected):
        print(f"Read back {len(saved)} of {len(expected)} weeks.")
        return False
    for point, recorded in zip(expected, sorted(saved, key=lambda row: row["week"])):
        for metric in ("brier/model", "brier/leader", "brier/pair", "largest_change_pp"):
            if metric not in point and recorded.get(metric) is not None:
                return False
        for key, value in point.items():
            if recorded.get(key) is None or not isclose(recorded[key], value, rel_tol=1e-6, abs_tol=1e-10):
                print(f"Could not confirm {key} for week {point['week']}.")
                return False
    return True


def save_metrics(title, config, history, warnings):
    # Recover a completed upload if a subsequent report step failed.
    previous = wandb.Api().runs(f"{ENTITY}/{PROJECT}", filters={"displayName": title, "state": "finished"})
    for run in previous:
        if (run.job_type == "monitor" and all(run.config.get(k) == v for k, v in config.items())
                and same_history(run, history)):
            print("Reusing the verified monitoring run.")
            return run
    with wandb.init(entity=ENTITY, project=PROJECT, job_type="monitor", name=title,
                    mode="online", config=config,
                    settings=wandb.Settings(disable_git=True, save_code=False)) as run:
        for point in history:
            run.log(point)
        run.summary["warnings"] = warnings
        path = f"{ENTITY}/{PROJECT}/{run.id}"
    for delay in (0, 3, 8, 15):
        sleep(delay)
        saved = wandb.Api().run(path)
        if same_history(saved, history):
            return saved
    raise RuntimeError("Could not verify the weekly values in W&B")


def brier_series(history, kind):
    """Avoid drawing the selected rule twice or making a line from a single point."""
    names = ["pair", "leader"]
    if kind not in names:
        names.insert(0, "model")
    return [f"brier/{name}" for name in names
            if sum(f"brier/{name}" in point for point in history) >= 2]


def publish(rows, version, kind, notes, warnings):
    import wandb_workspaces.reports.v2 as wr

    title = f"Matchup monitoring through {rows[-1]['end']}"
    history = list(points(rows))
    config = {"model_version": version, "model_kind": kind, "weeks": [row["start"] for row in rows],
              "feature_view": VIEW_NAME, "feature_view_version": VIEW_VERSION}
    run = save_metrics(title, config, history, warnings)
    print(f"Verified {len(history)} weeks in W&B.")
    print(f"Monitoring run {run.url}")

    panels = [wr.LinePlot(title="Tournament matches per week", x="week", y=["matches"])]
    scores = brier_series(history, kind)
    if scores:
        panels.insert(0, wr.LinePlot(title="Brier score - lower is better", x="week", y=scores))
    if sum("largest_change_pp" in point for point in history) >= 2:
        panels.append(wr.LinePlot(title="Largest change in Leader share - percentage points",
                                  x="week", y=["largest_change_pp"]))
    blocks = [wr.P(text) for text in notes + warnings]
    blocks += [wr.PanelGrid(runsets=[wr.Runset(entity=ENTITY, project=PROJECT,
                                              filters=f'ID == "{run.id}"')], panels=panels),
               wr.MarkdownBlock(text=score_table(rows)),
               wr.MarkdownBlock(text=f"[Open this monitoring run]({run.url})")]
    report = wr.Report(entity=ENTITY, project=PROJECT, title=title, blocks=blocks)
    report.save()
    print(f"Monitoring report {report.url}")
    saved = wr.Report.from_url(report.url)
    grids = [block for block in saved.blocks if isinstance(block, wr.PanelGrid)]
    if len(grids) != 1 or len(grids[0].panels) != len(panels) or run.id not in grids[0].runsets[0].filters:
        raise RuntimeError("Check the saved W&B panels and run filter")
    print(f"Verified {len(panels)} saved charts for run {run.id}.")
    return report.url


def main():
    today = datetime.now(UTC).date()
    store = connect().get_feature_store()
    view = store.get_feature_view(name=VIEW_NAME, version=VIEW_VERSION)
    frame = view.query.read(dataframe_type="pandas")
    with TemporaryDirectory() as directory:
        model, version = read_incumbent(Path(directory), initial=False)
    eligible = first_score_date(version, producer_protocol(wandb.Api(), version))
    rows = weekly_results(frame, model, eligible, today)
    warnings = warnings_for(rows)
    live = os.getenv("SERVED_VERSION")
    if live and live != version:
        warnings.append("The site and W&B best differ. Recheck after the next refresh.")
    selected = {"pair": "Pair rule", "leader": "Leader rule", "gradient_boosting": "boosted trees",
                "constant": "50% rule"}[model.kind]
    notes = [
        f"The selected version in W&B uses the {selected} ({version}). "
        "Lower Brier scores mean more accurate probabilities.",
        "Each row scores completed tournament matches. The Selected column starts with the first "
        "verified test week for the current version. Website requests have no known winner.",
        "Each Leader's share counts both sides of each match. The change is in percentage points "
        "against the previous four weeks. A dash means the comparison is unavailable.",
    ]
    if model.kind in ("pair", "leader"):
        notes.insert(1, f"The {selected} is also a baseline. The chart shows its score once. "
                     f"On eligible weeks the Selected and {model.kind.title()} columns match.")
    if shift := rows[-1].get("shift"):
        notes.append(f"The biggest change this week was {shift['leader']}, from "
                     f"{shift['before_pct']:.2f}% to {shift['now_pct']:.2f}%.")
    summary = "\n\n".join(["### Weekly tournament results", *notes, *warnings, score_table(rows)])
    print(summary, flush=True)
    for warning in warnings:
        print(f"::warning::{warning}")
    destination = os.getenv("GITHUB_STEP_SUMMARY")
    if destination:
        with open(destination, "a", encoding="utf-8") as file:
            print(summary, file=file)
    url = publish(rows, version, model.kind, notes, warnings)
    if destination:
        with open(destination, "a", encoding="utf-8") as file:
            print(f"\n[Open the W&B charts]({url})", file=file)


if __name__ == "__main__":
    main()

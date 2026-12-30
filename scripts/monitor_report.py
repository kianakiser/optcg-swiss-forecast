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
from optcg.training.final_test import MODEL_ARTIFACT
from optcg.training.tracking import ENTITY, PROJECT, read_incumbent


def producer_protocol(version):
    if version == MODEL_ARTIFACT:
        return {}  # The frozen MS3 dates are recorded in the repository.
    artifact = wandb.Api().artifact(version, type="model")
    if artifact.source_qualified_name != version:
        raise ValueError("Expected the exact source version of the selected model")
    producer = artifact.logged_by()
    if producer and producer.job_type == "train":
        return producer.config.get("protocol", {})
    return {}


def score_table(rows):
    lines = ["| Week | Dates | Tournaments | Matches | Model | Pair | Leader | Largest share change |",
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


def verify_history(path, expected):
    for delay in (0, 3, 8, 15):
        sleep(delay)
        saved = list(wandb.Api().run(path).scan_history())
        if len(saved) == len(expected) and all(
            key in recorded and isclose(recorded[key], value, rel_tol=1e-6, abs_tol=1e-10)
            for point, recorded in zip(expected, saved) for key, value in point.items()
        ):
            print(f"Verified {len(saved)} weeks in W&B.")
            return
    raise RuntimeError("Could not verify the weekly values in W&B")


def publish(rows, version, notes, warnings):
    import wandb_workspaces.reports.v2 as wr

    title = f"Matchup monitoring through {rows[-1]['end']}"
    history = list(points(rows))
    config = {"model_version": version, "weeks": [row["start"] for row in rows],
              "feature_view": VIEW_NAME, "feature_view_version": VIEW_VERSION}
    with wandb.init(entity=ENTITY, project=PROJECT, job_type="monitor", name=title,
                    mode="online", config=config,
                    settings=wandb.Settings(disable_git=True, save_code=False)) as run:
        for point in history:
            run.log(point)
        run.summary["warnings"] = warnings
        path, url = f"{ENTITY}/{PROJECT}/{run.id}", run.url
    print(f"Monitoring run {url}")
    verify_history(path, history)

    panels = [wr.LinePlot(title="Tournament matches per week", x="week", y=["matches"])]
    def available(key):
        return sum(key in point for point in history) >= 2

    scores = [k for k in ("brier/model", "brier/pair", "brier/leader") if available(k)]
    if scores:
        panels.insert(0, wr.LinePlot(title="Brier score - lower is better", x="week", y=scores))
    if available("largest_change_pp"):
        panels.append(wr.LinePlot(title="Largest change in Leader share - percentage points",
                                  x="week", y=["largest_change_pp"]))
    blocks = [wr.P(text) for text in notes + warnings]
    blocks += [wr.PanelGrid(runsets=[wr.Runset(entity=ENTITY, project=PROJECT,
                                              filters=f'ID == "{run.id}"')], panels=panels),
               wr.MarkdownBlock(text=score_table(rows)),
               wr.MarkdownBlock(text=f"[Open this monitoring run]({url})")]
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
    eligible = first_score_date(version, producer_protocol(version))
    rows = weekly_results(frame, model, eligible, today)
    warnings = warnings_for(rows)
    live = os.getenv("SERVED_VERSION")
    if live and live != version:
        warnings.append("The site and W&B best differ. Recheck after the next refresh.")
    notes = [
        f"Selected model {version}. Lower Brier scores mean more accurate probabilities.",
        "Each row compares the same completed matches using today's selected version and two rules. "
        "This is a historical check. Website requests have no known winner.",
        "Each Leader's share counts both sides of each match. The change is in percentage points "
        "against the previous four weeks. A dash means the comparison is unavailable.",
    ]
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
    url = publish(rows, version, notes, warnings)
    if destination:
        with open(destination, "a", encoding="utf-8") as file:
            print(f"\n[Open the W&B charts]({url})", file=file)


if __name__ == "__main__":
    main()

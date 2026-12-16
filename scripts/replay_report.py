"""Publish aggregate replay scores only. Run from the repository root."""

import csv
import json
from pathlib import Path

import wandb
import wandb_workspaces.reports.v2 as wr

from optcg.training.tracking import ENTITY, PROJECT


METHODS = {"constant": "Always 50%", "leader": "Leader rule", "pair": "Pair rule",
           "fixed": "Original trees", "boosted_without_recent_pair": "New trees, 10 inputs",
           "boosted": "New trees, 12 inputs", "selected": "Model kept after validation"}
MS3_RUN = "p7hfh78s"
GITHUB = "https://github.com/kianakiser/optcg-swiss-forecast/blob/main/docs/"


def table(headers, rows):
    lines = [headers, ["---"] * len(headers), *rows]
    return wr.MarkdownBlock(text="\n".join("|" + "|".join(map(str, row)) + "|" for row in lines))


def average(group, key):
    return sum(float(r[key]) * int(r["matches"]) for r in group) / sum(int(r["matches"]) for r in group)


def benchmark(run):
    test = json.loads(Path("docs/MS3_FINAL_TEST_RESULTS.json").read_text())
    original = wandb.Api().run(f"{ENTITY}/{PROJECT}/{MS3_RUN}")
    validation = original.summary
    scores = []
    for key, result in test["scores"].items():
        name = METHODS[key].replace("New trees", "Trees")
        val = validation[f"validation/{key}/brier"]
        run.summary[f"ms3/validation/{key}"] = val
        run.summary[f"ms3/test/{key}"] = result["brier"]
        scores.append([name, f"{val:.6f}", f"{result['brier']:.6f}"])
    return [wr.H2("1 · What did the original model achieve?"),
            wr.P("I trained on 21,962 matches before April 2026. I chose the model using 5,209 matches "
                 "in April to June. Then I tested it on 6,812 matches in July to September."),
            table(["Method", "Apr–Jun validation", "Jul–Sep test"], scores),
            wr.MarkdownBlock(text=f"[Original W&B validation run]({original.url}) · "
                             f"[Separate test results imported from GitHub]({GITHUB}MS3_FINAL_TEST_RESULTS.json)")]


def calendar_table(detail):
    rows = []
    for month in sorted({r["month"] for r in detail}):
        week, month_rows = [[r for r in detail if r["cadence"] == c and r["month"] == month]
                            for c in ("weekly", "monthly")]
        games = sum(int(r["matches"]) for r in week)
        if games != sum(int(r["matches"]) for r in month_rows):
            raise ValueError("Both schedules must score the same matches")
        values = [average(week, k) for k in ("leader", "pair", "fixed", "boosted")]
        values.append(average(month_rows, "boosted"))
        rows.append([month, games, *(f"{v:.6f}" for v in values)])
    return table(["Month", "Games", "Leader", "Pair", "Original", "Weekly", "Monthly"], rows)


def main():
    with open("replay.csv") as file:
        rows = list(csv.DictReader(file))
    with open("replay_months.csv") as file:
        detail = list(csv.DictReader(file))
    source = json.loads(Path("source.json").read_text())
    title = f"Retraining comparison · {rows[0]['test_start']} to {rows[-1]['test_end']}"
    weekly = [r for r in rows if r["cadence"] == "weekly"]
    monthly = [r for r in rows if r["cadence"] == "monthly"]
    with wandb.init(entity=ENTITY, project=PROJECT, job_type="replay", name=title,
                    config=source, settings=wandb.Settings(disable_git=True, save_code=False)) as run:
        blocks = [wr.P("Lower Brier scores mean better probability estimates. Compare methods on the same games."),
                  *benchmark(run), wr.H2("2 · Would training again have helped?"),
                  wr.P("I replayed past matches using one Hopsworks snapshot. Original means I rebuilt the trees "
                       "with the pre-April training dates. Weekly and monthly show newly trained models. "
                       "All three receive updated statistics before each match date.")]
        comparison = []
        for key, name in METHODS.items():
            values = []
            for cadence, group in (("weekly", weekly), ("monthly", monthly)):
                value = average(group, key)
                run.summary[f"overall/{cadence}/{key}"] = value
                values.append(f"{value:.6f}")
            comparison.append([name, *values])
        games = sum(int(r["matches"]) for r in weekly)
        blocks += [table(["Method", "Weekly", "Monthly"], comparison),
                   wr.P(f"Each column covers the same {games:,} games. The 10-input model leaves out the two "
                        "recent matchup statistics. Each rule produces its own forecast."),
                   wr.H2("3 · Compare each calendar month"),
                   wr.P("Weekly and monthly show the 12-input candidates. A week crossing a month boundary "
                        "contributes each match to its own calendar month. The last month can be partial."),
                   calendar_table(detail)]
        for cadence, group in (("weekly", weekly), ("monthly", monthly)):
            changes = sum(r["decision"] == "replace_incumbent" for r in group)
            wins = 0
            periods = []
            for i, row in enumerate(group, 1):
                gain = float(row["fixed"]) - float(row["boosted"])
                wins += gain > 0
                run.log({f"{cadence}/{name}": float(row[name]) for name in (*METHODS, "matches", "events")}
                        | {f"{cadence}/period": i, f"{cadence}/gain": gain})
                periods.append([i, row["test_start"] + " to " + row["test_end"], row["matches"],
                                *(f"{float(row[k]):.6f}" for k in ("leader", "pair", "fixed", "boosted")),
                                f"{gain:+.6f}"])
            run.summary[f"{cadence}/replacements"] = changes
            blocks += [wr.H2(f"{cadence.title()} · Did the new model beat the original?"),
                       wr.P(f"Yes in {wins} of {len(group)} test periods. Validation led to {changes} replacements. "
                            "A positive gain means the new model had lower error. The test never chooses the model."),
                       wr.PanelGrid(runsets=[wr.Runset(entity=ENTITY, project=PROJECT, query=title)],
                                    panels=[wr.LinePlot(title="Gain over original · higher is better",
                                                       x=f"{cadence}/period", y=[f"{cadence}/gain"]),
                                            wr.LinePlot(title="Tournaments in the test period",
                                                       x=f"{cadence}/period", y=[f"{cadence}/events"])]),
                       table(["#", "Test dates", "Games", "Leader", "Pair", "Original", "New", "Gain"], periods)]
        run.log({"periods": wandb.Table(columns=list(rows[0]), data=[list(r.values()) for r in rows])})
        print("Replay run:", run.url)
        blocks += [wr.P("Weeks run Tuesday to Monday. The first week is clipped to the requested dates. "
                        "For each period I trained on everything before the previous week or month, then used "
                        "that previous period for validation. This changes both frequency and validation length."),
                   wr.P("These are retrospective comparisons. Some dates overlap the original test. Historical "
                        "publication times are unverified. The replay leaves the model registry unchanged."),
                   wr.MarkdownBlock(text=f"[All scores, dates and decisions]({run.url})")]
    report = wr.Report(entity=ENTITY, project=PROJECT, title=title, blocks=blocks)
    report.save()
    print("Replay report:", report.url)


if __name__ == "__main__":
    main()

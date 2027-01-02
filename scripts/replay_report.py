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
        group = [r for r in detail if r["month"] == month]
        games = sum(int(r["matches"]) for r in group)
        values = [average(group, k) for k in ("leader", "pair", "fixed", "boosted")]
        rows.append([month, games, *(f"{v:.6f}" for v in values)])
    return table(["Month", "Games", "Leader", "Pair", "Original", "Candidate"], rows)


def main():
    with open("replay.csv") as file:
        rows = list(csv.DictReader(file))
    with open("replay_months.csv") as file:
        detail = list(csv.DictReader(file))
    source = json.loads(Path("source.json").read_text())
    if not rows or any(r["cadence"] != "weekly" for group in (rows, detail) for r in group):
        raise ValueError("Expected weekly replay results only")
    games = sum(int(r["matches"]) for r in rows)
    if games != sum(int(r["matches"]) for r in detail):
        raise ValueError("Calendar totals must cover the same matches as the weekly scores")
    title = f"Weekly retraining · 12-week validation · {rows[0]['test_start']} to {rows[-1]['test_end']}"
    with wandb.init(entity=ENTITY, project=PROJECT, job_type="replay", name=title,
                    config=source, settings=wandb.Settings(disable_git=True, save_code=False)) as run:
        blocks = [wr.P("Lower Brier scores mean better probability estimates. Compare methods on the same games."),
                  *benchmark(run), wr.H2("2 · Would weekly retraining have helped?"),
                  wr.P("I read one saved Hopsworks table and moved the dates in Python. That let me fit small "
                       "trees for many past weeks in one run. I rebuilt the original trees once using matches "
                       "before April 2026. Both original and new trees get updated statistics for each match.")]
        comparison = []
        for key, name in METHODS.items():
            value = average(rows, key)
            run.summary[f"overall/weekly/{key}"] = value
            comparison.append([name, f"{value:.6f}"])
        blocks += [table(["Method", "Test Brier score"], comparison),
                   wr.P(f"Every method covers the same {games:,} games. Each game counts equally. "
                        "The 10-input model leaves out the two recent matchup statistics. Each rule produces "
                        "its own forecast. The candidate is the new 12-input model."),
                   wr.H2("3 · Weekly results grouped by calendar month"),
                   wr.P("If a week crosses a month boundary, each game counts in its own month. "
                        "The last month may be incomplete."),
                   calendar_table(detail)]
        changes = sum(r["decision"] == "replace_incumbent" for r in rows)
        wins = 0
        periods = []
        for i, row in enumerate(rows, 1):
            gain = float(row["fixed"]) - float(row["boosted"])
            wins += gain > 0
            run.log({f"weekly/{name}": float(row[name]) for name in (*METHODS, "matches", "events")}
                    | {"weekly/period": i, "weekly/gain": gain})
            decision = {"boosted": "Use new trees", "pair": "Use Pair", "incumbent": "Keep"}[row["chosen_model"]]
            periods.append([i, row["test_start"] + " to " + row["test_end"], row["matches"],
                            *(f"{float(row[k]):.6f}" for k in ("leader", "pair", "fixed", "boosted")),
                            f"{gain:+.6f}", decision])
        run.summary["weekly/replacements"] = changes
        blocks += [wr.H2("4 · Did the new model beat the original each week?"),
                   wr.P(f"The candidate beat the original in {wins} of {len(rows)} test weeks. "
                        "Positive gain means the candidate had lower error. I included every week in the range. "
                        f"Validation led to {changes} replacements. I compared the new trees, Pair and the saved version "
                        "in the replay before scoring the test games. I resampled the validation tournaments "
                        "10,000 times. The table of all scores includes the 95% intervals and decision reasons."),
                   wr.PanelGrid(runsets=[wr.Runset(entity=ENTITY, project=PROJECT, query=title)],
                                panels=[wr.LinePlot(title="Gain over original · higher is better",
                                                   x="weekly/period", y=["weekly/gain"]),
                                        wr.LinePlot(title="Tournaments in the test week",
                                                   x="weekly/period", y=["weekly/events"])]),
                   table(["#", "Test dates", "Games", "Leader", "Pair", "Original", "Candidate", "Gain",
                          "Decision"], periods)]
        run.log({"periods": wandb.Table(columns=list(rows[0]), data=[list(r.values()) for r in rows])})
        print("Replay run:", run.url)
        blocks += [wr.P("Weeks run Tuesday to Monday. The first week starts at the requested date. "
                        "For each test week I used the previous 12 weeks for validation and all eligible earlier "
                        "matches for training."),
                   wr.P("This replay can overlap the original July–September test. We cannot verify exactly "
                        "when each result became public. The replay leaves the model registry unchanged."),
                   wr.MarkdownBlock(text=f"[All scores, dates and decisions]({run.url})")]
    report = wr.Report(entity=ENTITY, project=PROJECT, title=title, blocks=blocks)
    report.save()
    print("Replay report:", report.url)


if __name__ == "__main__":
    main()

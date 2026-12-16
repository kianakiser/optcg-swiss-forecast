"""Publish aggregate replay scores only. Run from the repository root."""

import csv
import json
from pathlib import Path

import wandb
import wandb_workspaces.reports.v2 as wr

from optcg.training.tracking import ENTITY, PROJECT


METHODS = {"constant": "Always 50%", "leader": "Leader rule", "pair": "Pair rule",
           "fixed": "Fixed pre-April trees", "boosted_without_recent_pair": "New trees, 10 inputs",
           "boosted": "New trees, 12 inputs", "selected": "Model kept after validation"}


def main():
    with open("replay.csv") as file:
        rows = list(csv.DictReader(file))
    source = json.loads(Path("source.json").read_text())
    title = f"Retraining replay · {rows[0]['test_start']} to {rows[-1]['test_end']}"
    blocks = [wr.P("One retrospective experiment on a single Hopsworks snapshot. "
                   "Dates refer to matches, not job executions. Publication times are unverified. "
                   "Lower Brier scores are better. No registry changes.")]
    weekly = [r for r in rows if r["cadence"] == "weekly"]
    monthly = [r for r in rows if r["cadence"] == "monthly"]
    if (weekly[0]["test_start"], weekly[-1]["test_end"]) == (monthly[0]["test_start"], monthly[-1]["test_end"]):
        def average(group, key):
            return sum(float(r[key]) * int(r["matches"]) for r in group) / sum(int(r["matches"]) for r in group)
        table = ["|Method|Weekly Brier|Monthly Brier|", "|---|---|---|"]
        for key, name in METHODS.items():
            table.append(f"|{name}|{average(weekly, key):.6f}|{average(monthly, key):.6f}|")
        blocks += [wr.H2("Which approach worked best?"), wr.MarkdownBlock(text="\n".join(table)),
                   wr.P("Each match counts once. The ten-input version leaves out the two recent matchup statistics.")]
        print("\n".join(table))
    with wandb.init(entity=ENTITY, project=PROJECT, job_type="replay", name=title,
                    config=source, settings=wandb.Settings(disable_git=True, save_code=False)) as run:
        for cadence in ("weekly", "monthly"):
            group = [r for r in rows if r["cadence"] == cadence]
            for i, row in enumerate(group, 1):
                run.log({f"{cadence}/{name}": float(row[name])
                         for name in (*METHODS, "matches", "events")}
                        | {f"{cadence}/period": i})
            changes = sum(r["decision"] == "replace_incumbent" for r in group)
            run.summary[f"{cadence}/replacements"] = changes
            blocks.append(wr.H2(f"{cadence.title()} · {changes} replacements in {len(group)} periods"))
            table = ["|Test dates|Events|Games|Fixed|New|Selected|Pair rule|",
                     "|---|---|---|---|---|---|---|"]
            for r in group:
                scores = "|".join(f"{float(r[k]):.6f}" for k in ("fixed", "boosted", "selected", "pair"))
                table.append(f"|{r['test_start']} to {r['test_end']}|{r['events']}|{r['matches']}|{scores}|")
            blocks.append(wr.MarkdownBlock(text="\n".join(table)))
            blocks.append(wr.PanelGrid(
                runsets=[wr.Runset(entity=ENTITY, project=PROJECT, query=title)],
                panels=[wr.LinePlot(title=f"{cadence.title()} Brier scores", x=f"{cadence}/period",
                                    y=[f"{cadence}/{k}" for k in ("fixed", "boosted", "pair")]),
                        wr.LinePlot(title="How many tournaments?", x=f"{cadence}/period",
                                    y=[f"{cadence}/events"])]))
        run.log({"periods": wandb.Table(columns=list(rows[0]), data=[list(r.values()) for r in rows])})
        print("Replay run:", run.url)
        blocks.append(wr.P(f"Run with {len(rows)} periods and all scores: {run.url}"))
    blocks.append(wr.P("Fixed uses pre-April training. New uses all matches before the validation period. "
                       "Selected is the choice made on validation before scoring the next period. "
                       "The last month can be partial. Compare only matching test dates."))
    report = wr.Report(entity=ENTITY, project=PROJECT, title=title, blocks=blocks)
    report.save()
    print("Replay report:", report.url)


if __name__ == "__main__":
    main()

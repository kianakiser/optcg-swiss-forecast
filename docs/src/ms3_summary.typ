#set page(
  paper: "a4",
  margin: (top: 16mm, bottom: 17mm, left: 19mm, right: 19mm),
  footer: context [
    #line(length: 100%, stroke: 0.5pt + rgb("#cbd5dc"))
    #v(2mm)
    #text(size: 8pt, fill: rgb("#465563"))[HSLU MLOps · P06 · MS3]
    #h(1fr)
    #text(size: 8pt, fill: rgb("#465563"))[#counter(page).display("1 / 1", both: true)]
  ],
)
#set text(font: "Helvetica Neue", size: 10pt, fill: rgb("#162e3d"), lang: "en")
#set par(leading: 0.58em, spacing: 0.76em)
#set heading(numbering: none)
#show heading.where(level: 2): set text(size: 13pt, weight: "bold", fill: rgb("#164f67"))
#show link: set text(fill: rgb("#075774"))
#let repo = "https://github.com/kianakiser/optcg-swiss-forecast"
#let run = n => link(repo + "/actions/runs/" + n, n)
#let file = (path, name) => link(repo + "/blob/main/" + path, name)
#let commit = hash => link(repo + "/commit/" + hash, hash)
#let muted = rgb("#465563")

#text(size: 9pt, weight: "bold", fill: rgb("#164f67"))[MILESTONE 3 · 30 NOVEMBER 2026]
#v(1mm)
#text(size: 24pt, weight: "bold")[Leader matchup forecasts]
#v(1.5mm)
#text(size: 12pt, fill: muted)[Training pipeline · Kiana Kiser · One Piece Card Game]

== From checked matches to a registered model
Limitless results are admitted automatically when the tournament meets the documented Standard and Swiss rules. The feature job reuses stored history, saves its decisions and reads the feature table back. The training job reads Hopsworks `matchup_training` v1 over `match_features` v1 and excludes dates from 1 July. The real run used Hopsworks training dataset v3. #run("46423587269"), #run("46423714503").

We fit on *21,962 matches from 106 events* before 1 April 2026 and compared all rules on *5,209 matches from 36 events* in April–June. The 4,710 non-mirror matches are also scored separately. Same-date results enter history together after all matches on that date get their features. The model uses 100 depth-2 trees with fixed settings. Swapped sides augment fitting only. Historical result publication times are unverified. The July–September final test remains sealed.

== Validation results
#table(
  columns: (1fr, 32mm, 38mm),
  align: (left, right, right),
  inset: (x: 8pt, y: 6pt),
  stroke: none,
  fill: (col, row) => if row == 0 { rgb("#e5eff4") } else if row == 5 { rgb("#e7f3eb") } else if calc.odd(row) { rgb("#f3f6f8") },
  table.header([*Rule*], [*Brier*], [*Non-mirror Brier*]),
  [50% everywhere], [0.250000], [0.250000],
  [Cumulative Leader], [0.248696], [0.248558],
  [Cumulative pair], [0.243731], [0.243067],
  [Boosting without recent-pair inputs], [0.243286], [0.242575],
  [*Boosting with recent-pair inputs*], [*0.243001*], [*0.242259*],
)
Smaller is better. The selected booster beats the Leader rule by *0.005695*, clearing the fixed 0.0025 margin. It beats the pair rule by 0.000730. Adding the recent-pair inputs improves this comparison by 0.000286 on this validation sample.

== Tracking and retraining
W&B stored the exact CSV snapshot, event IDs and split membership, predictions, per-event scores, settings and model. The registry readback resolved both `candidate` and `best` to `optcg-boosted:v0` on initial registration. #link("https://forge.coreweave.com/wandb/kiana-kiser-hochschule-luzern/optcg-swiss-forecast/runs/p7hfh78s")[W&B run p7hfh78s], #run("46423714503").

A second cloud run reproduced the snapshot checksum and scores, then kept v0 as `best` after a tie. GitHub is set to retrain Thursdays at 07:43 Zurich in December. Both training runs were manually dispatched. The first weekly timer run is pending. #run("46423901978").

#text(size: 8.7pt, fill: muted)[Replay instructions and snapshot checksum are in #file("docs/MS3_TRAINING.md", "MS3 training notes").]

#pagebreak()

#text(size: 21pt, weight: "bold")[Responses to MS2 feedback]
#v(1mm)
#text(size: 10pt, fill: muted)[All 11 editorial points, including the overlapping peer-review labels.]
#v(4mm)
#let response(label, status, body) = [
  #text(weight: "bold", fill: rgb("#164f67"))[#label] #h(0.35em) #text(weight: "bold")[#status] #h(0.35em) #body
  #v(2.2mm)
]

#response("1 · B1 / A1 / B2", "Changed")[
  Completed-event discovery paginates by month. Individual Standard candidates are checked and added by rule. Teams are excluded, ambiguities held, and state and checked matches reused across runners. A daily-mode run added seven tournaments and read back 34,284 matches. #run("46424115096"). #commit("f115b36").
]
#response("2 · E1 / A6", "Changed")[
  Added counts and adjusted rates for the preceding 28 days of pair history. The otherwise fixed booster gained 0.000286 Brier with the two columns in April–June. #file("src/optcg/features/compute.py", "compute.py"), #run("46423714503").
]
#response("3 · A2 / B4", "Partly")[
  Renewed access, added the visible daily badge and removed the hidden gate. MS2's first native run was after its deadline. MS3 daily mode succeeded after manual dispatch. A native run of the changed workflow is pending. #file(".github/workflows/features.yml", "features.yml").
]
#response("4 · A3", "Changed")[
  Replaced the unrebuildable 83-event comparison with a new 142-event study from the stored table. Its versioned snapshot includes exact event IDs and dates. #file("docs/MS3_TRAINING.md", "Replay instructions"), #run("46423714503").
]
#response("5 · A4", "Changed")[
  Compared the cumulative pair rule and both boosters on identical matches. The preceding-28-day pair family is tested directly by removing only its two inputs. #file("src/optcg/training/evaluate.py", "evaluate.py").
]
#response("6 · A5", "Changed")[
  Reported scores with and without the 499 mirror matches. In a separate 17-event source audit, OP15-058 had 1,054 match appearances from 89 distinct recorded IDs. Repeated rounds mean match counts overstate independent evidence. #file("src/optcg/training/player_coverage.py", "player_coverage.py").
]
#response("7 · B3", "Changed")[
  Kept weight 64 and five direct meetings. At five, the direct record supplies 5/69 of the estimate. The pair rule improved over the Leader rule by 0.004965 on this validation sample. #file("config/training_protocol.json", "training_protocol.json").
]
#response("8 · E2", "Changed")[
  Training reads `matchup_training` v1 from `match_features` v1. The new table was read back and the named view was queried by GitHub Actions. #file("src/optcg/training/data.py", "data.py"), #run("46423587269").
]
#response("9 · E3", "Changed")[
  Package entry points run in Docker and Actions. Tests use the installed package. Added type hints to the main discovery, admission, ingestion, calculation and training interfaces. #commit("f115b36"), #commit("d66a886").
]
#response("10 · E4", "Changed")[
  Reduced the README to setup, commands, data locations and links to separate evidence. #commit("45376c0").
]
#response("11 · E5", "Changed")[
  Published feature, prepare, training and documentation commits incrementally on 30 November. CI passed the tests and Docker build and start checks. #commit("f115b36"), #commit("cfaf4d6"), #commit("1f176a8"), #run("46423555559").
]

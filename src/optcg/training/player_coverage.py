"""Count distinct player IDs per Leader using private checked source snapshots."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import pandas as pd


def distinct_players(frame: pd.DataFrame, cache: Path) -> pd.DataFrame:
    player_ids = defaultdict(set)
    appearances = Counter()
    for event_id, rows in frame.groupby("tournament_id"):
        path = cache / f"{event_id}.json"
        pairings = json.loads(path.read_text())["pairings"]
        players = {}
        for match in pairings:
            key = (match["phase"], match["round"], match["table"])
            if not all(type(value) is int for value in key):
                continue
            pair = (match["player1"], match["player2"])
            if players.setdefault(key, pair) != pair:
                raise ValueError(f"Conflicting pairing in event {event_id}")
        for row in rows.itertuples():
            pair = players[(row.phase, row.round, row.table)]
            if not all(isinstance(player, str) and player for player in pair):
                raise ValueError(f"Missing player ID for a retained match in event {event_id}")
            for leader, player in zip((row.leader_1, row.leader_2), pair, strict=True):
                appearances[leader] += 1
                player_ids[leader].add(player)
    return pd.DataFrame(
        {"leader": leader, "match_appearances": total, "distinct_player_ids": len(player_ids[leader])}
        for leader, total in appearances.most_common()
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("cache", type=Path, help="source_cache directory from the same feature run")
    parser.add_argument("--start", default="2026-04-01")
    parser.add_argument("--before", default="2026-07-01")
    args = parser.parse_args()
    columns = ["date", "tournament_id", "phase", "round", "table", "leader_1", "leader_2"]
    frame = pd.read_csv(args.csv, usecols=columns)
    frame = frame.loc[(frame["date"] >= args.start) & (frame["date"] < args.before)]
    if frame.empty:
        raise ValueError("No matches in the requested date interval")
    print(f"Checked {len(frame)} matches across {frame['tournament_id'].nunique()} events.")
    print(distinct_players(frame, args.cache).to_string(index=False))


if __name__ == "__main__":
    main()

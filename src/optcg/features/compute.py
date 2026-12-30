"""Use eligible matches from earlier dates. Publication times remain unverified."""

import json
from collections import Counter, deque
from collections.abc import Iterable, Iterator
from datetime import date, timedelta
from itertools import groupby
from pathlib import Path

PROTOCOL = Path(__file__).resolve().parents[3] / "config/training_protocol.json"
if not PROTOCOL.is_file():
    PROTOCOL = Path("config/training_protocol.json")
_SETTINGS = json.loads(PROTOCOL.read_text())
PAIR_WEIGHT = _SETTINGS["pair_weight"]
MIN_PAIR_MATCHES = _SETTINGS["minimum_pair_matches"]
RECENT_DAYS = 28


def win_rate(wins: int, matches: int) -> float:
    return wins / matches if matches else 0.5


def matchup_probability(leader_1_rate: float, leader_2_rate: float,
                        pair_wins: int, pair_matches: int) -> float:
    reference = (leader_1_rate + 1 - leader_2_rate) / 2
    if pair_matches < MIN_PAIR_MATCHES:
        return reference
    return (pair_wins + PAIR_WEIGHT * reference) / (pair_matches + PAIR_WEIGHT)


class MatchHistory:
    """Leader and pair counts shared by historical rows and live forecasts."""

    def __init__(self) -> None:
        self.games, self.wins = Counter(), Counter()
        self.pair_games, self.pair_wins = Counter(), Counter()
        self.recent_games, self.recent_wins = Counter(), Counter()
        self.recent_pair_games, self.recent_pair_wins = Counter(), Counter()
        self._recent_days = deque()

    def _expire(self, day: date) -> None:
        oldest_day = day - timedelta(days=RECENT_DAYS)
        while self._recent_days and self._recent_days[0][0] < oldest_day:
            _, games, wins, pairs, pair_wins = self._recent_days.popleft()
            self.recent_games.subtract(games)
            self.recent_wins.subtract(wins)
            self.recent_pair_games.subtract(pairs)
            self.recent_pair_wins.subtract(pair_wins)

    def features(self, leader_1: str, leader_2: str) -> dict:
        """Read the 12 inputs for a pairing without recording a match."""
        rate_1 = win_rate(self.wins[leader_1], self.games[leader_1])
        rate_2 = win_rate(self.wins[leader_2], self.games[leader_2])
        pairing = tuple(sorted((leader_1, leader_2)))
        meetings = self.pair_games[pairing]
        direct_wins = self.pair_wins[leader_1, leader_2]
        probability = matchup_probability(rate_1, rate_2, direct_wins, meetings)

        recent_1 = win_rate(self.recent_wins[leader_1], self.recent_games[leader_1])
        recent_2 = win_rate(self.recent_wins[leader_2], self.recent_games[leader_2])
        recent_meetings = self.recent_pair_games[pairing]
        recent_probability = matchup_probability(
            recent_1, recent_2, self.recent_pair_wins[leader_1, leader_2], recent_meetings,
        )

        return {
            "leader_1_win_rate": rate_1,
            "leader_1_matches": self.games[leader_1],
            "leader_2_win_rate": rate_2,
            "leader_2_matches": self.games[leader_2],
            "matchup_win_rate": 0.5 if leader_1 == leader_2 else probability,
            "matchup_matches": meetings,
            "matchup_recent_win_rate": 0.5 if leader_1 == leader_2 else recent_probability,
            "matchup_recent_matches": recent_meetings,
            "leader_1_recent_win_rate": recent_1,
            "leader_1_recent_matches": self.recent_games[leader_1],
            "leader_2_recent_win_rate": recent_2,
            "leader_2_recent_matches": self.recent_games[leader_2],
        }

    def _add_day(self, day: date, rows: list[dict]) -> None:
        day_games, day_wins = Counter(), Counter()
        day_pairs, day_pair_wins = Counter(), Counter()
        for row in rows:
            leader_1, leader_2, outcome = row["leader_1"], row["leader_2"], row["label"]
            for leader, won in ((leader_1, outcome), (leader_2, 1 - outcome)):
                day_games[leader] += 1
                day_wins[leader] += won
            day_pairs[tuple(sorted((leader_1, leader_2)))] += 1
            if leader_1 != leader_2:
                day_pair_wins[leader_1, leader_2] += outcome
                day_pair_wins[leader_2, leader_1] += 1 - outcome
        self.games.update(day_games)
        self.wins.update(day_wins)
        self.pair_games.update(day_pairs)
        self.pair_wins.update(day_pair_wins)
        self.recent_games.update(day_games)
        self.recent_wins.update(day_wins)
        self.recent_pair_games.update(day_pairs)
        self.recent_pair_wins.update(day_pair_wins)
        self._recent_days.append((day, day_games, day_wins, day_pairs, day_pair_wins))


def _by_day(matches: Iterable[dict]) -> Iterator[tuple[date, list[dict]]]:
    ordered = sorted(matches, key=lambda row: row["date"])
    for day_text, day_matches in groupby(ordered, key=lambda row: row["date"]):
        yield date.fromisoformat(day_text), list(day_matches)


def compute_features(matches: Iterable[dict]) -> Iterator[dict]:
    """Yield one row per match, updating history only after all events of a date."""
    history = MatchHistory()
    for day, rows in _by_day(matches):
        history._expire(day)
        for row in rows:
            yield {**row, **history.features(row["leader_1"], row["leader_2"])}
        history._add_day(day, rows)


def build_history(matches: Iterable[dict], as_of: date) -> MatchHistory:
    """Prepare one reusable snapshot of results dated strictly before as_of."""
    history = MatchHistory()
    for day, rows in _by_day(matches):
        if day >= as_of:
            break
        history._expire(day)
        history._add_day(day, rows)
    # The last tournament can be weeks before the forecast.
    history._expire(as_of)
    return history

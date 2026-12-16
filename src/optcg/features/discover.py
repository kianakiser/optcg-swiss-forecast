"""Find candidate IDs on a Limitless completed-tournaments page.

The caller records the listing URL and hash. Discovery does not establish the game's
format or eligibility: new IDs still need the project's approval checks.
"""

from collections.abc import Callable
from html.parser import HTMLParser
from datetime import date
import hashlib
import re
from urllib.parse import urlsplit

from requests import Response


class CompletedTable(HTMLParser):
    def __init__(self):
        super().__init__()
        self.table_depth = 0
        self.found_table = False
        self.records = {}
        self.row = {}
        self.needs_link = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "table":
            if self.table_depth:
                self.table_depth += 1
            elif "completed-tournaments" in (attrs.get("class") or "").split():
                self.table_depth = 1
                self.found_table = True
        if tag == "tr" and self.table_depth:
            self.check_row()
            self.row = {key[5:]: value for key, value in attrs.items() if key.startswith("data-")}
            self.needs_link = "date" in self.row
        if tag != "a" or not self.table_depth:
            return
        link = urlsplit(attrs.get("href") or "")
        if link.netloc not in ("", "play.limitlesstcg.com") or link.scheme not in ("", "https"):
            return
        match = re.fullmatch(r"/tournament/([0-9a-f]{24})/(?:standings|details)/?", link.path)
        if match:
            self.needs_link = False
            self.records[match[1]] = {**self.row, "id": match[1]}

    def check_row(self):
        if self.needs_link:
            raise ValueError("Completed tournament row has no recognised link")
        self.row = {}

    def handle_endtag(self, tag):
        if tag == "tr" and self.table_depth:
            self.check_row()
        if tag == "table" and self.table_depth:
            self.table_depth -= 1
            if not self.table_depth:
                self.check_row()


def completed_records(html: str) -> dict[str, dict]:
    """Read the table once and keep one record per event in page order."""
    parser = CompletedTable()
    parser.feed(html)
    parser.close()
    if not parser.found_table or parser.table_depth:
        raise ValueError("Completed tournament table missing or incomplete")
    return parser.records


def completed_candidates(fetch: Callable[[str], Response], start: date,
                         end: date) -> tuple[list[dict], list[str]]:
    """Walk every page of each calendar month, retaining completion evidence."""
    month = start.replace(day=1)
    candidates, pages = {}, []
    while month <= end:
        page, seen = 1, set()
        while True:
            url = ("https://play.limitlesstcg.com/tournaments/completed"
                   f"?game=OP&time={month:%Y-%m}&page={page}")
            response = fetch(url)
            records = completed_records(response.text)
            if records and records.keys() <= seen:
                raise ValueError("Discovery repeated a page; refusing incomplete backfill")
            page_hash = hashlib.sha256(response.text.encode()).hexdigest()
            for event_id, record in records.items():
                day = date.fromisoformat(record["date"][:10])
                if day.replace(day=1) != month:
                    raise ValueError("Discovery ignored the requested month")
                if start <= day <= end:
                    candidates[event_id] = {**record, "completion_url": url,
                                            "completion_sha256": page_hash}
            pages.append(url)
            seen.update(records)
            if not records:
                break
            page += 1
        month = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
    return list(candidates.values()), pages

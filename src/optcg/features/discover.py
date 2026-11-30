"""Find candidate IDs on a Limitless completed-tournaments page.

The caller fetches and retains the page. Discovery does not establish the game's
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
        self.ids = {}
        self.records = {}
        self.row = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "table":
            if self.table_depth:
                self.table_depth += 1
            elif "completed-tournaments" in (attrs.get("class") or "").split():
                self.table_depth = 1
                self.found_table = True
        if tag == "tr" and self.table_depth:
            self.row = {key[5:]: value for key, value in attrs.items() if key.startswith("data-")}
        if tag != "a" or not self.table_depth:
            return
        link = urlsplit(attrs.get("href") or "")
        if link.netloc not in ("", "play.limitlesstcg.com") or link.scheme not in ("", "https"):
            return
        match = re.fullmatch(r"/tournament/([0-9a-f]{24})/(?:standings|details)/?", link.path)
        if match:
            self.ids[match[1]] = None
            self.records[match[1]] = {"id": match[1], **self.row}

    def handle_endtag(self, tag):
        if tag == "table" and self.table_depth:
            self.table_depth -= 1


def completed_event_ids(html: str) -> list[str]:
    """Return unique candidate IDs in page order; reject a missing or broken table."""
    parser = CompletedTable()
    parser.feed(html)
    parser.close()
    if not parser.found_table or parser.table_depth:
        raise ValueError("Completed tournament table missing or incomplete; check the saved page")
    return list(parser.ids)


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
            ids = completed_event_ids(response.text)
            if ids and set(ids) <= seen:
                raise ValueError("Discovery repeated a page; refusing incomplete backfill")
            parser = CompletedTable()
            parser.feed(response.text)
            for event_id in ids:
                record = parser.records[event_id]
                day = date.fromisoformat(record["date"][:10])
                if day.replace(day=1) != month:
                    raise ValueError("Discovery ignored the requested month")
                if start <= day <= end:
                    candidates[event_id] = {**record, "completion_url": url,
                                            "completion_sha256": hashlib.sha256(response.text.encode()).hexdigest()}
            pages.append(url)
            seen.update(ids)
            if not ids:
                break
            page += 1
        month = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
    return list(candidates.values()), pages

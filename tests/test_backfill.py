from datetime import date
from types import SimpleNamespace

import pytest

from optcg.features.discover import completed_candidates


def listing(event_id=None, day="2024-09-01"):
    body = (f'<tr data-date="{day}T00:00:00Z" data-players="32">'
            f'<td><a href="/tournament/{event_id}/standings">event</a></td></tr>') if event_id else ''
    return SimpleNamespace(text='<table class="completed-tournaments">' + body + '</table>')


def test_backfill_reads_every_page_even_when_a_page_has_fewer_than_25_ids():
    calls = []
    pages = iter([listing('1' * 24), listing('2' * 24), listing(),
                  listing('3' * 24, '2024-10-01'), listing()])
    def fetch(url):
        calls.append(url)
        return next(pages)
    events, urls = completed_candidates(fetch, date(2024, 9, 1), date(2024, 10, 1))
    assert [e['id'] for e in events] == ['1' * 24, '2' * 24, '3' * 24]
    assert urls == calls and len(calls) == 5
    assert 'time=2024-09&page=3' in calls[2]
    assert 'time=2024-10&page=1' in calls[3]
    assert all(e['completion_url'] for e in events)


def test_ignored_page_or_month_is_reported_instead_of_claiming_complete_backfill():
    with pytest.raises(ValueError, match='repeated'):
        completed_candidates(lambda _: listing('1' * 24), date(2024, 9, 1), date(2024, 9, 30))
    with pytest.raises(ValueError, match='month'):
        completed_candidates(lambda _: listing('1' * 24, '2025-01-01'), date(2024, 9, 1), date(2024, 9, 30))

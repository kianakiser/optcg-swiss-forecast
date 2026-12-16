import pytest

from optcg.features.discover import completed_records


FIRST = "111111111111111111111111"
SECOND = "222222222222222222222222"


def table(body):
    # This table class was checked on the public completed-event page.
    return f'<table class="striped completed-tournaments">{body}</table>'


def test_only_completed_table_links_are_used_and_duplicates_keep_page_order():
    html = f'<a href="/tournament/{SECOND}/standings">outside table</a>' + table(
        f'<a href="/tournament/{FIRST}/standings">date</a>'
        f'<a href="/tournament/{FIRST}/details">same event</a>'
        f'<a href="https://play.limitlesstcg.com/tournament/{SECOND}/standings?view=all">next</a>'
    )
    assert list(completed_records(html)) == [FIRST, SECOND]


def test_other_hosts_paths_and_malformed_ids_are_ignored():
    html = table(
        f'<a href="https://other.example/tournament/{FIRST}/standings">external</a>'
        f'<a href="/tournament/{FIRST}/player/someone">player</a>'
        '<a href="/tournament/not-an-id/standings">invalid</a>'
    )
    assert completed_records(html) == {}


@pytest.mark.parametrize("html", ["<html>Service unavailable</html>", table("")[:-8]])
def test_missing_or_incomplete_completed_table_fails_instead_of_claiming_no_events(html):
    with pytest.raises(ValueError, match="missing or incomplete"):
        completed_records(html)


def test_a_complete_empty_table_is_valid():
    assert completed_records(table("")) == {}


def test_dated_row_with_changed_link_format_fails_even_on_a_partly_readable_page():
    html = table(f'<tr data-date="2026-11-10"><td><a href="/tournament/{FIRST}/details">ok</a></td></tr>'
                 f'<tr data-date="2026-11-10"><td><a href="/event/{SECOND}">unknown</a></td></tr>')
    with pytest.raises(ValueError, match="no recognised link"):
        completed_records(html)


def test_link_id_takes_precedence_over_unrelated_row_metadata():
    html = table(f'<tr data-id="{SECOND}" data-date="2026-11-10">'
                 f'<td><a href="/tournament/{FIRST}/standings">event</a></td></tr>')
    assert completed_records(html)[FIRST]["id"] == FIRST

import pytest

from optcg.features.admission import decide
from test_run import source


STANDARD = '<table><tr class="format"><td>Standard format</td></tr></table>'


def test_clear_completed_standard_event_is_admitted_but_unclear_format_waits():
    details = source()["details"]
    assert decide(details, STANDARD)[0] == "approved"
    assert decide(details, '<tr class="format"><td>Custom format</td></tr>')[0] == "pending"
    assert decide({**details, "specialRules": ["custom"]}, STANDARD)[0] == "pending"


@pytest.mark.parametrize("changes", [
    {"name": "3v3 Standard Cup"}, {"name": "Team Championship"},
    {"players": 31}, {"game": "PTCG"}, {"format": "EXTRA"},
    {"phases": [{"phase": 1, "type": "SINGLE_BRACKET"}]},
])
def test_out_of_scope_events_have_an_exclusion_reason(changes):
    status, reason = decide({**source()["details"], **changes}, STANDARD)
    assert status == "excluded" and reason


def test_ambiguous_team_wording_stays_pending():
    assert decide(source()["details"], STANDARD + '<p>Team side event</p>')[0] == "pending"

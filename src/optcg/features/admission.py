"""Apply a conservative, recorded eligibility policy to completed listings."""

from html.parser import HTMLParser
import re

from optcg.features.ingest_one import OutOfScope, check_tournament


class FormatRow(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_format = False
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag == "tr" and "format" in dict(attrs).get("class", "").split():
            self.in_format = True

    def handle_data(self, text):
        if self.in_format:
            self.text.append(text)

    def handle_endtag(self, tag):
        if tag == "tr":
            self.in_format = False


def decide(details: dict, html: str) -> tuple[str, str]:
    """Caller must supply evidence from the completed-tournaments listing.

    Policy: a normal Standard-format event without team/custom indicators is
    treated as individual play. This is source categorisation, not proof that
    an organiser accurately described their event. Ambiguous cases stay pending.
    """
    name = details.get("name")
    if not isinstance(name, str) or not name.strip():
        return "pending", "Missing tournament name, cannot check for team play"
    team = r"\b(?:teams?|trios|3\s*(?:v(?:s)?\.?|x)\s*3)\b"
    parser = FormatRow()
    parser.feed(html)
    format_text = " ".join(parser.text).strip()
    if re.search(team, name + " " + format_text, re.I):
        return "excluded", "Team/3v3 event"
    try:
        check_tournament(details, confirmed_completed=True)
    except OutOfScope as error:
        return "excluded", str(error)
    except (ValueError, KeyError, TypeError) as error:
        return "pending", f"Incomplete or invalid tournament details: {error}"
    if details.get("format") not in (None, "STANDARD"):
        return "excluded", "Not Standard format"
    if details.get("specialRules") or details.get("bannedCards") or details.get("multideck"):
        return "pending", "Custom rules require review"
    if format_text != "Standard format":
        return "pending", "Public format row does not establish Standard format"
    if re.search(team, html, re.I):
        return "pending", "Team wording outside the format row requires review"
    return "approved", "Completed listing + public Standard format + no team/custom indicators"

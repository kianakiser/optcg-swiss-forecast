"""Optional display labels for the picker. Run once at image build, never on a forecast."""

from io import BytesIO
import json
from pathlib import Path
import re
import tarfile

import requests

# English card list, https://github.com/buhbbl/punk-records (25 December 2026).
VERSION = "b093efc701d65e999e010bdbc0d69475ac740aeb"
CACHE = Path.home() / ".cache" / "optcg-swiss-forecast" / f"leaders-{VERSION}.json"


def display_labels(archive: bytes) -> dict:
    """Read only the English pack JSON in memory. Omit alternate artwork and card text."""
    labels = {}
    with tarfile.open(fileobj=BytesIO(archive), mode="r:gz") as packs:
        for pack in packs:
            if not pack.isfile() or not re.fullmatch(r"[^/]+/english/data/\d+\.json", pack.name):
                continue
            for card in json.load(packs.extractfile(pack)):
                key = card["id"]
                if card["category"] == "Leader" and re.fullmatch(r"[A-Z0-9]+-\d+", key):
                    labels[key] = {"name": card["name"], "colors": "/".join(card["colors"])}
    if not labels:
        raise ValueError("No English Leader labels found")
    return labels


def read_labels() -> dict:
    # A plain local checkout still works with IDs, including newly released cards.
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


if __name__ == "__main__":
    response = requests.get(f"https://codeload.github.com/buhbbl/punk-records/tar.gz/{VERSION}", timeout=45)
    response.raise_for_status()
    labels = display_labels(response.content)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(labels, sort_keys=True), encoding="utf-8")
    print(f"Prepared {len(labels)} Leader labels.")

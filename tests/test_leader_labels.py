from io import BytesIO
import json
import tarfile

from optcg.inference import labels


def test_only_english_leaders_appear_in_the_picker():
    cards = [
        {"id": "OP01-001", "category": "Leader", "name": "Zoro", "colors": ["Red"], "effect": "unused"},
        {"id": "OP01-001_p1", "category": "Leader"},
        {"id": "OP01-004", "category": "Character"},
        {"id": "OP01-003", "category": "Leader", "name": "Luffy", "colors": ["Red", "Green"]},
    ]
    raw = BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as archive:
        for language, content in [("english", cards), ("japanese", [{"unrelated": True}])]:
            file = tarfile.TarInfo(f"cards/{language}/data/569101.json")
            data = json.dumps(content).encode()
            file.size = len(data)
            archive.addfile(file, BytesIO(data))
    assert labels.display_labels(raw.getvalue()) == {
        "OP01-001": {"name": "Zoro", "colors": "Red"},
        "OP01-003": {"name": "Luffy", "colors": "Red/Green"},
    }


def test_lookup_is_optional(monkeypatch, tmp_path):
    path = tmp_path / "cards.json"
    monkeypatch.setattr(labels, "CACHE", path)
    assert labels.read_labels() == {}
    path.write_text("incomplete")
    assert labels.read_labels() == {}

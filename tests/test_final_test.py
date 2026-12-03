import json

import joblib
import pytest

from optcg.features.store import prepare_frame
from optcg.training import final_test
from optcg.training.model import MODEL_SETTINGS, fit_model


def rows_for(days):
    rows = [
        dict(tournament_id=f"synthetic-{day}", date=day, phase=1, round=1,
             table=table, leader_1="A", leader_2="B", label=table % 2)
        for day in days for table in range(1, 5)
    ]
    return prepare_frame(rows).assign(source_fetched_at="2031-05-01T00:00:00Z")


def test_review_does_not_read_labels_and_score_requires_the_exact_frozen_inputs(tmp_path, monkeypatch):
    protocol = tmp_path / "protocol.json"
    protocol.write_text(json.dumps({
        "train_before": "2031-01-01", "validation_before": "2031-02-01",
        "final_test_start": "2031-02-01", "final_test_end_exclusive": "2031-05-01",
        "practical_gain_over_leader": .0025, "settings": MODEL_SETTINGS,
    }))
    monkeypatch.setattr(final_test, "PROTOCOL", protocol)
    train = rows_for(["2030-12-15"])
    heldout = rows_for(["2031-02-04", "2031-03-06", "2031-04-08"])
    snapshot, development = tmp_path / "test.csv", tmp_path / "development.csv"
    model, ablation = tmp_path / "model.joblib", tmp_path / "ablation.joblib"
    train.to_csv(development, index=False)
    monkeypatch.setattr(final_test, "DEVELOPMENT_SHA256", final_test.sha256(development))
    joblib.dump(fit_model(train), model)
    final_test.make_ablation(development, ablation)

    def review():
        return final_test.review_manifest(snapshot, model, ablation, development, "synthetic", "synthetic-v0")

    heldout.iloc[:-4].to_csv(snapshot, index=False)
    with pytest.raises(ValueError, match="every month"):
        review()
    heldout.assign(label="sealed").to_csv(snapshot, index=False)
    assert review()["matches"] == 12
    assert not (tmp_path / "result").exists()

    heldout.to_csv(snapshot, index=False)
    manifest_path = tmp_path / "review.json"
    manifest_path.write_text(json.dumps(review()))
    approved = final_test.sha256(manifest_path)
    inputs = (snapshot, model, ablation, development)
    with pytest.raises(ValueError, match="approved checksum"):
        final_test.score_final(manifest_path, "wrong", *inputs)
    heldout.assign(label=1 - heldout["label"]).to_csv(snapshot, index=False)
    with pytest.raises(ValueError, match="changed after review"):
        final_test.score_final(manifest_path, approved, *inputs)
    assert not (tmp_path / "result").exists()

    heldout.to_csv(snapshot, index=False)
    result = final_test.score_final(manifest_path, approved, *inputs)
    report = json.loads((result / "metrics.json").read_text())
    assert set(report["scores"]) == set(final_test.RULES)
    assert report["scores"]["constant"]["brier"] == .25
    assert report["nonmirror_matches"] == 12
    with pytest.raises(FileExistsError):
        final_test.score_final(manifest_path, approved, *inputs)

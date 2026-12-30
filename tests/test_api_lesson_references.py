import json
from pathlib import Path

from fastapi.testclient import TestClient

from lele_manager.api import server


def test_lexical_reference_options_need_no_classifier(tmp_path: Path, monkeypatch) -> None:
    data = tmp_path / "lessons.jsonl"
    records = [
        {"id": "one", "title": "Shared title", "topic": "single-topic", "editorial_code": "STC-001", "date": "2026-01-01", "text": "First lesson", "source": "note"},
        {"id": "two", "title": "Shared title", "topic": "single-topic", "date": "2026-01-02", "text": "Second lesson", "lifecycle": "archived"},
        {"id": "three", "title": "Other", "topic": "single-topic", "editorial_code": "STC-003", "text": "Third lesson"},
    ]
    data.write_text("\n".join(json.dumps(row) for row in records) + "\n", encoding="utf-8")
    monkeypatch.setattr(server, "DATA_PATH", data)
    monkeypatch.setattr(server, "MODEL_PATH", tmp_path / "missing.joblib")
    client = TestClient(server.app)
    def lookup(**body):
        response = client.post("/lesson-references", json=body)
        assert response.status_code == 200, response.text
        return response.json()

    coincident = lookup(q="shared ti")
    assert [row["id"] for row in coincident] == ["one", "two"]
    assert coincident[0]["editorial_code"] == "STC-001"
    assert coincident[1]["editorial_code"] is None
    assert coincident[0]["preview"] == "First lesson"
    assert coincident[1]["date"] == "2026-01-02"
    assert [row["id"] for row in lookup(q="stc-003")] == ["three"]
    assert len(lookup(q="single-top")) == 3
    assert [row["id"] for row in lookup(q="shared", exclude_ids=["one"], limit=1)] == ["two"]
    assert [row["id"] for row in lookup(ids=["three", "missing"])] == ["three"]
    assert lookup(q="not present") == []
    assert not (tmp_path / "missing.joblib").exists()
    assert client.post("/lesson-references", json={"limit": 51}).status_code == 422

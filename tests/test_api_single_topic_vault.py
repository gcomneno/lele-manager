import json
from pathlib import Path

from fastapi.testclient import TestClient

from lele_manager.api import server


def test_topic_model_states_and_lexical_fallback(tmp_path: Path, monkeypatch) -> None:
    data = tmp_path / "lessons.jsonl"
    model = tmp_path / "topic-model.joblib"
    monkeypatch.setattr(server, "DATA_PATH", data)
    monkeypatch.setattr(server, "MODEL_PATH", model)
    client = TestClient(server.app)
    assert client.get("/health").json()["topic_model_state"] == "not-trainable"

    def write(topics: list[str]) -> None:
        data.write_text("\n".join(json.dumps({
            "id": str(index), "title": f"Lesson {index}", "text": f"common lesson fixtures {index}", "topic": topic,
        }) for index, topic in enumerate(topics)) + "\n", encoding="utf-8")

    def search() -> list[dict]:
        response = client.post("/lessons/search", json={"q": "common"})
        assert response.status_code == 200, response.text
        return response.json()

    write(["single", "single"])
    health = client.get("/health").json()
    assert health["topic_training_state"] == "not-needed"
    assert health["topic_model_state"] == "not-needed"
    assert not health["has_model"]
    assert client.get("/lessons").status_code == 200
    assert client.get("/stats/summary").status_code == 200
    assert client.get("/editor/metadata-options").status_code == 200
    assert len(search()) == 2
    assert all(result["semantic_available"] is False for result in search())
    assert client.post("/train/topic").status_code == 400
    assert not model.exists()

    write(["single", "other", "other"])
    health = client.get("/health").json()
    assert health["topic_training_state"] == "trainable"
    assert health["topic_model_state"] == "missing"
    trained = client.post("/train/topic")
    assert trained.status_code == 200, trained.text
    assert client.get("/health").json()["topic_model_state"] == "ready"
    assert len(search()) == 3

    # Health polling never deserializes a newly present artifact. Actual model
    # usage classifies a broken one and lexical retrieval degrades gracefully.
    model.write_bytes(b"not a joblib model")
    assert client.get("/health").json()["topic_model_state"] == "present"
    assert len(search()) == 3
    assert all(result["semantic_available"] is False for result in search())
    assert client.get("/health").json()["topic_model_state"] == "invalid"
    assert client.post("/train/topic").status_code == 200
    assert client.get("/health").json()["topic_model_state"] == "ready"


def test_refresh_import_succeeds_when_single_topic_training_is_skipped(tmp_path: Path, monkeypatch) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "one.md").write_text("---\nid: one\ntopic: single\ntitle: First\n---\nCommon lesson body.\n", encoding="utf-8")
    data = tmp_path / "lessons.jsonl"
    model = tmp_path / "topic-model.joblib"
    monkeypatch.setenv("LELE_VAULT_DIR", str(vault))
    monkeypatch.setattr(server, "DATA_PATH", data)
    monkeypatch.setattr(server, "MODEL_PATH", model)
    response = TestClient(server.app).post("/ops/refresh?train=true")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["import_result"]["n_lessons"] == 1
    assert payload["train_result"] is None
    assert payload["training_skipped"] == "not-needed"
    assert not model.exists()

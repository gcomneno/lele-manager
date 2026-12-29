import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lele_manager.api import server


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


@pytest.fixture()
def client(tmp_path: Path):
    data_path = tmp_path / "lele.jsonl"
    server.DATA_PATH = data_path
    c = TestClient(server.app)
    yield c, data_path
    server.DATA_PATH = None


def test_get_lessons_text_filter_does_not_match_nan_string(client):
    c, data_path = client
    _write_jsonl(
        data_path,
        [
            {"id": "1", "text": None, "topic": None, "source": None, "importance": None, "tags": None, "date": None, "created_at": None, "title": None},
            {"id": "2", "text": "banana", "topic": None, "source": None, "importance": 3, "tags": None, "date": "2025-01-01", "created_at": "2025-01-01T00:00:00+00:00", "title": None},
        ],
    )

    r = c.get("/lessons", params={"q": "an", "limit": 50})
    assert r.status_code == 200
    ids = [x["id"] for x in r.json()]
    assert ids == ["2"]


def test_post_lessons_search_text_filter_does_not_match_nan_string(client):
    c, data_path = client
    _write_jsonl(
        data_path,
        [
            {"id": "1", "text": None, "topic": None, "source": None, "importance": None, "tags": None, "date": None, "created_at": None, "title": None},
            {"id": "2", "text": "banana", "topic": None, "source": None, "importance": 3, "tags": None, "date": "2025-01-01", "created_at": "2025-01-01T00:00:00+00:00", "title": None},
        ],
    )

    r = c.post("/lessons/search", json={"q": "an", "limit": 50})
    assert r.status_code == 200
    ids = [x["id"] for x in r.json()]
    assert ids == ["2"]


def test_post_lessons_search_deterministic_ordering_importance_created_at_id(client):
    c, data_path = client
    _write_jsonl(
        data_path,
        [
            {"id": "a", "text": "A", "topic": None, "source": None, "importance": 5, "tags": None, "date": "2025-01-01", "created_at": "2025-01-01T00:00:00+00:00", "title": None},
            {"id": "b", "text": "B", "topic": None, "source": None, "importance": 5, "tags": None, "date": "2026-01-01", "created_at": "2026-01-01T00:00:00+00:00", "title": None},
            {"id": "c", "text": "C", "topic": None, "source": None, "importance": 4, "tags": None, "date": "2027-01-01", "created_at": "2027-01-01T00:00:00+00:00", "title": None},
            {"id": "d", "text": "D", "topic": None, "source": None, "importance": 5, "tags": None, "date": None, "created_at": None, "title": None},
        ],
    )

    r = c.post("/lessons/search", json={"limit": 10})
    assert r.status_code == 200
    ids = [x["id"] for x in r.json()]
    # importance DESC, created_at DESC, id ASC (created_at missing last among same importance) (date missing last among same importance)
    assert ids == ["b", "a", "d", "c"]


def test_formatted_search_is_safe_and_scoped_to_active_vault(tmp_path, monkeypatch):
    from lele_manager.core.vault import import_vault_to_jsonl, write_lesson_markdown
    from lele_manager.core.vault_registry import VaultRegistryStore

    first_root, second_root = tmp_path / "a", tmp_path / "b"
    first_root.mkdir()
    second_root.mkdir()
    monkeypatch.setenv("LELE_VAULT_DIR", str(first_root))
    monkeypatch.setenv("LELE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LELE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(server, "DATA_PATH", None)
    monkeypatch.setattr(server, "MODEL_PATH", None)
    store = VaultRegistryStore()
    first = store.bootstrap()
    second = store.register("B", second_root)

    for item, marker in ((first, "Alpha"), (second, "Beta")):
        context = store.context_for(item)
        write_lesson_markdown(
            context.vault_dir, lesson_id="shared/format", body=f"{marker} **Banana** [draft]",
            topic="test", source="note", importance=3, tags=[], date="2026-01-01",
        )
        write_lesson_markdown(
            context.vault_dir, lesson_id="shared/other", body="Other text",
            topic="test", source="note", importance=3, tags=[], date="2026-01-01",
        )
        import_vault_to_jsonl(context.vault_dir, context.projection_path)

    client = TestClient(server.app, raise_server_exceptions=False)
    for item, marker in ((first, "Alpha"), (second, "Beta")):
        store.activate(item.id)
        for query in ("**banana**", "[draft]"):
            legacy = client.get("/lessons", params={"q": query})
            browse = client.post("/lessons/search", json={"q": query})
            for response in (legacy, browse):
                assert response.status_code == 200, response.text
                assert [result["id"] for result in response.json()] == ["shared/format"]
                assert marker in response.json()[0]["text"]
        # Regex syntax is ordinary literal text, not a match-all operator.
        wildcard = client.get("/lessons", params={"q": ".*"})
        assert wildcard.status_code == 200
        assert wildcard.json() == []

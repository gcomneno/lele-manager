from __future__ import annotations

import errno
import multiprocessing
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

from lele_manager.adapters.canonical_markdown_vault import FilesystemCanonicalMarkdownVault
from lele_manager.api import server
from lele_manager.application.candidate_approval import (
    CanonicalLessonSpec,
    CanonicalPathCollisionError,
    VaultWriteOutcome,
)
from lele_manager.application.lesson_writing import read_canonical_lesson_snapshot
from lele_manager.cli.import_from_dir import parse_markdown_with_frontmatter
from lele_manager.composition import projection_store
from lele_manager.core import vault_snapshot
from lele_manager.core.lesson_revision_history import canonical_fingerprint
from lele_manager.core.vault import write_lesson_markdown
from lele_manager.core.vault_filesystem import owned_tree_files
from lele_manager.core.vault_registry import ActiveVaultContext, VaultRegistryStore


BASE_ID = "synthetic/2026-12-27.lesson"


@pytest.fixture
def context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ActiveVaultContext:
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("LELE_VAULT_DIR", str(vault))
    monkeypatch.setenv("LELE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LELE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(server, "DATA_PATH", None)
    monkeypatch.setattr(server, "MODEL_PATH", None)
    monkeypatch.setattr(server, "DUPLICATE_DECISIONS_PATH", tmp_path / "decisions.json")
    store = VaultRegistryStore()
    store.bootstrap()
    return store.context()


def payload(**changes: object) -> dict[str, object]:
    return {
        "text": "First body.",
        "topic": "synthetic",
        "date": "2026-12-27",
        "title": "First title",
        **changes,
    }


def canonical_bytes(context: ActiveVaultContext) -> dict[str, bytes]:
    return {
        path.relative_to(context.vault_dir).as_posix(): path.read_bytes()
        for path in context.vault_dir.rglob("*.md")
    }


def seed(context: ActiveVaultContext, lesson_id: str, **changes: Any) -> Path:
    return write_lesson_markdown(
        context.vault_dir,
        **{
            "lesson_id": lesson_id,
            "body": "Existing synthetic lesson.",
            "topic": "synthetic",
            "source": "note",
            "importance": 3,
            "tags": [],
            "date": "2026-12-27",
            **changes,
        },
    )


@pytest.mark.parametrize(
    ("title", "text"),
    [
        ("First title", "First body."),
        ("First title", "Different body."),
        ("Different title", "Different body."),
    ],
)
def test_automatic_creates_preserve_bytes_and_are_both_recoverable(
    context: ActiveVaultContext, title: str, text: str
) -> None:
    client = TestClient(server.app)
    first = client.post("/vault/lessons", json=payload())
    assert first.status_code == 201, first.text
    assert first.json()["id"] == BASE_ID
    original = canonical_bytes(context)

    second = client.post("/vault/lessons", json=payload(title=title, text=text))
    assert second.status_code == 201, second.text
    assert second.json()["id"] == f"{BASE_ID}-2"
    assert (context.vault_dir / f"{BASE_ID}.md").read_bytes() == original[f"{BASE_ID}.md"]
    assert len(canonical_bytes(context)) == 2
    assert projection_store(context.projection_path).snapshot().statistics.lesson_count == 2

    # Recover both from Markdown alone, without repeating either creation.
    context.projection_path.unlink()
    server._sync_vault_import(context, write_missing_frontmatter=False)
    for lesson_id, expected in ((BASE_ID, "First body."), (f"{BASE_ID}-2", text)):
        detail = client.get(f"/lessons/{lesson_id}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["text"] == expected
    assert (context.vault_dir / f"{BASE_ID}.md").read_bytes() == original[f"{BASE_ID}.md"]


def test_extends_uses_allocated_source_identity(context: ActiveVaultContext) -> None:
    client = TestClient(server.app)
    first = client.post("/vault/lessons", json=payload())
    assert first.status_code == 201, first.text
    before = canonical_bytes(context)

    second = client.post(
        "/vault/lessons",
        json=payload(text="An extension.", relationships={"extends": [BASE_ID]}),
    )

    assert second.status_code == 201, second.text
    assert second.json()["id"] == f"{BASE_ID}-2"
    snapshot = read_canonical_lesson_snapshot(
        vault_dir=context.vault_dir, lesson_id=f"{BASE_ID}-2"
    )
    assert snapshot.relationships == {"extends": (BASE_ID,)}
    assert (context.vault_dir / f"{BASE_ID}.md").read_bytes() == before[f"{BASE_ID}.md"]


@pytest.mark.parametrize("explicit", [False, True])
def test_genuine_self_reference_is_rejected_without_mutation(
    context: ActiveVaultContext, explicit: bool
) -> None:
    response = TestClient(server.app).post(
        "/vault/lessons",
        json=payload(
            **({"id": BASE_ID} if explicit else {}),
            relationships={"extends": [BASE_ID]},
        ),
    )
    assert response.status_code == 400, response.text
    assert "must not reference the lesson itself" in response.json()["detail"]
    assert canonical_bytes(context) == {}
    assert not context.projection_path.exists()


@pytest.mark.parametrize("elsewhere", [False, True])
def test_explicit_occupied_identity_or_destination_conflicts(
    context: ActiveVaultContext, elsewhere: bool
) -> None:
    if elsewhere:
        seed(context, BASE_ID, relative_path="synthetic/elsewhere.md")
    else:
        seed(context, "legacy-occupant", relative_path=f"{BASE_ID}.md")
    before = canonical_bytes(context)

    response = TestClient(server.app).post(
        "/vault/lessons", json=payload(id=BASE_ID, text="Must not replace.")
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "lesson_create_conflict"
    assert canonical_bytes(context) == before
    assert not context.projection_path.exists()


@pytest.mark.parametrize(
    "lesson_id",
    [
        "legacy-id",
        "other/topic",
        "/synthetic/absolute",
        "synthetic/../escape",
        "synthetic//empty",
        "synthetic/./dot",
        "synthetic/trailing/",
        r"synthetic\windows",
        "C:/synthetic/drive",
        "synthetic/control\nname",
    ],
)
def test_new_noncanonical_explicit_id_is_rejected(
    context: ActiveVaultContext, lesson_id: str
) -> None:
    original = seed(context, "synthetic/original")
    before = original.read_bytes()

    response = TestClient(server.app).post("/vault/lessons", json=payload(id=lesson_id))

    assert response.status_code == 400, response.text
    assert canonical_bytes(context) == {"synthetic/original.md": before}
    assert not context.projection_path.exists()


@pytest.mark.parametrize("topic", [" ", ".", "..", "a/b", r"a\b", "C:"])
def test_automatic_identity_rejects_unsafe_topic(
    context: ActiveVaultContext, topic: str
) -> None:
    response = TestClient(server.app).post("/vault/lessons", json=payload(topic=topic))
    assert response.status_code == 400, response.text
    assert canonical_bytes(context) == {}
    assert not context.projection_path.exists()


def test_legacy_read_and_revisioned_update_keep_identity_and_path(
    context: ActiveVaultContext,
) -> None:
    path = seed(context, "legacy-id", relative_path="synthetic/legacy.md")
    before = path.read_bytes()
    server._sync_vault_import(context, write_missing_frontmatter=False)
    client = TestClient(server.app)

    rejected = client.post("/vault/lessons", json=payload(id="legacy-id"))
    assert rejected.status_code == 400, rejected.text
    assert path.read_bytes() == before
    detail = client.get("/lessons/legacy-id")
    assert detail.status_code == 200, detail.text
    token = detail.json()["canonical_revision"]

    updated = client.put(
        "/lessons/legacy-id",
        json=payload(text="Intentional revisioned replacement.", expected_revision=token),
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["id"] == "legacy-id"
    assert set(canonical_bytes(context)) == {"synthetic/legacy.md"}
    assert b"Intentional revisioned replacement." in path.read_bytes()
    history = client.get("/lesson-history", params={"lesson_id": "legacy-id"})
    assert history.status_code == 200, history.text
    assert [item["action"] for item in history.json()["revisions"]] == ["baseline", "edit"]

    current = path.read_bytes()
    stale = client.put(
        "/lessons/legacy-id", json=payload(text="Stale.", expected_revision=token)
    )
    assert stale.status_code == 409, stale.text
    assert path.read_bytes() == current


def test_automatic_allocation_skips_paths_suffixes_and_ids_elsewhere(
    context: ActiveVaultContext,
) -> None:
    seed(context, BASE_ID, relative_path="synthetic/elsewhere.md")
    seed(context, "legacy-occupant", relative_path=f"{BASE_ID}-2.md")
    seed(context, f"{BASE_ID}-4")
    before = canonical_bytes(context)

    response = TestClient(server.app).post("/vault/lessons", json=payload())

    assert response.status_code == 201, response.text
    assert response.json()["id"] == f"{BASE_ID}-3"
    for relative_path, original in before.items():
        assert (context.vault_dir / relative_path).read_bytes() == original


def test_automatic_allocation_is_bounded(
    context: ActiveVaultContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_AUTOMATIC_CREATE_ATTEMPTS", 2)
    seed(context, BASE_ID)
    seed(context, f"{BASE_ID}-2")
    before = canonical_bytes(context)

    response = TestClient(server.app).post("/vault/lessons", json=payload())

    assert response.status_code == 409, response.text
    assert canonical_bytes(context) == before
    assert not context.projection_path.exists()


def test_create_does_not_inherit_metadata_or_repair_unrelated_markdown(
    context: ActiveVaultContext,
) -> None:
    first = seed(
        context,
        BASE_ID,
        lifecycle="archived",
        reviewed_at="2026-12-01",
        review_interval_days=7,
        provenance={"synthetic": True},
    )
    incomplete = context.vault_dir / "synthetic" / "incomplete.md"
    incomplete.write_bytes(b"# Unrelated incomplete Markdown\r\n\r\nKeep exact bytes.\r\n")
    before = canonical_bytes(context)

    response = TestClient(server.app).post("/vault/lessons", json=payload())

    assert response.status_code == 201, response.text
    assert response.json()["id"] == f"{BASE_ID}-2"
    assert response.json()["lifecycle"] == "active"
    assert response.json()["reviewed_at"] is None
    assert response.json()["review_interval_days"] is None
    for path in (first, incomplete):
        assert path.read_bytes() == before[path.relative_to(context.vault_dir).as_posix()]
    frontmatter, _ = parse_markdown_with_frontmatter(
        (context.vault_dir / f"{BASE_ID}-2.md").read_text(encoding="utf-8")
    )
    assert "provenance" not in frontmatter
    assert "lifecycle" not in frontmatter
    assert "reviewed_at" not in frontmatter
    assert "review_interval_days" not in frontmatter


@pytest.mark.parametrize("explicit", [False, True])
def test_late_collision_at_publication_is_never_an_overwrite(
    context: ActiveVaultContext, monkeypatch: pytest.MonkeyPatch, explicit: bool
) -> None:
    original_link = vault_snapshot.os.link
    original_render = server.render_lesson_markdown
    rendered_ids: list[str] = []
    winning_bytes: list[bytes] = []
    target = context.vault_dir / f"{BASE_ID}.md"

    def record_render(**kwargs: Any) -> str:
        rendered_ids.append(kwargs["lesson_id"])
        return original_render(**kwargs)

    def collide(source: Any, destination: Any, **kwargs: Any) -> None:
        if Path(destination) == target and not winning_bytes:
            # Even an identical competing create is a conflict for explicit IDs.
            # The contender's staged bytes must already be complete.
            data = Path(source).read_bytes()
            assert data.endswith(b"First body.\n")
            winning_bytes.append(data)
            target.write_bytes(data)
        original_link(source, destination, **kwargs)

    monkeypatch.setattr(server, "render_lesson_markdown", record_render)
    monkeypatch.setattr(vault_snapshot.os, "link", collide)
    response = TestClient(server.app).post(
        "/vault/lessons", json=payload(**({"id": BASE_ID} if explicit else {}))
    )

    assert response.status_code == (409 if explicit else 201), response.text
    assert target.read_bytes() == winning_bytes[0]
    assert rendered_ids == ([BASE_ID] if explicit else [BASE_ID, f"{BASE_ID}-2"])
    if not explicit:
        assert response.json()["id"] == f"{BASE_ID}-2"
        snapshot = read_canonical_lesson_snapshot(
            vault_dir=context.vault_dir, lesson_id=f"{BASE_ID}-2"
        )
        assert snapshot.lesson_id == f"{BASE_ID}-2"
        assert projection_store(context.projection_path).snapshot().statistics.lesson_count == 2
    assert not list(target.parent.glob(".*"))


@pytest.mark.parametrize(
    ("failure_point", "error"),
    [
        ("link", OSError(errno.ENOTSUP, "synthetic unsupported hard links")),
        ("link", NotImplementedError("synthetic unavailable hard links")),
        ("fsync", OSError(errno.ENOTSUP, "synthetic unsupported synchronization")),
        ("fsync", FileExistsError("not a destination collision")),
    ],
)
def test_publication_failure_never_changes_existing_sources_or_retries(
    context: ActiveVaultContext,
    monkeypatch: pytest.MonkeyPatch,
    failure_point: str,
    error: Exception,
) -> None:
    seed(context, BASE_ID)
    # This gate intentionally injects the failure at canonical publication,
    # after durable issuance initialization. Ledger faults are separate tests.
    from lele_manager.core.editorial_ledger import EditorialLedger
    EditorialLedger(context.editorial_ledger_path, context.vault_id).initialize()
    before = canonical_bytes(context)
    calls = 0

    def fail(*args: Any, **kwargs: Any) -> None:
        nonlocal calls
        calls += 1
        raise error

    monkeypatch.setattr(vault_snapshot.os, failure_point, fail)
    response = TestClient(server.app).post("/vault/lessons", json=payload())

    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "lesson_create_failed"
    assert "recovery" not in response.json()["detail"]
    assert calls == 1
    assert canonical_bytes(context) == before
    assert len(owned_tree_files(context.vault_dir)) == 1
    assert not context.projection_path.exists()


@pytest.mark.parametrize("error_type", [OSError, ValueError, FileNotFoundError])
def test_refresh_failure_reports_committed_create_and_both_lessons_recover(
    context: ActiveVaultContext, monkeypatch: pytest.MonkeyPatch, error_type: type[Exception]
) -> None:
    client = TestClient(server.app)
    assert client.post("/vault/lessons", json=payload()).status_code == 201
    original = canonical_bytes(context)
    projection_before = context.projection_path.read_bytes()

    def fail_refresh(*args: Any, **kwargs: Any) -> None:
        raise error_type("synthetic derived failure")

    with monkeypatch.context() as scoped:
        scoped.setattr(server, "import_vault_to_jsonl", fail_refresh)
        response = client.post(
            "/vault/lessons",
            json=payload(text="Committed extension.", relationships={"extends": [BASE_ID]}),
        )

    assert response.status_code == 503, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "lesson_create_refresh_failed"
    created = context.vault_dir / f"{BASE_ID}-2.md"
    assert detail["recovery"] == {
        "lesson_id": f"{BASE_ID}-2",
        "canonical_saved": True,
        "canonical_revision": canonical_fingerprint(created.read_bytes()),
        "refresh_outcome": {"attempted": True, "refreshed": False},
    }
    assert context.projection_path.read_bytes() == projection_before
    assert (context.vault_dir / f"{BASE_ID}.md").read_bytes() == original[f"{BASE_ID}.md"]
    server._sync_vault_import(context, write_missing_frontmatter=False)
    assert projection_store(context.projection_path).snapshot().statistics.lesson_count == 2
    for lesson_id in (BASE_ID, f"{BASE_ID}-2"):
        assert client.get(f"/lessons/{lesson_id}").status_code == 200


def test_readback_failure_is_also_a_committed_create(
    context: ActiveVaultContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_read(*args: Any, **kwargs: Any) -> None:
        raise HTTPException(status_code=404, detail="synthetic missing projection row")

    monkeypatch.setattr(server, "_get_lesson_from_context", fail_read)
    response = TestClient(server.app).post("/vault/lessons", json=payload())

    assert response.status_code == 503, response.text
    recovery = response.json()["detail"]["recovery"]
    assert recovery["canonical_saved"] is True
    assert recovery["lesson_id"] == BASE_ID
    assert recovery["refresh_outcome"] == {"attempted": True, "refreshed": True}
    assert projection_store(context.projection_path).snapshot().get(BASE_ID) is not None


def test_cleanup_failure_reports_committed_create_without_retry(
    context: ActiveVaultContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TestClient(server.app)
    assert client.post("/vault/lessons", json=payload()).status_code == 201
    original = canonical_bytes(context)
    original_unlink = Path.unlink

    def fail_temporary_unlink(path: Path, *args: Any, **kwargs: Any) -> None:
        if path.name.startswith(".2026-12-27.lesson-2.md."):
            raise OSError("synthetic temporary cleanup failure")
        original_unlink(path, *args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "unlink", fail_temporary_unlink)
        response = client.post("/vault/lessons", json=payload(text="Committed second."))

    assert response.status_code == 503, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "lesson_create_cleanup_failed"
    recovery = detail["recovery"]
    assert recovery["canonical_saved"] is True
    assert recovery["lesson_id"] == f"{BASE_ID}-2"
    assert recovery["refresh_outcome"] == {"attempted": False, "refreshed": False}
    created = context.vault_dir / f"{BASE_ID}-2.md"
    assert recovery["canonical_revision"] == canonical_fingerprint(created.read_bytes())
    assert len(canonical_bytes(context)) == 2
    assert (context.vault_dir / f"{BASE_ID}.md").read_bytes() == original[f"{BASE_ID}.md"]

    # Explicit cleanup of the reported synthetic temporary link restores the
    # ordinary ownership invariant, then derived reconciliation recovers both.
    temporary = context.vault_dir / recovery["relative_temporary_path"]
    assert temporary.read_bytes() == created.read_bytes()
    temporary.unlink()
    server._sync_vault_import(context, write_missing_frontmatter=False)
    assert projection_store(context.projection_path).snapshot().statistics.lesson_count == 2
    assert len(owned_tree_files(context.vault_dir)) == 2


def test_create_keeps_one_context_through_refresh_and_readback(
    context: ActiveVaultContext, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other_path = tmp_path / "other"
    other_path.mkdir()
    store = VaultRegistryStore()
    other = store.context_for(store.register("Other", other_path))
    contexts: list[ActiveVaultContext] = []
    invalidated: list[ActiveVaultContext] = []

    def resolve() -> ActiveVaultContext:
        selected = context if not contexts else other
        contexts.append(selected)
        return selected

    monkeypatch.setattr(server, "get_active_vault_context", resolve)
    monkeypatch.setattr(server, "invalidate_similarity_cache_for_context", invalidated.append)
    response = TestClient(server.app).post("/vault/lessons", json=payload())

    assert response.status_code == 201, response.text
    assert contexts == [context]
    assert invalidated and all(item == context for item in invalidated)
    assert not canonical_bytes(other)
    assert not other.projection_path.exists()


def _competing_publish(root: str, label: str, barrier: Any, results: Any) -> None:
    """Spawn-compatible worker; synchronize immediately before the real link."""
    original_link = vault_snapshot.os.link

    def compete(source: Any, destination: Any, **kwargs: Any) -> None:
        barrier.wait(timeout=20)
        original_link(source, destination, **kwargs)

    vault_snapshot.os.link = compete
    data = f"---\nid: {BASE_ID}\n---\n\n{label}\n".encode() + b"x" * 262144
    try:
        vault_snapshot.write_new_canonical_file(Path(root), f"{BASE_ID}.md", data)
    except vault_snapshot.CanonicalDestinationOccupiedError:
        results.put(("conflict", label))
    except Exception as exc:
        results.put(("error", type(exc).__name__))
    else:
        results.put(("created", label))
    finally:
        vault_snapshot.os.link = original_link


def test_real_competing_processes_publish_complete_bytes_without_clobber(
    context: ActiveVaultContext,
) -> None:
    process_context = multiprocessing.get_context("spawn")
    barrier = process_context.Barrier(2)
    results = process_context.Queue()
    processes = [
        process_context.Process(
            target=_competing_publish,
            args=(str(context.vault_dir), label, barrier, results),
        )
        for label in ("first", "second")
    ]
    try:
        for process in processes:
            process.start()
        outcomes = [results.get(timeout=30) for _ in processes]
        for process in processes:
            process.join(timeout=30)
            assert process.exitcode == 0
        assert sorted(status for status, _ in outcomes) == ["conflict", "created"]
        winner = next(label for status, label in outcomes if status == "created")
        expected = f"---\nid: {BASE_ID}\n---\n\n{winner}\n".encode() + b"x" * 262144
        target = context.vault_dir / f"{BASE_ID}.md"
        assert target.read_bytes() == expected
        assert owned_tree_files(context.vault_dir) == [target]
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
        results.close()
        results.join_thread()


def test_candidate_publication_keeps_its_idempotent_approval_contract(
    context: ActiveVaultContext,
) -> None:
    spec = CanonicalLessonSpec(
        "synthetic/candidate",
        "synthetic/candidate.md",
        "Approved synthetic candidate.",
        "synthetic",
        "note",
        3,
        ("synthetic",),
        "2026-12-27",
        "Candidate",
        {},
    )
    adapter = FilesystemCanonicalMarkdownVault(context.vault_dir)
    assert adapter.publish(spec) is VaultWriteOutcome.CREATED
    original = canonical_bytes(context)
    assert adapter.publish(spec) is VaultWriteOutcome.IDENTICAL
    assert adapter.verify(spec) is VaultWriteOutcome.IDENTICAL
    path = context.vault_dir / spec.relative_path
    path.write_bytes(path.read_bytes() + b"\nExternal change.\n")
    changed = canonical_bytes(context)
    with pytest.raises(CanonicalPathCollisionError):
        adapter.publish(spec)
    assert canonical_bytes(context) == changed
    assert changed != original


def test_created_lessons_keep_copy_and_exact_restore_semantics(
    context: ActiveVaultContext, tmp_path: Path
) -> None:
    client = TestClient(server.app)
    ids = []
    for text in ("First body.", "Second body."):
        response = client.post("/vault/lessons", json=payload(text=text))
        assert response.status_code == 201, response.text
        ids.append(response.json()["id"])
    originals = canonical_bytes(context)
    target_path = tmp_path / "destination"
    target_path.mkdir()
    store = VaultRegistryStore()
    target = store.register("Destination", target_path)
    transfer = {
        "operation": "copy",
        "source_vault_id": context.vault_id,
        "destination_vault_id": target.id,
        "selections": [{"lesson_id": lesson_id} for lesson_id in ids],
    }
    preview = client.post("/vault-transfers/preview", json=transfer)
    assert preview.status_code == 200, preview.text
    copied = client.post(
        "/vault-transfers/execute",
        json={**transfer, "plan_digest": preview.json()["plan_digest"]},
    )
    assert copied.status_code == 200, copied.text
    assert all(item["destination_canonical"] == "written" for item in copied.json()["items"])

    artifact = client.get(f"/vaults/{context.vault_id}/snapshot")
    assert artifact.status_code == 200, artifact.text
    target_context = store.context_for(target)
    # Restore retains intentional replacement and exact Markdown deletion.
    seed(target_context, ids[0], body="Intentional destination change.")
    seed(target_context, "synthetic/remove-on-restore")
    unmanaged = target_path / "keep.txt"
    unmanaged.write_bytes(b"Unmanaged synthetic bytes.")
    preview = client.post(f"/vaults/{target.id}/restore/preview", content=artifact.content)
    assert preview.status_code == 200, preview.text
    restored = client.post(
        f"/vaults/{target.id}/restore",
        params={"plan_digest": preview.json()["plan_digest"]},
        content=artifact.content,
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["canonical_restored"] is True
    assert restored.json()["derived_reconciled"] is True
    assert canonical_bytes(target_context) == originals
    assert canonical_bytes(context) == originals
    assert unmanaged.read_bytes() == b"Unmanaged synthetic bytes."


def test_self_reference_is_checked_after_skipping_occupied_base(
    context: ActiveVaultContext,
) -> None:
    seed(context, BASE_ID)
    before = canonical_bytes(context)
    response = TestClient(server.app).post(
        "/vault/lessons", json=payload(relationships={"extends": [f"{BASE_ID}-2"]})
    )
    assert response.status_code == 400, response.text
    assert "must not reference the lesson itself" in response.json()["detail"]
    assert canonical_bytes(context) == before
    assert not context.projection_path.exists()


def test_unreadable_canonical_source_does_not_prove_an_identity_free(
    context: ActiveVaultContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = seed(context, "synthetic/unreadable")
    before = canonical_bytes(context)
    original_read = Path.read_text

    def fail_read(path: Path, *args: Any, **kwargs: Any) -> str:
        if path == original:
            raise OSError("synthetic unreadable source")
        return original_read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", fail_read)
    response = TestClient(server.app).post("/vault/lessons", json=payload())
    assert response.status_code == 503, response.text
    assert canonical_bytes(context) == before
    assert not context.projection_path.exists()


def test_automatic_editorial_code_is_distinct_from_title_id_and_non_reusing(context: ActiveVaultContext) -> None:
    client = TestClient(server.app)
    first = client.post("/vault/lessons", json=payload(topic="github-spec-kit", title="Free editorial title"))
    assert first.status_code == 201, first.text
    assert first.json()["editorial_code"] == "GSK-001"
    assert first.json()["editorial_issuance"]
    assert first.json()["title"] == "Free editorial title"
    first_id = first.json()["id"]
    detail = client.get(f"/lessons/{first_id}")
    assert detail.json()["editorial_code"] == "GSK-001"
    assert client.get("/lessons").json()[0]["editorial_code"] == "GSK-001"
    assert client.delete(f"/lessons/{first_id}").status_code == 200
    second = client.post("/vault/lessons", json=payload(topic="github-spec-kit", title="Another title"))
    assert second.status_code == 201, second.text
    assert second.json()["id"] == first_id
    assert second.json()["editorial_code"] == "GSK-002"
    assert second.json()["editorial_issuance"] != first.json()["editorial_issuance"]


def test_missing_initialized_ledger_blocks_direct_authoring(context: ActiveVaultContext) -> None:
    client = TestClient(server.app)
    assert client.post("/vault/lessons", json=payload()).status_code == 201
    context.editorial_ledger_path.unlink()
    before = canonical_bytes(context)
    failed = client.post("/vault/lessons", json=payload())
    assert failed.status_code == 503
    assert failed.json()["detail"]["code"] == "editorial_ledger_unavailable"
    assert canonical_bytes(context) == before
    assert not context.editorial_ledger_path.exists()


def test_recreated_lesson_never_inherits_previous_revision_history(context: ActiveVaultContext) -> None:
    client = TestClient(server.app)
    first = client.post("/vault/lessons", json=payload(topic="github-spec-kit"))
    first_id = first.json()["id"]
    revision = client.get(f"/lessons/{first_id}").json()["canonical_revision"]
    edited = client.put(f"/lessons/{first_id}", json=payload(topic="github-spec-kit", text="Edited", expected_revision=revision))
    assert edited.status_code == 200, edited.text
    assert client.delete(f"/lessons/{first_id}").status_code == 200
    recreated = client.post("/vault/lessons", json=payload(topic="github-spec-kit", title="A new lesson"))
    assert recreated.status_code == 201, recreated.text
    assert recreated.json()["id"] != first_id
    assert recreated.json()["editorial_code"] == "GSK-002"
    new_id = recreated.json()["id"]
    new_revision = client.get(f"/lessons/{new_id}").json()["canonical_revision"]
    edited_again = client.put(f"/lessons/{new_id}", json=payload(topic="github-spec-kit", text="New edit", expected_revision=new_revision))
    assert edited_again.status_code == 200, edited_again.text
    assert edited_again.json()["editorial_code"] == "GSK-002"

from pathlib import Path
from uuid import uuid4

import pytest

from lele_manager.core.duplicate_decisions import DuplicateDecisionStore
from lele_manager.core.editorial_ledger import EditorialLedger
from lele_manager.core.vault import write_lesson_markdown
from lele_manager.core.vault_registry import ActiveVaultContext
from lele_manager.core.vault_snapshot import (
    SnapshotTargetError,
    create_snapshot,
    execute_restore,
    preview_restore,
    validate_snapshot,
)


def _context(tmp_path: Path, label: str) -> ActiveVaultContext:
    vault_id = str(uuid4())
    root = tmp_path / label
    root.mkdir()
    state = tmp_path / "data" / "vaults" / vault_id
    return ActiveVaultContext(vault_id, label, root, state / "lessons.jsonl", state / "candidates.json",
                              tmp_path / "cache" / "vaults" / vault_id / "topic_model.joblib", vault_id)


def _write(context: ActiveVaultContext, code: str | None) -> Path:
    event = next((record.event_id for record in _ledger(context).records() if record.code == code), None)
    if code is not None and event is None:
        event = str(uuid4())
    return write_lesson_markdown(context.vault_dir, lesson_id="git/lesson", body="Body", topic="git",
                                 source="note", importance=3, tags=[], date="2026-12-29", title="Free title",
                                 editorial_code=code, editorial_issuance=event)


def _ledger(context: ActiveVaultContext) -> EditorialLedger:
    return EditorialLedger(context.editorial_ledger_path, context.vault_id)


def test_snapshot_contains_deleted_reservations_and_merges_monotonically(tmp_path: Path) -> None:
    source = _context(tmp_path, "source")
    target = _context(tmp_path, "target")
    decisions = DuplicateDecisionStore(tmp_path / "decisions.json")
    source_ledger = _ledger(source)
    source_ledger.initialize()
    assert source_ledger.reserve("git", "deleted-id") == "GIT-001"
    code = source_ledger.reserve("git", "git/lesson")
    original = _write(source, code).read_bytes()
    snapshot = validate_snapshot(create_snapshot(source, decisions))
    assert len(snapshot.issuances or ()) == 2
    preview = preview_restore(snapshot, target, decisions)
    execute_restore(snapshot, target, decisions, plan_digest=preview.plan_digest, reconcile_derived=lambda: None)
    assert next(target.vault_dir.rglob("*.md")).read_bytes() == original
    target_ledger = _ledger(target)
    assert target_ledger.reserve("git", "new") == "GIT-003"
    preview = preview_restore(snapshot, target, decisions)
    execute_restore(snapshot, target, decisions, plan_digest=preview.plan_digest, reconcile_derived=lambda: None)
    assert target_ledger.reserve("git", "new-2") == "GIT-004"


def test_conflicting_independent_code_rejects_restore_before_mutation(tmp_path: Path) -> None:
    source = _context(tmp_path, "source")
    target = _context(tmp_path, "target")
    decisions = DuplicateDecisionStore(tmp_path / "decisions.json")
    for context in (source, target):
        ledger = _ledger(context)
        ledger.initialize()
        code = ledger.reserve("git", "git/lesson")
        _write(context, code)
    before = _ledger(target).records()
    original = next(target.vault_dir.rglob("*.md")).read_bytes()
    snapshot = validate_snapshot(create_snapshot(source, decisions))
    with pytest.raises(SnapshotTargetError, match="conflict"):
        preview_restore(snapshot, target, decisions)
    assert _ledger(target).records() == before
    assert next(target.vault_dir.rglob("*.md")).read_bytes() == original


def test_legacy_snapshot_restores_without_rewinding_ledger(tmp_path: Path) -> None:
    context = _context(tmp_path, "legacy")
    decisions = DuplicateDecisionStore(tmp_path / "decisions.json")
    _write(context, None)
    legacy = validate_snapshot(create_snapshot(context, decisions))
    assert legacy.issuances is None
    ledger = _ledger(context)
    ledger.initialize()
    code = ledger.reserve("git", "git/lesson")
    _write(context, code)
    preview = preview_restore(legacy, context, decisions)
    execute_restore(legacy, context, decisions, plan_digest=preview.plan_digest, reconcile_derived=lambda: None)
    assert ledger.reserve("git", "git/lesson") == "GIT-002"


def test_code_bearing_move_preserves_bytes_and_history(tmp_path: Path) -> None:
    from lele_manager.core.vault_transfer import execute_transfer, preview_transfer

    source = _context(tmp_path, "source")
    target = _context(tmp_path, "target")
    source_ledger = _ledger(source)
    source_ledger.initialize()
    code = source_ledger.reserve("git", "git/lesson")
    path = _write(source, code)
    original = path.read_bytes()
    selections = (("git/lesson", None),)
    preview = preview_transfer(operation="move", source=source, destination=target, selections=selections)
    execute_transfer(operation="move", source=source, destination=target, selections=selections,
                     plan_digest=preview.plan_digest, resolve_source=lambda: source, resolve_destination=lambda: target,
                     reconcile_destination=lambda _: None, reconcile_source=lambda _: None)
    assert not path.exists()
    assert next(target.vault_dir.rglob("*.md")).read_bytes() == original
    assert _ledger(target).records() == source_ledger.records()
    assert source_ledger.reserve("git", "git/lesson") == "GIT-002"
    assert _ledger(target).reserve("git", "new") == "GIT-002"


def test_independent_same_code_and_id_cannot_delete_source_on_move(tmp_path: Path) -> None:
    from lele_manager.core.vault_transfer import VaultTransferConflictError, preview_transfer

    source = _context(tmp_path, "source")
    target = _context(tmp_path, "target")
    for context in (source, target):
        ledger = _ledger(context)
        ledger.initialize()
        _write(context, ledger.reserve("git", "git/lesson"))
    with pytest.raises(VaultTransferConflictError, match="explicit resolution"):
        preview = preview_transfer(operation="move", source=source, destination=target, selections=(("git/lesson", None),))
        from lele_manager.core.vault_transfer import execute_transfer
        execute_transfer(operation="move", source=source, destination=target, selections=(("git/lesson", None),),
                         plan_digest=preview.plan_digest, resolve_source=lambda: source, resolve_destination=lambda: target,
                         reconcile_destination=lambda _: None, reconcile_source=lambda _: None)
    assert next(source.vault_dir.rglob("*.md")).exists()
    assert next(target.vault_dir.rglob("*.md")).exists()


def test_registered_import_rejects_unproven_external_code_without_mutation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lele_manager.core.vault import import_vault_to_jsonl
    from lele_manager.core.editorial_ledger import EditorialLedgerError

    context = _context(tmp_path, "external")
    monkeypatch.setenv("LELE_DATA_DIR", str(tmp_path / "data"))
    path = _write(context, "GIT-001")
    original = path.read_bytes()
    with pytest.raises(EditorialLedgerError):
        import_vault_to_jsonl(context.vault_dir, context.projection_path)
    assert not context.projection_path.exists()
    assert not context.editorial_ledger_path.exists()
    assert path.read_bytes() == original


def test_transplanted_same_code_and_id_cannot_claim_independent_issuance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lele_manager.core.vault import import_vault_to_jsonl
    from lele_manager.core.editorial_ledger import EditorialLedgerError

    source = _context(tmp_path, "source")
    target = _context(tmp_path, "target")
    monkeypatch.setenv("LELE_DATA_DIR", str(tmp_path / "data"))
    for context in (source, target):
        ledger = _ledger(context)
        ledger.initialize()
        assert ledger.reserve("git", "git/lesson") == "GIT-001"
        _write(context, "GIT-001")
    original_target = next(target.vault_dir.rglob("*.md"))
    source_path = next(source.vault_dir.rglob("*.md"))
    copied_bytes = source_path.read_bytes()
    assert copied_bytes != original_target.read_bytes()  # only the event ID differs
    original_target.write_bytes(copied_bytes)
    with pytest.raises(EditorialLedgerError, match="lineage"):
        import_vault_to_jsonl(target.vault_dir, target.projection_path)
    assert original_target.read_bytes() == copied_bytes
    assert source_path.read_bytes() == copied_bytes
    assert not target.projection_path.exists()

"""Synthetic canonical metadata contract; issuance intentionally not enabled."""

from pathlib import Path

import pytest

from lele_manager.application.lesson_writing import (
    CanonicalLessonRollbackTargetError,
    read_canonical_lesson_snapshot,
    rollback_canonical_lesson_source,
    write_canonical_lesson_source,
    write_revisioned_canonical_lesson_source,
)
from lele_manager.cli.import_from_dir import parse_markdown_with_frontmatter
from lele_manager.core.editorial_code import EditorialCodeValidationError, editorial_metadata, normalize_editorial_code
from lele_manager.core.lesson_revision_history import (
    LessonRevision,
    LessonRevisionHistoryStore,
    canonical_fingerprint,
)
from lele_manager.core.vault import write_lesson_markdown

LESSON_ID = "github-spec-kit/example"
EVENT = "11111111-1111-1111-1111-111111111111"


@pytest.mark.parametrize("code", ["GSK-001", "ABC-999", "AAA-1000", None])
def test_valid_canonical_code(code: str | None) -> None:
    assert normalize_editorial_code(code) == code


@pytest.mark.parametrize("code", ["gsk-001", "GS-001", "GSK-0", "GSK-000", "GSK-0001", "GS1-001", 123])
def test_invalid_canonical_code_is_not_rewritten(code: object) -> None:
    with pytest.raises(EditorialCodeValidationError):
        normalize_editorial_code(code)


def _write(vault: Path, code: str | None, title: str) -> Path:
    return write_lesson_markdown(
        vault, lesson_id=LESSON_ID, body="Before", topic="github-spec-kit",
        source="note", importance=3, tags=[], date="2026-12-29", title=title,
        editorial_code=code,
        editorial_issuance=EVENT if code else None,
    )


def _snapshot(vault: Path):
    return read_canonical_lesson_snapshot(vault_dir=vault, lesson_id=LESSON_ID)


@pytest.mark.parametrize("code,title", [("GSK-001", "Free title"), (None, "GSK-007 Legacy title")])
def test_ordinary_edit_and_revision_rollback_preserve_code_and_title(
    tmp_path: Path, code: str | None, title: str,
) -> None:
    vault = tmp_path / "vault"
    path = _write(vault, code, title)
    before = path.read_bytes()
    snapshot = _snapshot(vault)
    assert snapshot.editorial_code == code
    assert snapshot.editorial_issuance == (EVENT if code else None)
    assert snapshot.title == title
    store = LessonRevisionHistoryStore(tmp_path / "revisions.json")
    changed = write_revisioned_canonical_lesson_source(
        vault_dir=vault, lesson_id=LESSON_ID, expected_revision=snapshot.canonical_revision,
        history_store=store, body="After", topic="renamed-topic", source="other",
        importance=3, tags=[], date="2026-12-30", title="Renamed title", lifecycle="active",
        superseded_by=None, invalidate_cache=lambda: None,
    )
    updated = _snapshot(vault)
    assert updated.editorial_code == code
    assert updated.editorial_issuance == (EVENT if code else None)
    assert updated.title == "Renamed title"
    frontmatter, _ = parse_markdown_with_frontmatter(path.read_text())
    assert ("editorial_code" in frontmatter) == (code is not None)
    rollback_canonical_lesson_source(
        vault_dir=vault, lesson_id=LESSON_ID, target_revision=0,
        expected_revision=changed.canonical_revision, history_store=store,
        invalidate_cache=lambda: None,
    )
    assert path.read_bytes() == before


def test_non_revisioned_edit_preserves_code(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    _write(vault, "GSK-001", "Free title")
    write_canonical_lesson_source(
        vault_dir=vault, lesson_id=LESSON_ID, body="After", topic="github-spec-kit",
        source="note", importance=3, tags=[], date="2026-12-29", title="New title",
        lifecycle="active", superseded_by=None, invalidate_cache=lambda: None,
    )
    assert _snapshot(vault).editorial_code == "GSK-001"


def test_rollback_cannot_replace_issued_code(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    path = _write(vault, "GSK-001", "Free title")
    old_markdown = path.read_text().replace(EVENT, "22222222-2222-2222-2222-222222222222")
    current = path.read_text()
    store = LessonRevisionHistoryStore(tmp_path / "revisions.json")
    for number, content, action in [(0, old_markdown, "baseline"), (1, current, "edit")]:
        store.append(LessonRevision(
            lesson_id=LESSON_ID, revision=number, markdown=content,
            canonical_fingerprint=canonical_fingerprint(content.encode()),
            occurred_at="2026-12-29T00:00:00+00:00", action=action,
            relative_path=path.relative_to(vault).as_posix(),
        ))
    with pytest.raises(CanonicalLessonRollbackTargetError):
        rollback_canonical_lesson_source(
            vault_dir=vault, lesson_id=LESSON_ID, target_revision=0,
            expected_revision=canonical_fingerprint(current.encode()), history_store=store,
            invalidate_cache=lambda: None,
        )
    assert path.read_text() == current
    assert len(store.list(LESSON_ID)) == 2


def test_code_bearing_markdown_requires_internal_event() -> None:
    with pytest.raises(EditorialCodeValidationError):
        editorial_metadata("GSK-001", None)
    with pytest.raises(EditorialCodeValidationError):
        editorial_metadata(None, EVENT)
    assert editorial_metadata("GSK-001", EVENT) == ("GSK-001", EVENT)

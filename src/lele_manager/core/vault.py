from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from lele_manager.core.canonical_mutation import canonical_mutation_boundary
from lele_manager.core.editorial_code import editorial_metadata
from lele_manager.core.editorial_ledger import EditorialLedger, validate_live_issuances
from lele_manager.core.paths import resolved_data_dir
from lele_manager.core.vault_filesystem import owned_destination, owned_markdown_paths, owned_tree_files
from lele_manager.core.freshness import (
    normalize_review_interval_days,
    normalize_reviewed_at,
)
from lele_manager.core.lifecycle import normalize_lifecycle, normalize_superseded_by
from lele_manager.core.relationships import normalize_relationships
from lele_manager.composition import projection_store
from lele_manager.cli.import_from_dir import (
    compute_frontmatter_hash,
    derive_id_from_path,
    import_from_dir,
    parse_markdown_with_frontmatter,
    render_markdown_with_frontmatter,
)

ENV_VAULT_DIR = "LELE_VAULT_DIR"
DEFAULT_VAULT_DIRNAME = "LeLeVault"


def resolve_vault_dir() -> Path:
    """Return configured vault directory (may not exist yet)."""
    env = os.environ.get(ENV_VAULT_DIR)
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / DEFAULT_VAULT_DIRNAME).resolve()


def require_vault_dir() -> Path:
    # Normal product operations use the persisted registry.  ``resolve_vault_dir``
    # remains the non-persisting legacy/bootstrap resolver used by diagnostics.
    from lele_manager.core.vault_registry import active_vault_context

    vault = active_vault_context().vault_dir
    if not vault.is_dir():
        raise FileNotFoundError(
            f"Vault directory not found: {vault} (set {ENV_VAULT_DIR})"
        )
    return vault


@dataclass
class VaultTreeNode:
    type: Literal["dir", "file"]
    name: str
    path: Optional[str] = None
    id: Optional[str] = None
    children: Optional[List["VaultTreeNode"]] = None

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"type": self.type, "name": self.name}
        if self.path is not None:
            out["path"] = self.path
        if self.id is not None:
            out["id"] = self.id
        if self.children is not None:
            out["children"] = [c.to_dict() for c in self.children]
        return out


def build_vault_tree(vault_dir: Path) -> VaultTreeNode:
    """Build a nested tree of directories and markdown lesson files."""
    owned_tree_files(vault_dir)

    def walk(current: Path) -> VaultTreeNode:
        children: List[VaultTreeNode] = []
        entries = sorted(current.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        for entry in entries:
            if entry.is_dir():
                children.append(walk(entry))
            elif entry.suffix.lower() == ".md":
                rel = entry.relative_to(vault_dir).as_posix()
                lesson_id = derive_id_from_path(entry, vault_dir)
                children.append(
                    VaultTreeNode(
                        type="file",
                        name=entry.name,
                        path=rel,
                        id=lesson_id,
                    )
                )
        return VaultTreeNode(
            type="dir",
            name=current.name if current != vault_dir else "",
            children=children,
        )

    return walk(vault_dir)


def find_markdown_by_id(vault_dir: Path, lesson_id: str) -> Optional[Path]:
    """Locate a vault markdown file by frontmatter id or derived path id."""
    matches = find_markdown_paths_by_id(vault_dir, lesson_id)
    return matches[0] if matches else None


def find_markdown_paths_by_id(vault_dir: Path, lesson_id: str) -> list[Path]:
    """Return every canonical source matching an ID, sorted deterministically.

    New destructive workflows must require exactly one result rather than using
    the historical first-match compatibility helper above.
    """
    target = str(lesson_id)
    matches: list[Path] = []
    for md_path in owned_markdown_paths(vault_dir):
        try:
            content = md_path.read_text(encoding="utf-8")
        except OSError:
            continue
        frontmatter, _ = parse_markdown_with_frontmatter(content)
        raw_id = frontmatter.get("id")
        if isinstance(raw_id, str) and raw_id.strip() == target:
            matches.append(md_path)
        elif derive_id_from_path(md_path, vault_dir) == target:
            matches.append(md_path)
    return matches


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return slug[:60] or "lesson"


def default_relative_path(
    *,
    lesson_id: str,
    topic: str,
    date: str,
    title: Optional[str] = None,
) -> str:
    if "/" in lesson_id:
        return f"{lesson_id}.md"
    slug = _slugify(title or lesson_id)
    return f"{topic}/{date}.{slug}.md"


def build_frontmatter(
    *,
    lesson_id: str,
    topic: str,
    source: str,
    importance: int,
    tags: List[str],
    date: str,
    title: Optional[str],
    provenance: Optional[Dict[str, object]] = None,
    lifecycle: object = None,
    superseded_by: object = None,
    relationships: object = None,
    reviewed_at: object = None,
    review_interval_days: object = None,
    editorial_code: str | None = None,
    editorial_issuance: str | None = None,
) -> Dict[str, object]:
    frontmatter: Dict[str, object] = {
        "id": lesson_id,
        "topic": topic,
        "source": source,
        "importance": int(importance),
        "tags": tags,
        "date": date,
    }
    if title:
        frontmatter["title"] = title
    code, issuance = editorial_metadata(editorial_code, editorial_issuance)
    if code is not None:
        frontmatter["editorial_code"] = code
        frontmatter["editorial_issuance"] = issuance
    if provenance is not None:
        frontmatter["provenance"] = provenance

    normalized_reviewed_at = normalize_reviewed_at(reviewed_at)
    normalized_review_interval_days = normalize_review_interval_days(
        review_interval_days
    )
    normalized_lifecycle = normalize_lifecycle(lifecycle)
    replacement = normalize_superseded_by(
        superseded_by,
        lesson_id=lesson_id,
    )
    normalized_relationships = normalize_relationships(
        relationships,
        lesson_id=lesson_id,
    )
    if normalized_reviewed_at is not None:
        frontmatter["reviewed_at"] = normalized_reviewed_at
    if normalized_review_interval_days is not None:
        frontmatter["review_interval_days"] = normalized_review_interval_days
    if normalized_lifecycle != "active":
        frontmatter["lifecycle"] = normalized_lifecycle
    if replacement is not None:
        frontmatter["superseded_by"] = replacement
    if normalized_relationships:
        frontmatter["relationships"] = {
            relation_type: list(targets)
            for relation_type, targets in normalized_relationships.items()
        }
    return frontmatter


def render_lesson_markdown(
    *,
    lesson_id: str,
    body: str,
    topic: str,
    source: str,
    importance: int,
    tags: List[str],
    date: str,
    title: Optional[str] = None,
    provenance: Optional[Dict[str, object]] = None,
    lifecycle: object = None,
    superseded_by: object = None,
    relationships: object = None,
    reviewed_at: object = None,
    review_interval_days: object = None,
    editorial_code: str | None = None,
    editorial_issuance: str | None = None,
) -> str:
    """Render canonical lesson bytes using the established vault conventions."""
    frontmatter = build_frontmatter(
        lesson_id=lesson_id,
        topic=topic,
        source=source,
        importance=importance,
        tags=tags,
        date=date,
        title=title,
        provenance=provenance,
        lifecycle=lifecycle,
        superseded_by=superseded_by,
        relationships=relationships,
        reviewed_at=reviewed_at,
        review_interval_days=review_interval_days,
        editorial_code=editorial_code,
        editorial_issuance=editorial_issuance,
    )
    _ = compute_frontmatter_hash(frontmatter)
    return render_markdown_with_frontmatter(frontmatter, body.strip())


def write_lesson_markdown(
    vault_dir: Path,
    *,
    lesson_id: str,
    body: str,
    topic: str,
    source: str,
    importance: int,
    tags: List[str],
    date: str,
    title: Optional[str] = None,
    relative_path: Optional[str] = None,
    provenance: Optional[Dict[str, object]] = None,
    lifecycle: object = None,
    superseded_by: object = None,
    relationships: object = None,
    reviewed_at: object = None,
    review_interval_days: object = None,
    editorial_code: str | None = None,
    editorial_issuance: str | None = None,
) -> Path:
    """Write or overwrite a lesson markdown file in the vault."""
    with canonical_mutation_boundary():
        rel = relative_path or default_relative_path(
            lesson_id=lesson_id,
            topic=topic,
            date=date,
            title=title,
        )
        if not rel.lower().endswith(".md"):
            rel = f"{rel}.md"

        try:
            md_path = owned_destination(vault_dir, rel)
        except OSError as exc:
            raise ValueError(f"Refusing unsafe vault destination: {rel}") from exc

        rendered = render_lesson_markdown(
            lesson_id=lesson_id,
            body=body,
            topic=topic,
            source=source,
            importance=importance,
            tags=tags,
            date=date,
            title=title,
            provenance=provenance,
            lifecycle=lifecycle,
            superseded_by=superseded_by,
            relationships=relationships,
            reviewed_at=reviewed_at,
            review_interval_days=review_interval_days,
            editorial_code=editorial_code,
            editorial_issuance=editorial_issuance,
        )
        md_path.parent.mkdir(parents=True, exist_ok=True)
        owned_destination(vault_dir, rel)
        md_path.write_text(rendered, encoding="utf-8")
        return md_path


def import_vault_to_jsonl(
    vault_dir: Path,
    output_path: Path,
    *,
    on_duplicate: str = "overwrite",
    default_source: str = "note",
    default_importance: int = 3,
    write_missing_frontmatter: bool = True,
) -> Dict[str, Any]:
    """Import vault markdown files into a JSONL dataset."""
    # Maintained Vault contexts use the canonical managed projection layout.
    # A generic standalone export has no authority to allocate editorial codes.
    if output_path.parent.parent == resolved_data_dir() / "vaults":
        ledger = EditorialLedger(output_path.parent / "editorial-codes.sqlite", output_path.parent.name)
        live_files = {path.relative_to(vault_dir).as_posix(): path.read_bytes() for path in owned_markdown_paths(vault_dir)}
        validate_live_issuances(live_files, ledger.records())
    records = import_from_dir(
        input_dir=vault_dir,
        on_duplicate=on_duplicate,  # type: ignore[arg-type]
        default_source=default_source,
        default_importance=default_importance,
        default_topic=None,
        write_missing_frontmatter=write_missing_frontmatter,
    )
    projection_store(output_path).publish([rec.to_dict() for rec in records.values()])
    topics = sorted({str(r.topic) for r in records.values() if r.topic})
    return {
        "n_lessons": len(records),
        "output_path": str(output_path),
        "topics": topics,
    }


def upsert_jsonl_lesson(
    output_path: Path,
    record: Dict[str, Any],
) -> None:
    """Replace a lesson row by id or append if new."""
    lesson_id = str(record["id"])
    store = projection_store(output_path)
    rows = [row for row in store.snapshot().list() if str(row["id"]) != lesson_id]
    rows.append(record)
    store.publish(rows)

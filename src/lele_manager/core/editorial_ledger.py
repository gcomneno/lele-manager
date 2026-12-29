"""Durable Vault-scoped issuance state (not activated until integration gates pass)."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from typing import Iterable
from collections.abc import Mapping
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import unicodedata
from uuid import UUID, uuid4

from lele_manager.cli.import_from_dir import parse_markdown_with_frontmatter
from lele_manager.core.editorial_code import editorial_metadata, normalize_editorial_code
from lele_manager.core.vault_filesystem import assert_owned_path


class EditorialLedgerError(RuntimeError):
    """Issuance or lineage cannot be proven; never reset history automatically."""


def editorial_prefix(topic: str) -> str:
    normalized = "".join(
        char for char in unicodedata.normalize("NFKD", topic)
        if not unicodedata.combining(char)
    )
    runs = re.findall(r"[A-Za-z]+", normalized)
    if not runs:
        return "LEL"
    return ("".join(run[0] for run in runs)
            + "".join(run[1:] for run in runs) + "XXX")[:3].upper()


@dataclass(frozen=True, order=True)
class Issuance:
    code: str
    lesson_id: str
    origin_vault: str
    event_id: str

    @classmethod
    def parse(cls, raw: object) -> Issuance:
        if not isinstance(raw, Mapping) or set(raw) != {"code", "lesson_id", "origin_vault", "event_id"}:
            raise EditorialLedgerError("invalid editorial issuance record")
        code, lesson_id, origin, event_id = (raw[key] for key in ("code", "lesson_id", "origin_vault", "event_id"))
        if not all(isinstance(value, str) and value for value in (code, lesson_id, origin, event_id)):
            raise EditorialLedgerError("invalid editorial issuance record")
        try:
            if normalize_editorial_code(code) is None or str(UUID(origin)) != origin or str(UUID(event_id)) != event_id:
                raise ValueError("invalid issuance")
            if int(code.split("-")[1]) > 2**63 - 1:
                raise ValueError("sequence exceeds supported range")
        except (ValueError, TypeError) as exc:
            raise EditorialLedgerError("invalid editorial issuance record") from exc
        return cls(code, lesson_id, origin, event_id)


def merge_issuances(existing: Iterable[Issuance], incoming: Iterable[Issuance]) -> tuple[Issuance, ...]:
    by_code: dict[str, Issuance] = {}
    by_event: dict[str, Issuance] = {}
    for item in (*existing, *incoming):
        if by_code.get(item.code, item) != item or by_event.get(item.event_id, item) != item:
            raise EditorialLedgerError("editorial code or issuance provenance conflict")
        by_code[item.code] = by_event[item.event_id] = item
    return tuple(sorted(by_code.values()))


def _sync_directory(path: Path) -> None:
    # Windows does not expose a directory fsync operation via the Python stdlib.
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class EditorialLedger:
    """Immutable issuance records; exclusive creation marker outlives scoped DB loss.

    Never initialize as a read side effect. `initialize` is a one-shot transition
    only for a new history. An interrupted or damaged transition needs recovery.
    The independent marker is stored in the existing parent `vaults/` directory,
    not the scope directory that holds the ledger and derived projection.
    """

    def __init__(self, path: Path, vault_id: str) -> None:
        try:
            if str(UUID(vault_id)) != vault_id or path.parent.name != vault_id:
                raise ValueError("noncanonical identity or location")
        except ValueError as exc:
            raise EditorialLedgerError("invalid Vault ledger identity") from exc
        self.path = path
        self.vault_id = vault_id
        self.marker = path.parent.parent / f"editorial-ledger-{vault_id}.init"

    def _assert_paths(self) -> None:
        try:
            assert_owned_path(self.marker)
            assert_owned_path(self.path)
            for suffix in ("-journal", "-wal", "-shm"):
                assert_owned_path(self.path.with_name(self.path.name + suffix))
        except OSError as exc:
            raise EditorialLedgerError("unsafe editorial ledger path") from exc

    def initialized(self) -> bool:
        self._assert_paths()
        marker, ledger = self.marker.exists(), self.path.exists()
        if marker != ledger:
            raise EditorialLedgerError("editorial ledger history unavailable; recover before issuance")
        if not marker:
            return False
        with closing(self._connect(read_only=True)) as db:
            self._validate_identity(db)
        return True

    def initialize(self) -> None:
        """Initialize exactly once; gaps or interruptions never permit reinitialization."""
        self._assert_paths()
        if self.marker.exists() or self.path.exists():
            raise EditorialLedgerError("editorial ledger initialization already started")
        marker_payload = {"vault_id": self.vault_id, "generation": str(uuid4()), "schema": 1}
        try:
            self.marker.parent.mkdir(parents=True, exist_ok=True)
            # O_EXCL elects exactly one initializer across independent processes.
            with self.marker.open("xb") as marker:
                marker.write(json.dumps(marker_payload, sort_keys=True).encode("utf-8"))
                marker.flush()
                os.fsync(marker.fileno())
            _sync_directory(self.marker.parent)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._assert_paths()
            with self.path.open("xb"):
                pass
            with closing(self._connect()) as db, db:
                db.execute("CREATE TABLE identity(vault_id TEXT NOT NULL, generation TEXT NOT NULL, schema_version INTEGER NOT NULL)")
                db.execute("INSERT INTO identity VALUES (?, ?, 1)", (self.vault_id, marker_payload["generation"]))
                db.execute("""
                    CREATE TABLE issuance(
                        prefix TEXT NOT NULL,
                        sequence INTEGER NOT NULL CHECK(sequence > 0),
                        lesson_id TEXT NOT NULL,
                        origin_vault TEXT NOT NULL,
                        event_id TEXT NOT NULL UNIQUE,
                        PRIMARY KEY(prefix, sequence)
                    )
                """)
            _sync_directory(self.path.parent)
            # Reopen and verify the complete transition before any issuance.
            if not self.initialized():
                raise EditorialLedgerError("editorial ledger initialization could not be verified")
        except (OSError, sqlite3.Error) as exc:
            # Never remove the marker after failed/partial initialization.
            raise EditorialLedgerError("editorial ledger initialization incomplete; recover before issuance") from exc

    def await_initialized(self) -> None:
        """Permit an elected initializer to finish, never recreate its history."""
        last: EditorialLedgerError | None = None
        for _ in range(10):
            try:
                if self.initialized():
                    return
            except EditorialLedgerError as exc:
                last = exc
            time.sleep(0.05)
        raise EditorialLedgerError("editorial ledger initialization incomplete; recover before issuance") from last

    def ensure_initialized(self) -> None:
        try:
            if not self.initialized():
                self.initialize()
        except EditorialLedgerError:
            # A concurrent initializer may have won the marker O_EXCL race.
            # A crashed/corrupt initialization stays closed after a bounded wait.
            self.await_initialized()

    def _connect(self, *, read_only: bool = False) -> sqlite3.Connection:
        self._assert_paths()
        try:
            db = sqlite3.connect(self.path.resolve().as_uri() + ("?mode=ro" if read_only else "?mode=rw"), uri=True, timeout=15)
            if not read_only:
                try:
                    db.execute("PRAGMA synchronous=FULL")
                except sqlite3.Error:
                    db.close()
                    raise
            return db
        except sqlite3.Error as exc:
            raise EditorialLedgerError("editorial ledger history unavailable") from exc

    def _validate_identity(self, db: sqlite3.Connection) -> None:
        try:
            marker = json.loads(self.marker.read_text(encoding="utf-8"))
            if set(marker) != {"vault_id", "generation", "schema"} or marker["vault_id"] != self.vault_id or marker["schema"] != 1:
                raise ValueError("invalid marker")
            if not isinstance(marker["generation"], str) or str(UUID(marker["generation"])) != marker["generation"]:
                raise ValueError("invalid marker generation")
            if db.execute("SELECT vault_id, generation, schema_version FROM identity").fetchall() != [(self.vault_id, marker["generation"], 1)]:
                raise ValueError("ledger identity mismatch")
            # Detect malformed, interrupted or wrong-schema databases before use.
            db.execute("SELECT prefix, sequence, lesson_id, origin_vault, event_id FROM issuance LIMIT 0")
            if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError("ledger integrity check failed")
        except (OSError, sqlite3.Error, TypeError, ValueError, KeyError) as exc:
            raise EditorialLedgerError("editorial ledger provenance unavailable; recover before issuance") from exc

    def reserve(self, topic: str, lesson_id: str) -> str:
        return self.reserve_issuance(topic, lesson_id).code

    def reserve_issuance(self, topic: str, lesson_id: str) -> Issuance:
        prefix = editorial_prefix(topic)
        try:
            with closing(self._connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                self._validate_identity(db)
                self._records(db)
                number = db.execute(
                    "SELECT COALESCE(MAX(sequence), 0) + 1 FROM issuance WHERE prefix = ?",
                    (prefix,),
                ).fetchone()[0]
                if not isinstance(number, int) or number < 1:
                    raise EditorialLedgerError("editorial sequence exhausted")
                code = f"{prefix}-{number:03d}"
                normalize_editorial_code(code)
                event = str(uuid4())
                db.execute("INSERT INTO issuance VALUES (?, ?, ?, ?, ?)",
                           (prefix, number, lesson_id, self.vault_id, event))
            return Issuance(code, lesson_id, self.vault_id, event)
        except sqlite3.Error as exc:
            raise EditorialLedgerError("editorial reservation failed; history was not reset") from exc

    @staticmethod
    def _records(db: sqlite3.Connection) -> tuple[Issuance, ...]:
        rows = db.execute("SELECT prefix, sequence, lesson_id, origin_vault, event_id FROM issuance").fetchall()
        try:
            records = merge_issuances((), (Issuance.parse({
                "code": f"{prefix}-{sequence:03d}", "lesson_id": lesson_id,
                "origin_vault": origin, "event_id": event_id,
            }) for prefix, sequence, lesson_id, origin, event_id in rows))
        except (ValueError, TypeError) as exc:
            raise EditorialLedgerError("editorial ledger record is malformed") from exc
        if len(records) != len(rows):
            raise EditorialLedgerError("editorial ledger has duplicate issuance rows")
        return records

    def records(self) -> tuple[Issuance, ...]:
        if not self.initialized():
            return ()
        try:
            with closing(self._connect(read_only=True)) as db:
                self._validate_identity(db)
                return self._records(db)
        except sqlite3.Error as exc:
            raise EditorialLedgerError("editorial ledger history unavailable") from exc

    def merge(self, incoming: Iterable[Issuance]) -> None:
        """Append verified historical bindings; detect conflicts before insertion."""
        incoming = tuple(incoming)
        try:
            with closing(self._connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                self._validate_identity(db)
                existing = self._records(db)
                combined = merge_issuances(existing, incoming)
                for record in set(combined) - set(existing):
                    prefix, number = record.code.split("-")
                    db.execute("INSERT INTO issuance VALUES (?, ?, ?, ?, ?)",
                               (prefix, int(number), record.lesson_id, record.origin_vault, record.event_id))
        except sqlite3.Error as exc:
            raise EditorialLedgerError("editorial history merge failed") from exc


def validate_live_issuances(files: Mapping[str, bytes], history: Iterable[Issuance]) -> dict[str, Issuance]:
    """Prove each recognized code-bearing canonical source's historical binding."""
    records = {record.code: record for record in history}
    live: dict[str, Issuance] = {}
    for raw in files.values():
        try:
            frontmatter, _ = parse_markdown_with_frontmatter(raw.decode("utf-8"))
        except UnicodeDecodeError:
            # Legacy snapshots explicitly preserve unreadable Markdown bytes.
            continue
        try:
            code, event = editorial_metadata(frontmatter.get("editorial_code"), frontmatter.get("editorial_issuance"))
        except ValueError as exc:
            raise EditorialLedgerError("invalid canonical editorial code") from exc
        if code is None:
            continue
        record = records.get(code)
        if record is None or record.lesson_id != frontmatter.get("id") or record.event_id != event or code in live:
            raise EditorialLedgerError("canonical editorial code has missing, conflicting, or duplicate lineage")
        live[code] = record
    return live

"""Issue #288 qualification spike: synthetic SQLite reservations only.

This executable experiment is NOT an application ledger. Never use an existing
Vault or its registry. Run with Python 3.10+ and no extra dependencies.
"""

from concurrent.futures import ProcessPoolExecutor
import re
import sqlite3
import tempfile
import unicodedata
import unittest
from contextlib import closing
from pathlib import Path


SCHEMA = """
CREATE TABLE identity(vault_id TEXT NOT NULL);
CREATE TABLE issuance(
    prefix TEXT NOT NULL,
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    lesson_id TEXT NOT NULL,
    PRIMARY KEY(prefix, sequence)
);
"""


def acronym(topic: str) -> str:
    normalized = "".join(
        char for char in unicodedata.normalize("NFKD", topic)
        if not unicodedata.combining(char)
    )
    runs = re.findall(r"[A-Za-z]+", normalized)
    if not runs:
        return "LEL"
    return ("".join(run[0] for run in runs)
            + "".join(run[1:] for run in runs) + "XXX")[:3].upper()


def initialize(path: Path, vault_id: str) -> None:
    # Called only by the synthetic fixture; real initialization requires a
    # separately durable registry transition and is intentionally not modeled.
    with path.open("xb"):
        pass
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(SCHEMA)
        db.execute("INSERT INTO identity VALUES (?)", (vault_id,))


def reserve(path: Path, vault_id: str, topic: str, lesson_id: str) -> str:
    prefix = acronym(topic)
    # mode=rw is essential: a missing initialized database must not be created.
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True,
                                timeout=15)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT vault_id FROM identity").fetchall() != [(vault_id,)]:
            raise ValueError("Wrong ledger identity")
        number = db.execute(
            "SELECT COALESCE(MAX(sequence), 0) + 1 FROM issuance WHERE prefix = ?",
            (prefix,),
        ).fetchone()[0]
        db.execute("INSERT INTO issuance VALUES (?, ?, ?)",
                   (prefix, number, lesson_id))
    return f"{prefix}-{number:03d}"


def _worker(args: tuple[Path, str, int]) -> str:
    path, vault_id, index = args
    return reserve(path, vault_id, "github-spec-kit", f"lesson-{index}")


class LedgerQualification(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "ledger.sqlite"
        self.vault_id = "synthetic-vault-A"
        initialize(self.path, self.vault_id)

    def test_prefixes(self) -> None:
        for topic, expected in (
            ("github-spec-kit", "GSK"), ("git", "GIT"), ("git-flow", "GFI"),
            ("a-b", "ABX"), ("a", "AXX"), ("123", "LEL"),
            ("géométrie-symbolique-klein", "GSK"), ("git-source-kit", "GSK"),
        ):
            with self.subTest(topic=topic):
                self.assertEqual(acronym(topic), expected)

    def test_same_prefix_and_historical_id_never_reuse(self) -> None:
        for topic, expected in (
            ("github-spec-kit", "GSK-001"), ("git-source-kit", "GSK-002"),
            ("github-spec-kit", "GSK-003"),
        ):
            # Same historical ID, as after canonical deletion or failed publication.
            self.assertEqual(reserve(self.path, self.vault_id, topic, "same-id"),
                             expected)

    def test_independent_processes(self) -> None:
        with ProcessPoolExecutor(max_workers=4) as pool:
            codes = list(pool.map(_worker, [(self.path, self.vault_id, i)
                                            for i in range(40)]))
        self.assertEqual(set(codes), {f"GSK-{i:03d}" for i in range(1, 41)})
        self.assertEqual(reserve(self.path, self.vault_id, "github-spec-kit", "new"),
                         "GSK-041")

    def test_reservation_survives_width_expansion(self) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO issuance VALUES (?, ?, ?)", ("GSK", 999, "old"))
        self.assertEqual(reserve(self.path, self.vault_id, "github-spec-kit", "new"),
                         "GSK-1000")

    def test_missing_ledger_does_not_recreate(self) -> None:
        self.path.unlink()
        with self.assertRaises(sqlite3.Error):
            reserve(self.path, self.vault_id, "github-spec-kit", "new")
        self.assertFalse(self.path.exists())

    def test_wrong_identity_fails_without_reservation(self) -> None:
        with self.assertRaises(ValueError):
            reserve(self.path, "synthetic-vault-B", "github-spec-kit", "bad")
        self.assertEqual(reserve(self.path, self.vault_id, "github-spec-kit", "good"),
                         "GSK-001")

    def test_corrupt_file_fails_without_rewrite(self) -> None:
        original = b"not a SQLite database"
        self.path.write_bytes(original)
        with self.assertRaises(sqlite3.Error):
            reserve(self.path, self.vault_id, "github-spec-kit", "new")
        self.assertEqual(self.path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main(verbosity=2)

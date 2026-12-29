from concurrent.futures import ProcessPoolExecutor
import multiprocessing
import os
from pathlib import Path
from uuid import uuid4

import pytest

from lele_manager.core.editorial_ledger import EditorialLedger, EditorialLedgerError, editorial_prefix


def _ledger(tmp_path: Path) -> EditorialLedger:
    vault_id = str(uuid4())
    return EditorialLedger(tmp_path / "vaults" / vault_id / "editorial-codes.sqlite", vault_id)


def _worker(args: tuple[Path, str, int]) -> str:
    path, vault_id, index = args
    return EditorialLedger(path, vault_id).reserve("github-spec-kit", f"lesson-{index}")


def _initialize_worker(args: tuple[Path, str]) -> bool:
    path, vault_id = args
    try:
        EditorialLedger(path, vault_id).initialize()
    except EditorialLedgerError:
        return False
    return True


@pytest.mark.parametrize("topic,prefix", [
    ("github-spec-kit", "GSK"), ("git", "GIT"), ("git-flow", "GFI"),
    ("a-b", "ABX"), ("123", "LEL"), ("géométrie-symbolique-klein", "GSK"),
])
def test_exact_three_letter_prefix(topic: str, prefix: str) -> None:
    assert editorial_prefix(topic) == prefix


def test_initialization_and_reservations_across_processes(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    assert not ledger.initialized()
    with ProcessPoolExecutor(max_workers=4) as pool:
        initializations = list(pool.map(_initialize_worker, [(ledger.path, ledger.vault_id)] * 4))
        assert initializations.count(True) == 1
        allocations = list(pool.map(_worker, [(ledger.path, ledger.vault_id, i) for i in range(40)]))
    assert set(allocations) == {f"GSK-{i:03d}" for i in range(1, 41)}
    assert ledger.initialized()
    assert ledger.reserve("git-source-kit", "lesson-0") == "GSK-041"


def test_interrupted_initialization_cannot_reinitialize(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    ledger.marker.parent.mkdir(parents=True)
    ledger.marker.write_bytes(b"")
    with pytest.raises(EditorialLedgerError):
        ledger.initialize()
    with pytest.raises(EditorialLedgerError):
        ledger.initialized()
    assert not ledger.path.exists()


@pytest.mark.parametrize("lost", ["database", "marker"])
def test_lost_history_fails_closed(tmp_path: Path, lost: str) -> None:
    ledger = _ledger(tmp_path)
    ledger.initialize()
    ledger.reserve("git", "same-id")
    (ledger.path if lost == "database" else ledger.marker).unlink()
    with pytest.raises(EditorialLedgerError):
        ledger.initialized()
    with pytest.raises(EditorialLedgerError):
        ledger.initialize()
    with pytest.raises(EditorialLedgerError):
        ledger.reserve("git", "same-id")


def test_malformed_db_fails_closed(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    ledger.initialize()
    ledger.path.write_bytes(b"corrupt")
    with pytest.raises(EditorialLedgerError):
        ledger.reserve("git", "new")
    assert ledger.path.read_bytes() == b"corrupt"


def test_no_reuse_after_failed_publication(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    ledger.initialize()
    # No canonical publication occurs after the first durable reservation.
    assert ledger.reserve("git", "same-id") == "GIT-001"
    assert EditorialLedger(ledger.path, ledger.vault_id).reserve("git", "same-id") == "GIT-002"


def test_merge_is_monotonic_and_conflicting_lineage_fails(tmp_path: Path) -> None:
    source = _ledger(tmp_path)
    target = _ledger(tmp_path)
    source.initialize()
    target.initialize()
    assert source.reserve("git", "same-id") == "GIT-001"
    target.merge(source.records())
    assert target.reserve("git", "target") == "GIT-002"
    target.merge(source.records())  # restore older history cannot rewind sequence
    assert target.reserve("git", "target-2") == "GIT-003"
    other = _ledger(tmp_path)
    other.initialize()
    # Same human code AND canonical ID, but independent issuance.
    assert other.reserve("git", "same-id") == "GIT-001"
    before = target.records()
    with pytest.raises(EditorialLedgerError):
        target.merge(other.records())
    assert target.records() == before


def _crash_worker(path: Path, vault_id: str, phase: str) -> None:
    ledger = EditorialLedger(path, vault_id)
    if phase == "initialization":
        ledger.marker.parent.mkdir(parents=True, exist_ok=True)
        with ledger.marker.open("xb") as marker:
            marker.write(b"interrupted initialization")
            marker.flush()
            os.fsync(marker.fileno())
    else:
        ledger.reserve("git", "crashed")
    os._exit(73)


@pytest.mark.parametrize("phase", ["initialization", "publication"])
def test_abrupt_process_exit_preserves_fail_closed_contract(tmp_path: Path, phase: str) -> None:
    ledger = _ledger(tmp_path)
    if phase == "publication":
        ledger.initialize()
    worker = multiprocessing.get_context("spawn").Process(target=_crash_worker, args=(ledger.path, ledger.vault_id, phase))
    worker.start()
    worker.join(timeout=15)
    if worker.is_alive():
        worker.terminate()
        worker.join(timeout=5)
        pytest.fail("synthetic crash worker timed out")
    assert worker.exitcode == 73
    if phase == "initialization":
        with pytest.raises(EditorialLedgerError):
            ledger.initialize()
        assert not ledger.path.exists()
    else:
        assert ledger.reserve("git", "crashed") == "GIT-002"


def _concurrent_first_worker(args: tuple[Path, str, int]) -> str:
    path, vault_id, index = args
    ledger = EditorialLedger(path, vault_id)
    ledger.ensure_initialized()
    return ledger.reserve("git", f"lesson-{index}")


def test_first_save_initialization_race_allows_safe_retry(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    with ProcessPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(_concurrent_first_worker, [(ledger.path, ledger.vault_id, i) for i in range(12)]))
    assert set(codes) == {f"GIT-{i:03d}" for i in range(1, 13)}

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

from scripts.local import backup_restore as backup


@pytest.mark.parametrize(
    "hour,alive,busy,due",
    [
        (5, True, False, True),
        (6, True, True, False),
        (5, False, False, False),
        (12, True, False, False),
    ],
)
def test_scheduled_backup_protects_worker(monkeypatch, hour, alive, busy, due):
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value.fetchone.return_value = (busy,)
    monkeypatch.setattr(backup, "business_now", lambda: datetime(2027, 1, 1, hour))
    monkeypatch.setattr(backup, "is_worker_alive", lambda minutes: alive)
    monkeypatch.setattr(backup, "get_latest_backup_log", lambda conn: None)
    assert backup.scheduled_due(conn) is due


def test_recheck_skips_only_recent_recoverable_archive(tmp_path, monkeypatch):
    archive = tmp_path / "test.dump"
    archive.touch()
    archive.with_suffix(".dump.sha256").touch()
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value.fetchone.return_value = (False,)
    monkeypatch.setattr(backup, "business_now", lambda: datetime(2027, 1, 1, 6))
    monkeypatch.setattr(backup, "is_worker_alive", lambda minutes: True)
    last = dict(
        started_at=datetime.now(UTC),
        success=True,
        integrity_check_passed=True,
        restore_test_passed=True,
        backup_path=str(archive),
    )
    monkeypatch.setattr(backup, "get_latest_backup_log", lambda conn: last)
    assert not backup.scheduled_due(conn)
    last["restore_test_passed"] = False
    assert backup.scheduled_due(conn)


def test_daily_does_not_restore_or_require_drill(monkeypatch, tmp_path):
    monkeypatch.setenv("FQP_RESTORE_TEST_DATABASE_URL", "unexpected")
    monkeypatch.setattr(backup, "scratch_database", lambda: pytest.fail("no scratch server"))

    def archive():
        assert "FQP_RESTORE_TEST_DATABASE_URL" not in backup.os.environ
        return dict(success=True, integrity_check=True, restore_test=None)

    monkeypatch.setattr(backup.verify_backup, "run", archive)
    assert backup.daily_backup()
    assert backup.launch_agent(tmp_path)["ProgramArguments"][-2:] == ["--scheduled", "--daily"]
    path = tmp_path / "a.dump"
    path.touch()
    path.with_suffix(".dump.sha256").touch()
    last = dict(
        started_at=datetime.now(UTC),
        backup_path=str(path),
        success=True,
        integrity_check_passed=True,
        restore_test_passed=None,
    )
    monkeypatch.setattr(backup, "business_now", lambda: datetime(2027, 1, 1, 6))
    monkeypatch.setattr(backup, "is_worker_alive", lambda minutes: True)
    monkeypatch.setattr(backup, "get_latest_backup_log", lambda conn: last)
    assert not backup.scheduled_due(MagicMock(), daily=True)
    assert backup.is_archive_healthy(last)
    assert not backup.is_latest_backup_healthy(last)


@pytest.mark.parametrize("valid,restored", [(False, False), (True, False), (True, True)])
def test_mock_drill_reuses_archive_without_dump(tmp_path, monkeypatch, valid, restored):
    import json
    from contextlib import nullcontext

    path = tmp_path / "sample.dump"
    last = dict(
        started_at=datetime.now(UTC),
        backup_path=str(path),
        success=True,
        integrity_check_passed=True,
    )
    monkeypatch.setattr(backup.verify_backup, "run", lambda: pytest.fail("unexpected backup"))
    monkeypatch.setattr(
        backup.verify_backup, "_verify_backup_integrity", lambda p: dict(integrity_ok=valid)
    )
    scratch = MagicMock(return_value=nullcontext("mock"))
    monkeypatch.setattr(backup, "scratch_database", scratch)
    restore = MagicMock(return_value=restored)
    monkeypatch.setattr(backup.verify_backup, "_test_restore", restore)
    assert backup.rehearsal(tmp_path, last) is restored
    assert scratch.called is valid and restore.called is valid
    assert json.loads((tmp_path / "last-drill.json").read_text())["passed"] is restored

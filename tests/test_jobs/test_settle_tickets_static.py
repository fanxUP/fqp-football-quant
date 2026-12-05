"""Settlement job behavior with an empty queue."""

from contextlib import nullcontext
from unittest.mock import MagicMock, Mock

from scripts.jobs import settle_tickets


def test_empty_queue_keeps_legacy_repairs_and_skips_official_results(monkeypatch):
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchall.return_value = []
    reopened = Mock(return_value=0)
    repair = Mock(return_value={"repaired": 1, "financial_adjusted": 0, "net_delta": 0})
    monkeypatch.setattr(settle_tickets, "get_db", lambda: nullcontext(conn))
    monkeypatch.setattr(settle_tickets, "reopen_orphaned_settled_real_tickets", reopened)
    monkeypatch.setattr(settle_tickets, "repair_legacy_real_settlements", repair)

    outcome = settle_tickets.run()

    reopened.assert_called_once_with(conn)
    repair.assert_called_once_with(conn)
    assert outcome["settled"] == 0
    assert outcome["legacy_repairs"]["repaired"] == 1
    assert "FROM official_results" not in cur.execute.call_args.args[0]
    cur.execute.assert_called_once()


def test_dry_run_does_not_open_database(monkeypatch):
    get_db = Mock()
    monkeypatch.setattr(settle_tickets, "get_db", get_db)

    assert settle_tickets.run(dry_run=True)["status"] == "dry_run"
    get_db.assert_not_called()

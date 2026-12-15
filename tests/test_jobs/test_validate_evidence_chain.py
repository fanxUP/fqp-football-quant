from contextlib import nullcontext

from scripts.jobs import validate_evidence_chain as audit


def test_empty_audit_has_no_sample(mock_conn, monkeypatch):
    conn, cur = mock_conn
    monkeypatch.setattr(audit, "get_db", lambda: nullcontext(conn))
    cur.fetchall.return_value = []
    assert audit._run_impl()["total_audited"] == 0
    cur.execute.assert_called_once()


def test_audit_read_only_preview(mock_conn, monkeypatch):
    conn, cur = mock_conn
    monkeypatch.setattr(audit, "get_db", lambda: nullcontext(conn))
    cur.fetchall.return_value = [(1, None)] + [(i, "model_prediction") for i in range(2, 14)]
    result = audit._run_impl(dry_run=True)
    assert result["broken_chains"] == 12 and len(result["broken_details"]) == 10
    assert "INSERT" not in cur.execute.call_args.args[0]
    conn.commit.assert_not_called()

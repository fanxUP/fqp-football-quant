from __future__ import annotations

from contextlib import nullcontext

from apps.backend.src.services import odds_match_overview


class _Cursor:
    def __init__(self, match_row, snapshot_rows=()):
        self.match_row = match_row
        self.snapshot_rows = list(snapshot_rows)
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def execute(self, query, params):
        self.calls.append((query, params))

    def fetchone(self):
        return self.match_row

    def fetchall(self):
        return self.snapshot_rows


class _Connection:
    def __init__(self, cursor):
        self.cursor_value = cursor

    def cursor(self):
        return self.cursor_value


def test_match_odds_overview_returns_first_latest_sample_and_market_reference(monkeypatch):
    cursor = _Cursor(
        (19, "complete", "periodic", None),
        [
            (1, 19, "spf", "h", "主胜", 2.1, None, "2026-12-31T09:00:00", True, True),
            (3, 19, "spf", "h", "主胜", 1.95, None, "2026-12-31T11:00:00", True, True),
            (4, 19, "rqspf", "h", "让胜", 1.8, -1.0, "2026-12-31T11:00:00", True, False),
        ],
    )
    monkeypatch.setattr(odds_match_overview, "get_db", lambda: nullcontext(_Connection(cursor)))
    monkeypatch.setattr(
        odds_match_overview,
        "read_market_reference",
        lambda ids: {19: {"bet365": {"opening": [2.1, 3.1, 3.3], "latest": [2.0, 3.0, 3.5]}}},
    )

    result = odds_match_overview.get_match_odds_overview(19)

    assert result["status"] == "ok"
    assert result["match_id"] == 19
    assert result["capture_status"]["status"] == "complete"
    assert [point["sp_value"] for point in result["plays"]["spf"]] == [2.1, 1.95]
    assert result["plays"]["rqspf"][0]["handicap"] == -1.0
    assert result["plays"]["bf"] == []
    assert result["reference_1x2"]["bet365"]["latest"] == [2.0, 3.0, 3.5]
    assert result["reference_unavailable"] is False
    assert len(cursor.calls) == 2
    assert "NTILE(24)" in cursor.calls[1][0]


def test_match_odds_overview_stops_before_odds_read_when_match_is_missing(monkeypatch):
    cursor = _Cursor(None)
    monkeypatch.setattr(odds_match_overview, "get_db", lambda: nullcontext(_Connection(cursor)))
    monkeypatch.setattr(
        odds_match_overview,
        "read_market_reference",
        lambda _ids: (_ for _ in ()).throw(AssertionError("reference lookup should not run")),
    )

    assert odds_match_overview.get_match_odds_overview(99) == {"status": "not_found", "match_id": 99}
    assert len(cursor.calls) == 1

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

from apps.backend.src.services import english_progress as progress
from scripts import english_score_history


def test_atomic_reports_are_read_only_and_separate_failure_modes(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    raw.mkdir()
    for mid in ("1", "2", "3"):
        for page in progress.PAGES:
            (raw / (mid + page)).touch()
    (raw / "4eu.tmp").touch()
    (tmp_path / "games").write_text(
        "".join(f"{mid},36,2025-2026,1,2,2025-12-01 00:00:00,1,1,0\n" for mid in range(1, 2316))
    )
    (tmp_path / "issues.csv").write_text(
        "mid,error\n2,ValueError('kickoff')\n3,europe/2 KeyError\n"
    )
    details = tmp_path / "details.csv"
    details.write_text(
        "mid,league,season,market,cid,nraw,npre,issue\n"
        + "".join(
            f"{mid},36,2025-2026,{market},{cid},2,1,{issue}\n"
            for mid in (1, 3)
            for market, cid in progress.EXPECTED
            for issue in ["KeyError" if mid == 3 and cid == "2" else ""]
        )
    )
    monkeypatch.setattr(progress, "DATA", tmp_path)
    game = SimpleNamespace(
        league=36,
        season="2025-2026",
        goals=(0, 0),
        mid=1,
        exclusion=None,
        release=datetime(2025, 12, 1, tzinfo=UTC),
    )
    monkeypatch.setattr(english_score_history, "load_games", lambda _: [game])
    before = {f: f.stat().st_mtime_ns for f in tmp_path.rglob("*")}
    result = progress.snapshot(MagicMock(), tmp_path)
    assert result["available"] and result["etaMinutes"] is None
    group = result["groups"][0]
    assert group["published"] is None and group["eligible"] == 1
    assert (group["pages"], group["downloaded"], group["checked"], group["passed"]) == (27, 3, 3, 1)
    assert group["quotes"] == 33 and [i["mid"] for i in group["issues"]] == ["2", "3"]
    assert before == {f: f.stat().st_mtime_ns for f in tmp_path.rglob("*")}
    details.write_text(
        "mid,league,season,market,cid,nraw,npre,issue\n1,36,2025-2026,asian,999,1,1,\n"
    )
    failed = progress.snapshot(MagicMock(), tmp_path)
    assert not failed["available"] and "passed" not in failed["groups"][0]


def test_publication_requires_expected_sources_and_stable_database(tmp_path):
    path = tmp_path / "published.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE odds(match_id,odds_type,company_id,source)")
        db.executemany(
            "INSERT INTO odds VALUES(?,?,?,?)",
            [
                (mid, market, cid, "1x2d" if mid == 1 and market == "europe" else "vip")
                for mid in (1, 2)
                for market, cid in progress.EXPECTED
            ],
        )
        db.commit()
    assert progress.published_ids(path) == {"1"}
    (tmp_path / "published.db-wal").write_bytes(b"pending")
    assert progress.published_ids(path) is None


def test_review_requires_publication_and_complete_series():
    rows = [
        dict(
            mid="1",
            market=m,
            cid=c,
            issue="",
            npre="2",
            last_at="2025-12-06 03:59:00",
            season="2025-2026",
        )
        for m, c in progress.EXPECTED
    ]
    group = dict(parsed=0, quotes=0, europe=0, asian=0, overunder=0, season="2025-2026")
    failures = {"1": ["开赛时间缺失或冲突"]}
    seen = {}
    targets = {"1": (group, "2025-12-06 04:10:00")}
    progress.merge_reviews(rows, set(), failures, seen, targets)
    progress.merge_reviews(rows[:-1], {"1"}, failures, seen, targets)
    assert failures["1"] and not seen
    progress.merge_reviews(rows, {"1"}, failures, seen, targets)
    assert not failures["1"] and group["quotes"] == 34 and group["parsed"] == 17


def test_partial_snapshot_is_not_a_complete_match(tmp_path):
    path = tmp_path / "snap.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("create table odds(match_id,odds_type,company_id,source)")
        db.executemany(
            "insert into odds values(1,?,?,?)",
            [
                ("asian", 3, "vip"),
                ("europe", 2, "1x2d"),
                ("asian", 8, "1x2d"),
                ("asian", 999, "vip"),
            ],
        )
    assert progress.published_groups(path) == {"1": 2}
    assert progress.published_ids(path) == set()

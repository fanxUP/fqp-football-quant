import sqlite3
from contextlib import closing

import pytest

from scripts import publish_english_odds as release


def test_approval():
    rows = [(m, c, "", 2, 1, "03:00", "03:59") for m, c in release.EXPECTED]
    assert release.eligible(rows, "04:00")
    assert not release.eligible(rows, "03:59")
    assert not release.eligible(rows[:-1], "04:00")
    assert not release.eligible(rows[:-1] + [rows[0]], "04:00")
    assert not release.eligible([(*r[:2], "bad", *r[3:]) for r in rows], "04:00")


def test_partial_release_rollback_and_repeat(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "JOB", tmp_path)
    target = tmp_path / "target.db"
    stage = tmp_path / "stage.db"
    games = {"1": ["1", "36", "S", "2", "3", "2025-12-06 04:10:00"]}
    for path in (target, stage):
        with closing(sqlite3.connect(path)) as db, db:
            for table in release.TABLES:
                db.execute(
                    f"create table {table}(match_id integer,company_id integer,odds_type text,source text)"
                )
            if path == target:
                db.executescript(
                    "create table league_results(match_id,league_id,season,home_id,away_id,match_time); insert into league_results values(1,36,'S',2,3,'2025-12-06 04:10')"
                )
            else:
                db.executescript(
                    "create table approved_groups(match_id,market,cid,npre);insert into odds values(2,1,'asian','vip')"
                )
                for m, c in release.EXPECTED:
                    db.execute("insert into approved_groups values(1,?,?,1)", (m, int(c)))
                    db.execute(
                        "insert into odds values(1,?,?,?)",
                        (c, m, "vip" if m != "europe" else "1x2d"),
                    )
    with pytest.raises(ValueError):
        release.publish(target, stage, games)
    with closing(sqlite3.connect(target)) as db:
        assert db.execute("select count(*) from odds").fetchone() == (0,)
    with closing(sqlite3.connect(stage)) as db, db:
        db.execute("insert into odds_history select * from odds")
    release.publish(target, stage, games)
    release.publish(target, stage, games)
    with closing(sqlite3.connect(target)) as db, db:
        assert db.execute("select count(*) from odds").fetchone() == (17,)
        db.execute("delete from odds_history")
    with pytest.raises(ValueError, match="conflict"):
        release.publish(target, stage, games)


def test_failed_company_does_not_block_valid_series():
    rows = [(m, c, "", 3, 2, "03:00", "03:59") for m, c in release.EXPECTED]
    bad = (*rows[0][:2], "empty", 0, 0, None, None)
    assert release.approved_groups([bad, *rows[1:]], "04:00", "cli failed") == rows[1:]
    assert release.approved_groups(rows[1:], "04:00", "cli failed") == rows[1:]
    assert release.approved_groups(rows, "04:00", "identity conflict") == []
    assert release.approved_groups(rows, "04:00", "cli failed") == []
    assert release.approved_groups(rows, "03:59", "") == []
    assert release.approved_groups(rows[:-1] + [rows[0]], "04:00", "") == []


def test_insert_only_approved_keys_and_add_missing_company_later(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "JOB", tmp_path)
    target, stage = tmp_path / "main.db", tmp_path / "stage.db"
    games = {"9": ["9", "36", "S", "2", "3", "2025-12-06 04:10:00"]}
    for path in (target, stage):
        with closing(sqlite3.connect(path)) as db, db:
            for table in release.TABLES:
                db.execute(f"create table {table}(match_id,company_id,odds_type,source)")
                if path == stage:
                    db.executemany(f"insert into {table} values(9,?,'asian','vip')", [(1,), (3,)])
            if path == stage:
                db.executescript(
                    "create table approved_groups(match_id,market,cid,npre); insert into approved_groups values(9,'asian',3,1)"
                )
            else:
                db.executescript(
                    "create table league_results(match_id,league_id,season,home_id,away_id,match_time); insert into league_results values(9,36,'S',2,3,'2025-12-06 04:10')"
                )
    assert release.publish(target, stage, games) == 1
    with closing(sqlite3.connect(target)) as db:
        for table in release.TABLES:
            assert db.execute(f"select company_id from {table}").fetchall() == [(3,)]
    with closing(sqlite3.connect(stage)) as db, db:
        db.execute("insert into approved_groups values(9,'asian',1,1)")
    assert release.publish(target, stage, games) == 1
    assert release.publish(target, stage, games) == 0

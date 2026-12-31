"""Publish audited English odds by match, market and company. Default is a rehearsal on a backup."""

import argparse
import csv
import hashlib
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

from apps.backend.src.services.english_progress import DATA, EXPECTED, JOB

REVIEW = JOB.parent / "review1249"
TARGET = DATA / "sources/titan007/titan007.db"
PAGES = ["eu"] + [p + c for c in ("", "8", "12", "1") for p in ("handicap", "overunder")]
TABLES = ("odds", "odds_history")
FIX = "2798227"


def require(value, message):
    if not value:
        raise ValueError(message)


def backup(src, dst):
    require(not dst.exists(), "backup already exists")
    with (
        closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as s,
        closing(sqlite3.connect(dst)) as d,
    ):
        s.backup(d, pages=1024)
        require(d.execute("pragma integrity_check").fetchall() == [("ok",)], "backup integrity")


def manifest():
    sql = """copy (select source_match_id,source_competition_id,source_season,source_home_team_id,source_away_team_id,kickoff_at at time zone 'Asia/Shanghai',official_match_id,home_goals,away_goals from football_history_matches where batch_id=3 and match_status='finished' order by 2,3,6,1) to stdout with csv"""
    data = subprocess.check_output(
        ["/opt/homebrew/bin/psql", "-X", "-d", "fqp", "-At", "-v", "ON_ERROR_STOP=1", "-c", sql],
        text=True,
    )
    games = list(csv.reader((JOB / "games").read_text().splitlines()))
    require(
        len(games) == len({g[0] for g in games}) == 2315
        and games == list(csv.reader(data.splitlines())),
        "batch mismatch",
    )
    return games


def eligible(rows, kickoff):
    return (
        len(rows) == 17
        and {(m, c) for m, c, *_ in rows} == EXPECTED
        and all(
            not issue and raw >= pre > 0 and first and last and first <= last < kickoff
            for _, _, issue, raw, pre, first, last in rows
        )
    )


def approved_groups(rows, kickoff, error):
    """A failed CLI can still have verified keys. Never relax match-level identity checks."""
    if error not in ("", "cli failed"):
        return []
    keys = {(market, cid) for market, cid, *_ in rows}
    if len(keys) != len(rows) or not keys.issubset(EXPECTED):
        return []
    if error and keys == EXPECTED and not any(row[2] for row in rows):
        return []
    return [
        r
        for r in rows
        if r[2] == "" and r[3] >= r[4] > 0 and r[5] and r[6] and r[5] <= r[6] < kickoff
    ]


def publish(path, stage, games):
    """Copy only the audited keys. Compare both tables on retries, never overwrite."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=3)) as db, db:
        db.execute("attach ? as s", (stage.as_uri() + "?mode=ro",))
        db.execute("begin immediate")
        count = history = 0
        for mid, market, cid, npre in db.execute(
            "select match_id,market,cid,npre from s.approved_groups"
        ):
            g = games[str(mid)]
            row = db.execute(
                "select league_id,season,home_id,away_id,datetime(match_time) from main.league_results where match_id=?",
                (mid,),
            ).fetchone()
            require(row and list(map(str, row)) == g[1:6], mid)
            require((market, str(cid)) in EXPECTED and npre > 0, mid)
            source = "1x2d" if market == "europe" else "vip"
            key = (mid, cid, market, source)
            predicate = " where match_id=? and company_id=? and odds_type=? and source=?"
            copied = []
            for table in TABLES:
                staged = f"select * from s.{table}" + predicate
                target = f"select * from main.{table}" + predicate
                expected = db.execute(staged, key).fetchall()
                require(len(expected) == 1 if table == "odds" else len(expected) >= npre, key)
                prior = db.execute(target, key).fetchall()
                copied.append(not prior)
                if not prior:
                    db.execute(f"insert into main.{table} " + staged, key)
                    prior = db.execute(target, key).fetchall()
                require(
                    len(prior) == len(expected) and set(prior) == set(expected), f"conflict {key}"
                )
            require(copied[0] == copied[1], f"conflict incomplete target {key}")
            if copied[0]:
                count += 1
                history += len(expected)
        require(not (JOB / "stop").exists(), "paused")
        if count:
            require(db.execute("pragma main.integrity_check").fetchall() == [("ok",)], "integrity")
        print("new individual groups, history", count, history, flush=True)
        return count


def prepare(db, games, *, partial_only=False):
    db.execute("attach ? as review", ((REVIEW / "isolated.db").as_uri() + "?mode=ro",))
    old = db.execute("select digest,error from checked where mid=?", (FIX,)).fetchone()
    require(old and "conflicting odds kickoff" in old[1], "review mismatch")
    require(
        db.execute("select digest,error from review.checked where mid=?", (FIX,)).fetchone()
        == (old[0], ""),
        "review digest",
    )
    require(
        db.execute(
            "select datetime(match_time) from review.league_results where match_id=?", (FIX,)
        ).fetchone()
        == ("2025-12-06 04:00:00",),
        "review time",
    )
    for table, key in (
        ("checked", "mid"),
        ("coverage", "mid"),
        ("odds", "match_id"),
        ("odds_history", "match_id"),
    ):
        db.execute(f"delete from main.{table} where {key}=?", (FIX,))
        db.execute(f"insert into main.{table} select * from review.{table} where {key}=?", (FIX,))
    db.execute("create table approved(match_id integer primary key, digest text, npre int)")
    db.execute("""create table approved_groups(match_id integer, market text, cid integer,
        npre integer, digest text, primary key(match_id,market,cid))""")
    for mid, league, y, _h, _a, k, *_ in games:
        check = db.execute("select digest,error from checked where mid=?", (mid,)).fetchone()
        if not check:
            continue
        if mid == FIX:
            require(k == "2025-12-06 04:10:00", "unexpected kickoff")
            k = "2025-12-06 04:00:00"
        rows = db.execute(
            "select market,cid,issue,nraw,npre,first_at,last_at from coverage where mid=? and league=? and season=?",
            (mid, league, y),
        ).fetchall()
        approved = approved_groups(rows, k, check[1])
        complete = eligible(rows, k)
        if not approved or (partial_only and complete):
            continue
        digest = hashlib.sha256()
        for suffix in PAGES:
            digest.update((JOB / "raw" / (mid + suffix)).read_bytes())
        require(digest.hexdigest() == check[0], mid)
        db.executemany(
            "insert into approved_groups values(?,?,?,?,?)",
            [(mid, r[0], r[1], r[4], check[0]) for r in approved],
        )
        if not complete:
            continue
        db.execute("insert into approved values(?,?,?)", (mid, check[0], sum(r[4] for r in rows)))
    db.commit()
    print(
        "approved, pregame",
        db.execute("select count(*),sum(npre) from approved").fetchone(),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--partial-only", action="store_true", help="Only revisit matches with missing groups"
    )
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    games = manifest()
    index = {g[0]: g for g in games}
    folder = Path(tempfile.mkdtemp(prefix="odds-release-", dir=JOB.parent))
    print(folder, flush=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp) / "stage.db"
        backup(JOB / "isolated.db", stage)
        with closing(sqlite3.connect(stage.as_uri(), uri=True)) as db:
            prepare(db, games, partial_only=args.partial_only)
            with (folder / "approved.csv").open("w") as out:
                csv.writer(out).writerows(db.execute("select * from approved"))
            with (folder / "groups.csv").open("w") as out:
                csv.writer(out).writerows(db.execute("select * from approved_groups"))
        backup(TARGET, folder / "before.db")
        trial = Path(tmp) / "trial.db"
        backup(folder / "before.db", trial)
        publish(trial, stage, index)
        if args.apply:
            require(manifest() == games and not (JOB / "stop").exists(), "changed")
            publish(TARGET, stage, index)
            print("committed", flush=True)


if __name__ == "__main__":
    main()

"""Single and multi-match prototypes. Requires local PostgreSQL binaries, never a configured database."""

import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import psycopg2
import pytest
from psycopg2.extras import Json

from scripts.official_crawler import parse_matches_from_response
from scripts.official_cutoff_rehearsal import _parse, group_response, replay_observations
from tests.test_scripts.test_official_cutoff_rehearsal import DAY, observation


@pytest.fixture(scope="module")
def cluster():
    if not all(shutil.which(tool) for tool in ("initdb", "pg_ctl")):
        pytest.skip("requires local PostgreSQL binaries")
    with tempfile.TemporaryDirectory(dir="/tmp") as root:
        data = root + "/db"

        def run(*args):
            subprocess.run(args, check=True, stdout=subprocess.DEVNULL)

        run("initdb", "-D", data, "-A", "trust", "--locale=C", "-E", "UTF8")
        ctl = ["pg_ctl", "-D", data, "-w"]
        run(*ctl, "-l", root + "/log", "-o", f"-k {root} -h ''", "start")
        try:
            yield root
        finally:
            run(*ctl, "-m", "immediate", "stop")


@pytest.fixture
def pair(cluster):
    def connect():
        conn = psycopg2.connect(
            host=cluster, hostaddr="", dbname="postgres", options="-c statement_timeout=8000"
        )
        conn.set_session(isolation_level="READ COMMITTED")
        return conn

    with closing(connect()) as a, closing(connect()) as b:
        with a, a.cursor() as cur:
            cur.execute("SHOW data_directory")
            if not Path(cur.fetchone()[0]).samefile(Path(cluster) / "db"):
                raise RuntimeError("expected private test cluster")
            cur.execute("""
                DROP SCHEMA IF EXISTS rehearsal CASCADE;
                CREATE SCHEMA rehearsal;
                CREATE TABLE rehearsal.fixture(id int primary key, active jsonb);
                INSERT INTO rehearsal.fixture VALUES (1,NULL);
                CREATE TABLE rehearsal.requests(id text primary key, event jsonb);
                CREATE TABLE rehearsal.writes(id text, kind text, primary key(id,kind));
                CREATE VIEW rehearsal.strict_read AS
                    SELECT active FROM rehearsal.fixture
                    WHERE NOT EXISTS (SELECT FROM rehearsal.requests WHERE event IS NULL);
            """)
        yield a, b


def reserve(conn, *events):
    with conn, conn.cursor() as cur:
        for e in events:
            cur.execute("INSERT INTO rehearsal.requests VALUES (%s,NULL)", (e["request_id"],))


def write(conn, e, fail=False):
    key = e["request_id"]
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM rehearsal.fixture WHERE id=1 FOR UPDATE")
        cur.execute("SELECT event FROM rehearsal.requests WHERE id=%s", (key,))
        (old,) = cur.fetchone()
        if old is not None:
            if old != e:
                raise ValueError("changed replay")
            return
        cur.execute("UPDATE rehearsal.requests SET event=%s WHERE id=%s", (Json(e), key))
        cur.execute("SELECT event FROM rehearsal.requests WHERE event IS NOT NULL")
        active = replay_observations([x for (x,) in cur], DAY)
        cur.execute(
            "UPDATE rehearsal.fixture SET active=%s WHERE id=1", (Json(active) if active else None,)
        )
        for kind in ("market", "snapshot", "receipt"):
            cur.execute("INSERT INTO rehearsal.writes VALUES (%s,%s)", (key, kind))
            if fail and kind == "snapshot":
                cur.execute("SELECT 1/0")


def read(conn):
    with conn.cursor() as cur:
        cur.execute("""SELECT active,(SELECT active FROM rehearsal.strict_read),
                       (SELECT count(*) FROM rehearsal.writes),
                       (SELECT count(*) FROM rehearsal.requests WHERE event IS NOT NULL)
                       FROM rehearsal.fixture""")
        return cur.fetchone()


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("start,stop", [(3, "18:00"), (3, ""), (1, "18:00")])
def test_wait_and_replay(pair, reverse, start, stop):
    a, b = pair
    old = observation("old", 1, 2)
    new = observation("new", start, 4, stop)
    first, second = (new, old) if reverse else (old, new)
    reserve(a, first, second)
    write(a, first)
    waiter = b.get_backend_pid()

    def finish():
        with b:
            write(b, second)

    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(finish)
        try:
            wait_for_lock(a, waiter)
            assert read(a)[1] is None
            a.commit()
        finally:
            a.rollback()
        job.result()
    expected = replay_observations([old, new], DAY)
    assert (expected is None) == (start == 1 or not stop)
    if expected:
        assert expected["request"]["request_id"] == "new"
    with a:
        assert read(a) == (expected, expected, 6, 2)
        write(a, old)
        assert read(a) == (expected, expected, 6, 2)


def test_pending_failure_and_retry(pair):
    a, b = pair
    old = observation("old", 1, 2)
    revoke = observation("new", 3, 4, "")
    reserve(a, old)
    with a:
        write(a, old)
    prior = replay_observations([old], DAY)
    assert prior and read(b) == (prior, prior, 3, 1)
    reserve(a, revoke)
    assert read(b) == (prior, None, 3, 1)
    with pytest.raises(psycopg2.errors.DivisionByZero), a:
        write(a, revoke, fail=True)
    assert read(b) == (prior, None, 3, 1)
    with a:
        write(a, revoke)
        assert read(b) == (prior, None, 3, 1)
    assert read(b) == (None, None, 6, 2)


def test_changed_replay_cannot_restore_revoked_value(pair):
    a, b = pair
    revoked = observation("same", 1, 2, "")
    reserve(a, revoked)
    with a:
        write(a, revoked)
    with pytest.raises(ValueError, match="changed replay"), a:
        write(a, observation("same", 1, 2))
    assert read(b) == (None, None, 3, 1)


@pytest.fixture
def slate(pair):
    a, b = pair
    with a, a.cursor() as cur:
        cur.execute("""
        CREATE TABLE rehearsal.games(id int primary key, day date, code text, revision int default 0, kickoff timestamp);
        INSERT INTO rehearsal.games VALUES
          (101,'2026-12-26','001'),(102,'2026-12-27','001'),(103,'2026-12-26','002');
        UPDATE rehearsal.games SET kickoff=day+time '20:00';
        CREATE FUNCTION rehearsal.bump() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN NEW.revision := OLD.revision+1; RETURN NEW; END $$;
        CREATE TRIGGER bump BEFORE UPDATE OF day,code,kickoff ON rehearsal.games
          FOR EACH ROW EXECUTE FUNCTION rehearsal.bump();
        CREATE TABLE rehearsal.attempt(
          req text, game int references rehearsal.games, started int, deadline int,
          ended int, cutoff timestamp, revision int default 0, primary key(req,game), check(started<deadline));
        INSERT INTO rehearsal.attempt
          SELECT 'base',id,0,2,1,day+time '19:00' FROM rehearsal.games;
        CREATE VIEW rehearsal.available AS
          SELECT x.game,x.cutoff FROM rehearsal.attempt x
          WHERE x.cutoff IS NOT NULL AND x.ended IS NOT NULL
          AND NOT EXISTS (SELECT FROM rehearsal.attempt y
            WHERE y.game=x.game AND y.req<>x.req
            AND (y.ended IS NULL OR y.ended>=x.started));
        """)
    return pair


def register(conn, req, scope, start=3, end=8):
    # None covers the entire frozen slate. Explicit scopes restrict permitted writes.
    with conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO rehearsal.attempt(req,game,started,deadline,revision)
            SELECT %s,id,%s,%s,revision FROM rehearsal.games WHERE %s OR id=ANY(%s) ORDER BY id FOR SHARE""",
            (req, start, end, scope is None, scope or []),
        )
        if not cur.rowcount or (scope is not None and cur.rowcount != len(scope)):
            raise ValueError("invalid scope")


def finish_game(conn, req, row, now):
    with conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE rehearsal.attempt a SET ended=%s, cutoff=%s
           FROM rehearsal.games g WHERE g.id=a.game AND a.req=%s AND a.ended IS NULL
           AND a.started<=%s AND %s<a.deadline
           AND (g.id,g.day,g.code)=(%s,%s,%s)""",
            (
                now,
                row["sale_stop_time"],
                req,
                now,
                now,
                row["raw_json"]["matchId"],
                row["business_date"],
                row["official_match_code"],
            ),
        )
        return cur.rowcount


def visible(conn):
    with conn, conn.cursor() as cur:
        cur.execute("SELECT game,to_char(cutoff,'DD HH24:MI') FROM rehearsal.available")
        return dict(cur.fetchall())


def card():
    blocks = []
    for game, day in [(101, DAY), (102, "2026-12-27")]:
        raw = observation("sample", 3, 4, "18:00")["raw"]
        raw.update(matchId=game, matchNumStr="001", matchDate=day)
        for pool in raw["poolList"]:
            pool["poolCloseDate"] = day
        blocks.append({"businessDate": day, "subMatchList": [raw]})
    return parse_matches_from_response({"matchInfoList": blocks}, DAY)


def test_cross_day_partial_failure(slate):
    a, b = slate
    first, second = card()
    register(a, "card", [101, 102])
    assert visible(b) == {103: "26 19:00"}
    assert not finish_game(a, "card", second | {"business_date": DAY}, 4)
    assert finish_game(a, "card", first, 4)
    assert finish_game(a, "card", second | {"sale_stop_time": None}, 4)
    assert visible(b) == {101: "26 18:00", 103: "26 19:00"}
    register(a, "retry", [102], 5, 9)
    assert not finish_game(a, "retry", first, 6)
    assert finish_game(a, "retry", second, 6)
    assert visible(b) == {101: "26 18:00", 102: "27 18:00", 103: "26 19:00"}


@pytest.mark.parametrize("scope", [None, [101]])
def test_restart_timeout_and_late_response(slate, cluster, scope):
    a, b = slate
    first, second = card()
    register(a, "lost", scope)
    a.close()
    unaffected = {} if scope is None else {102: "27 19:00", 103: "26 19:00"}
    assert visible(b) == unaffected
    with closing(psycopg2.connect(host=cluster, hostaddr="", dbname="postgres")) as worker:
        assert not finish_game(worker, "lost", first, 8)
        with worker, worker.cursor() as cur:
            cur.execute(
                """UPDATE rehearsal.attempt SET ended=deadline
                WHERE ended IS NULL AND deadline<=%s""",
                (8,),
            )
            assert cur.rowcount == (3 if scope is None else 1)
        assert visible(b) == unaffected
        register(worker, "overlap", [101], 8, 11)
        assert finish_game(worker, "overlap", first, 9)
        assert visible(b) == unaffected
        register(worker, "fresh", [101], 10, 14)
        assert finish_game(worker, "fresh", first, 11)
        assert not finish_game(worker, "lost", first | {"sale_stop_time": None}, 12)
        assert visible(b) == {**unaffected, 101: "26 18:00"}
        if scope is None:
            register(worker, "second", [102], 12, 16)
            assert finish_game(worker, "second", second, 13)
            assert visible(b) == {101: "26 18:00", 102: "27 18:00"}


def test_partial_overlap_and_invalid_scope(slate):
    a, b = slate
    first, second = card()
    with pytest.raises(ValueError, match="invalid scope"):
        register(a, "invalid", [101, 999])
    assert len(visible(b)) == 3
    register(a, "both", [101, 102])
    register(b, "one", [102], 4, 9)
    assert finish_game(a, "both", first, 5)
    assert finish_game(a, "both", second, 5)
    assert visible(b) == {101: "26 18:00", 103: "26 19:00"}
    assert finish_game(b, "one", second, 6)
    assert visible(a) == {101: "26 18:00", 103: "26 19:00"}
    register(a, "clean", [102], 7, 10)
    assert finish_game(a, "clean", second, 8)
    assert visible(b) == {101: "26 18:00", 102: "27 18:00", 103: "26 19:00"}


@pytest.fixture
def journal(slate):
    a, b = slate
    with a, a.cursor() as cur:
        cur.execute("""
        DELETE FROM rehearsal.attempt;
        ALTER TABLE rehearsal.attempt ADD raw jsonb, ADD failure text, ADD identity_key jsonb,
            ADD missing boolean NOT NULL DEFAULT false;
        CREATE TABLE rehearsal.clock(tick int NOT NULL);
        INSERT INTO rehearsal.clock VALUES (0);
        CREATE VIEW rehearsal.proven AS
        SELECT x.game,x.req,x.cutoff FROM rehearsal.attempt x
        JOIN rehearsal.games g ON g.id=x.game AND g.revision=x.revision
        WHERE x.cutoff IS NOT NULL AND x.ended IS NOT NULL
        AND NOT EXISTS (
          SELECT FROM rehearsal.attempt y WHERE y.game=x.game AND y.revision=x.revision AND y.req<>x.req
          AND (y.ended IS NULL OR (y.ended>=x.started AND
              (y.started<=x.ended OR NOT y.missing
               OR y.identity_key IS DISTINCT FROM x.identity_key))))
        AND NOT EXISTS (
          SELECT FROM rehearsal.attempt y JOIN rehearsal.attempt z
          ON y.game=z.game AND y.req<>z.req
          WHERE y.game=x.game AND y.revision=x.revision AND z.revision=x.revision AND y.started>x.ended AND z.started>x.ended
            AND y.started<=z.ended AND z.started<=y.ended);
        """)
    return a, b


def accept_block(conn, req, block, now):
    return accept_response(conn, req, [block], now)


def accept_response(conn, req, blocks, now):
    with conn, conn.cursor() as cur:
        return write_response(cur, req, blocks, now)


def write_response(cur, req, blocks, now):
    groups = group_response(blocks)
    # Wait for slate edits before reading revisions in the next READ COMMITTED statement.
    cur.execute(
        """SELECT g.id FROM rehearsal.games g JOIN rehearsal.attempt a ON a.game=g.id
                   WHERE a.req=%s AND g.id=ANY(%s) ORDER BY g.id FOR UPDATE OF g""",
        (req, list(groups)),
    )
    # Expiry only locks attempts. Sample the simulated clock after both lock sets.
    cur.execute(
        """SELECT game FROM rehearsal.attempt WHERE req=%s AND game=ANY(%s)
           ORDER BY game FOR UPDATE""",
        (req, list(groups)),
    )
    cur.execute("SELECT tick FROM rehearsal.clock")
    admitted = max(now, cur.fetchone()[0])
    count = 0
    for game, item in groups.items():
        if item is None:
            cur.execute(
                """UPDATE rehearsal.attempt a SET ended=%s,failure='conflict'
                FROM rehearsal.games g WHERE a.game=g.id AND a.revision=g.revision
                AND a.game=%s AND a.req=%s AND a.ended IS NULL
                AND a.started<=%s AND %s<a.deadline""",
                (now, game, req, now, admitted),
            )
            continue
        day, raw = item
        if not day:
            continue
        parsed = _parse(raw, day)
        if not parsed:
            continue
        identity, row = parsed
        cur.execute(
            """
            UPDATE rehearsal.attempt a SET ended=%s,cutoff=%s,raw=%s,
                identity_key=%s,missing=%s
            FROM rehearsal.games g WHERE a.game=g.id AND a.req=%s
            AND a.ended IS NULL AND a.started<=%s AND %s<a.deadline
            AND a.revision=g.revision AND g.kickoff=%s
            AND (g.id,g.day,g.code)=(%s,%s,%s)""",
            (
                now,
                row["sale_stop_time"],
                Json(raw),
                Json([*identity[:-1], sorted(identity[-1])]),
                not row["_sale_stop_time_present"],
                req,
                now,
                admitted,
                row["kickoff_time"],
                game,
                day,
                row["official_match_code"],
            ),
        )
        count += cur.rowcount
    return count


def compare_replay(conn):
    with conn, conn.cursor() as cur:
        cur.execute(
            "SELECT game,req,to_char(cutoff,'YYYY-MM-DD\"T\"HH24:MI:SS') FROM rehearsal.proven"
        )
        actual = sorted(cur.fetchall())
        cur.execute("""SELECT game,day::text,req,started,ended,raw,failure FROM rehearsal.attempt a
                       JOIN rehearsal.games g ON id=game AND a.revision=g.revision ORDER BY started DESC""")
        logs = {}
        pending = set()
        for game, day, req, start, end, raw, failure in cur:
            if end is None:
                pending.add(game)
                continue
            event = dict(request_id=req, start=start, received=end, endpoint="getMatchListV1.qry")
            event.update(dict(raw=raw) if raw is not None else dict(failure=failure or "timeout"))
            logs.setdefault((game, day), []).append(event)
    expected = []
    for (game, day), events in logs.items():
        proof = replay_observations(events, day)
        if proof and game not in pending:
            expected.append(
                (game, proof["request"]["request_id"], proof["proof"]["sale_stop_time"])
            )
    assert actual == sorted(expected)
    return {game: req for game, req, _ in actual}


def block(game=101, stop="19:00", **changes):
    day = "2026-12-27" if game == 102 else DAY
    raw = observation("sample", 0, 1, stop)["raw"]
    raw.update(matchId=game, matchNumStr="001", matchDate=day)
    for pool in raw["poolList"]:
        if stop is not None:
            pool["poolCloseDate"] = day
    return dict(businessDate=day, subMatchList=[raw | changes])


def expire(conn, now):
    with conn, conn.cursor() as cur:
        return scan_due(cur, now)


def scan_due(cur, now):
    cur.execute(
        """WITH due AS MATERIALIZED (
            SELECT game,req FROM rehearsal.attempt WHERE ended IS NULL AND deadline<=%s
            ORDER BY game,req FOR UPDATE
        )
        UPDATE rehearsal.attempt a SET ended=a.deadline FROM due
        WHERE (a.game,a.req)=(due.game,due.req) AND a.ended IS NULL""",
        (now,),
    )
    return cur.rowcount


def test_projection_sequence(journal):
    a, b = journal
    register(a, "base", [101, 102], 0, 2)
    assert accept_response(a, "base", [block(), block(102)], 1) == 2
    for i, (stop, change, source) in enumerate(
        [
            (None, {}, "base"),
            ("", {}, None),
            (None, {}, None),
            ("18:00", {}, "r4"),
            (None, {"matchTime": "21:00"}, None),
            (None, {}, None),
            ("19:00", {}, "r7"),
            (None, {"matchNumStr": "002"}, None),
            (None, {}, None),
            ("18:00", {}, "r10"),
        ],
        1,
    ):
        req = f"r{i}"
        register(a, req, [101], 3 * i, 3 * i + 2)
        assert compare_replay(b) == {102: "base"}
        if not accept_block(a, req, block(101, stop, **change), 3 * i + 1):
            assert i in (5, 8) and expire(a, 3 * i + 2) == 1
        result = compare_replay(b)
        assert result.get(101) == source and result[102] == "base"


def test_overlap_of_missing_events(journal):
    a, b = journal
    register(a, "base", [101], 0, 2)
    assert accept_block(a, "base", block(), 1)
    register(a, "left", [101], 3, 8)
    register(a, "right", [101], 4, 9)
    assert accept_block(b, "right", block(stop=None), 6)
    assert accept_block(a, "left", block(stop=None), 5)
    assert compare_replay(b) == {}
    register(a, "fresh", [101], 7, 10)
    assert accept_block(a, "fresh", block(), 8)
    assert compare_replay(b) == {101: "fresh"}


def test_frozen_registration_and_missing_day(journal):
    a, b = journal
    register(a, "all", None)
    with b, b.cursor() as cur:
        cur.execute(
            "INSERT INTO rehearsal.games VALUES(104,'2026-12-26','003',0,'2026-12-26 20:00')"
        )
    new = block(104, matchNumStr="003")
    missing = block()
    del missing["businessDate"]
    assert not accept_block(a, "all", missing, 4)
    assert not accept_block(a, "all", new, 4)
    assert accept_block(a, "all", block(102), 4)
    assert expire(a, 8) == 2
    assert not accept_block(a, "all", block(), 9)
    assert compare_replay(b) == {102: "all"}
    register(a, "retry", [104], 9, 12)
    assert not accept_block(a, "retry", block(), 10)
    assert accept_block(a, "retry", new, 10)
    assert compare_replay(b) == {102: "all", 104: "retry"}


def test_timeout_then_missing_cannot_restore(journal):
    a, b = journal
    register(a, "base", [101], 0, 2)
    assert accept_block(a, "base", block(), 1)
    assert compare_replay(b) == {101: "base"}
    register(a, "lost", [101])
    assert expire(a, 8) == 1
    assert compare_replay(b) == {}
    register(a, "missing", [101], 9, 12)
    assert accept_block(a, "missing", block(stop=None), 10)
    assert compare_replay(b) == {}
    register(a, "fresh", [101], 11, 14)
    assert accept_block(a, "fresh", block(stop="18:00"), 12)
    assert compare_replay(b) == {101: "fresh"}


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("other", ["19:00", "18:00", None])
def test_complete_response(journal, reverse, split, other):
    a, b = journal
    register(a, "base", [101], 0, 2)
    assert accept_block(a, "base", block(), 1)
    register(a, "card", [101, 102])
    blocks = [block(), block(stop=other)]
    if reverse:
        blocks.reverse()
    if not split:
        blocks[0]["subMatchList"].extend(blocks.pop()["subMatchList"])
    blocks.insert(1, block(102))
    identical = other == "19:00"
    assert accept_response(a, "card", blocks, 4) == 1 + identical
    assert not accept_block(a, "card", block(), 5)
    assert expire(a, 8) == 0
    expected = {102: "card"}
    if identical:
        expected[101] = "card"
    assert compare_replay(b) == expected
    register(a, "missing", [101], 9, 12)
    assert accept_block(a, "missing", block(stop=None), 10)
    assert compare_replay(b) == expected


@pytest.mark.parametrize("change", ["code", "kickoff", "restore"])
def test_revision_during_request(journal, change):
    a, b = journal
    register(a, "base", [101], 0, 2)
    assert accept_block(a, "base", block(), 1)
    register(a, "old", [101, 102])
    updated = block()
    with b, b.cursor() as cur:
        if change == "code":
            cur.execute("UPDATE rehearsal.games SET code='004' WHERE id=101")
            updated = block(matchNumStr="004")
        else:
            cur.execute("UPDATE rehearsal.games SET kickoff=kickoff+interval '1 hour' WHERE id=101")
            if change == "restore":
                cur.execute(
                    "UPDATE rehearsal.games SET kickoff=kickoff-interval '1 hour' WHERE id=101"
                )
            else:
                updated = block(matchTime="21:00:00")
    assert accept_response(a, "old", [updated, block(102)], 4) == 1
    assert not accept_block(a, "old", block(), 5)
    assert compare_replay(b) == {102: "old"}
    register(a, "fresh", [101], 5, 9)
    assert accept_block(a, "fresh", updated, 6)
    assert expire(a, 8) == 1
    assert compare_replay(b) == {101: "fresh", 102: "old"}


def wait_for_lock(a, waiter):
    deadline = time.monotonic() + 4
    with a.cursor() as cur:
        while True:
            cur.execute("SELECT pg_backend_pid()=ANY(pg_blocking_pids(%s))", (waiter,))
            if cur.fetchone()[0]:
                break
            assert time.monotonic() < deadline
            time.sleep(0.01)


def interleave(cluster, a, b, work, visible_before, rollback=False, fail=False, tick=None):
    waiter = b.get_backend_pid()
    with (
        closing(
            psycopg2.connect(
                host=cluster, hostaddr="", dbname="postgres", options="-c statement_timeout=2000"
            )
        ) as reader,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        job = pool.submit(work)
        try:
            wait_for_lock(a, waiter)
            assert compare_replay(reader) == visible_before
            if tick is not None:
                with reader, reader.cursor() as cur:
                    cur.execute("UPDATE rehearsal.clock SET tick=%s", (tick,))
            if fail:
                with a.cursor() as cur, pytest.raises(psycopg2.errors.DivisionByZero):
                    cur.execute("SELECT 1/0")
            if not (rollback or fail):
                a.commit()
        finally:
            a.rollback()
        return job.result()


@pytest.mark.parametrize("rollback", [False, True])
def test_register_during_reschedule(journal, cluster, rollback):
    a, b = journal
    register(a, "base", [101], 0, 2)
    assert accept_block(a, "base", block(), 1)
    with a.cursor() as cur:
        cur.execute("UPDATE rehearsal.games SET kickoff=kickoff+interval '1 hour' WHERE id=101")
    interleave(cluster, a, b, lambda: register(b, "card", [101]), {101: "base"}, rollback)
    assert compare_replay(a) == {}
    current = block() if rollback else block(matchTime="21:00:00")
    assert accept_block(b, "card", current, 4) == 1
    assert compare_replay(a) == {101: "card"}


@pytest.mark.parametrize("rollback", [False, True])
def test_response_during_renumber(journal, cluster, rollback):
    a, b = journal
    register(a, "old", [101])
    with a.cursor() as cur:
        cur.execute("UPDATE rehearsal.games SET code='004' WHERE id=101")
    result = interleave(cluster, a, b, lambda: accept_block(b, "old", block(), 4), {}, rollback)
    assert result == int(rollback)
    assert compare_replay(a) == ({101: "old"} if rollback else {})
    if not rollback:
        register(a, "new", [101], 5, 9)
        assert accept_block(b, "new", block(matchNumStr="004"), 6)
        assert compare_replay(a) == {101: "new"}


@pytest.mark.parametrize("fail", [False, True])
def test_response_then_waiting_retry(journal, cluster, fail):
    a, b = journal
    register(a, "card", [101, 102])
    with a.cursor() as cur:
        assert write_response(cur, "card", [block(102), block()], 4) == 2
    result = interleave(cluster, a, b, lambda: accept_block(b, "card", block(), 5), {}, fail=fail)
    assert result == int(fail)
    if fail:
        assert compare_replay(a) == {101: "card"}
        assert accept_block(b, "card", block(102), 6)
    assert compare_replay(a) == {101: "card", 102: "card"}


@pytest.mark.parametrize("reverse", [False, True])
def test_overlapping_writers(journal, cluster, reverse):
    a, b = journal
    register(a, "old", [101, 102])
    register(b, "new", [101], 4, 9)
    old = ("old", [block(), block(102)], 5)
    new = ("new", [block(stop="18:00")], 6)
    first, second = (new, old) if reverse else (old, new)
    with a.cursor() as cur:
        assert write_response(cur, *first) == len(first[1])
    assert interleave(cluster, a, b, lambda: accept_response(b, *second), {}) == len(second[1])
    assert compare_replay(a) == {102: "old"}
    register(a, "fresh", [101], 7, 10)
    assert accept_block(b, "fresh", block(), 8)
    assert compare_replay(a) == {101: "fresh", 102: "old"}


@pytest.mark.parametrize("rollback", [False, True])
def test_renumber_waits_for_response(journal, cluster, rollback):
    a, b = journal
    register(a, "card", [101, 102])
    with a.cursor() as cur:
        assert write_response(cur, "card", [block(), block(102)], 4) == 2

    def renumber():
        with b, b.cursor() as cur:
            cur.execute("UPDATE rehearsal.games SET code='004' WHERE id=101")
            if rollback:
                b.rollback()

    interleave(cluster, a, b, renumber, {})
    expected = {102: "card"}
    if rollback:
        expected[101] = "card"
    assert compare_replay(a) == expected


@pytest.mark.parametrize("tick", [7, 8, 9])
@pytest.mark.parametrize("lock", ["games", "attempt"])
def test_deadline_after_wait(journal, cluster, tick, lock):
    a, b = journal
    register(a, "card", [101])
    with a.cursor() as cur:
        cur.execute(
            "SELECT * FROM rehearsal.games FOR UPDATE"
            if lock == "games"
            else "SELECT * FROM rehearsal.attempt FOR UPDATE"
        )
    accepted = tick < 8
    assert interleave(
        cluster, a, b, lambda: accept_block(b, "card", block(), 6), {}, tick=tick
    ) == int(accepted)
    assert expire(a, 8) == int(not accepted)
    assert expire(a, 9) == 0
    assert accept_block(b, "card", block(stop="18:00"), 6) == 0
    with a, a.cursor() as cur:
        cur.execute("SELECT ended,raw IS NULL FROM rehearsal.attempt")
        assert cur.fetchall() == [(6 if accepted else 8, not accepted)]
    assert compare_replay(a) == ({101: "card"} if accepted else {})


@pytest.mark.parametrize("rollback", [False, True])
def test_scanner_first(journal, cluster, rollback):
    a, b = journal
    register(a, "card", [101])
    with a.cursor() as cur:
        assert scan_due(cur, 7) == 0
        assert scan_due(cur, 8) == 1
    assert (
        interleave(
            cluster,
            a,
            b,
            lambda: accept_block(b, "card", block(), 7),
            {},
            rollback=rollback,
            tick=8,
        )
        == 0
    )
    assert expire(a, 9) == int(rollback)
    assert compare_replay(a) == {}


@pytest.mark.parametrize("rollback", [False, True])
def test_scanner_waits_for_admitted_response(journal, cluster, rollback):
    a, b = journal
    register(a, "card", [101])
    with a.cursor() as cur:
        assert write_response(cur, "card", [block()], 7) == 1
    assert interleave(cluster, a, b, lambda: expire(b, 8), {}, rollback=rollback, tick=8) == int(
        rollback
    )
    assert accept_block(b, "card", block(stop="18:00"), 8) == 0
    assert compare_replay(a) == ({} if rollback else {101: "card"})


@pytest.mark.parametrize("received", [8, 9])
@pytest.mark.parametrize("conflict", [False, True])
def test_received_after_window(journal, received, conflict):
    a, b = journal
    register(a, "card", [101])
    blocks = [block(), block(stop="18:00")] if conflict else [block()]
    assert accept_response(b, "card", blocks, received) == 0
    assert expire(a, received) == 1
    assert compare_replay(a) == {}


@pytest.mark.parametrize("scanner", [True, False])
def test_lock_order_at_middle_game(journal, cluster, scanner):
    a, b = journal
    register(a, "card", None)
    # Move the lowest key behind the other tuples in heap order.
    with a, a.cursor() as cur:
        cur.execute("UPDATE rehearsal.attempt SET deadline=8 WHERE game=101")
    with a.cursor() as cur:
        cur.execute("SELECT game FROM rehearsal.attempt WHERE game=102 FOR UPDATE")
    blocks = [block(103, matchNumStr="002"), block(102), block()]
    with (
        closing(psycopg2.connect(host=cluster, hostaddr="", dbname="postgres")) as probe,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        job = (
            pool.submit(expire, b, 8)
            if scanner
            else pool.submit(accept_response, b, "card", blocks, 7)
        )
        try:
            wait_for_lock(a, b.get_backend_pid())
            sql = "SELECT game FROM rehearsal.attempt WHERE game=%s FOR UPDATE NOWAIT"
            with pytest.raises(psycopg2.errors.LockNotAvailable), probe, probe.cursor() as cur:
                cur.execute(sql, (101,))
            with probe, probe.cursor() as cur:
                cur.execute(sql, (103,))
                assert cur.fetchone() == (103,)
        finally:
            a.rollback()
        assert job.result() == 3
    assert compare_replay(a) == ({} if scanner else dict.fromkeys([101, 102, 103], "card"))


@pytest.mark.parametrize("rollback", [False, True])
def test_two_scanners_partial_completion(journal, cluster, rollback):
    a, b = journal
    register(a, "later", [102, 103], start=5, end=10)
    register(a, "card", None)
    assert accept_block(a, "card", block(), 4) == 1
    with a.cursor() as cur:
        assert scan_due(cur, 8) == 2
    assert interleave(cluster, a, b, lambda: expire(b, 10), {101: "card"}, rollback=rollback) == (
        4 if rollback else 2
    )
    assert expire(a, 11) == 0
    with a, a.cursor() as cur:
        cur.execute("SELECT req,game,ended FROM rehearsal.attempt ORDER BY game,req")
        assert cur.fetchall() == [
            ("card", 101, 4),
            ("card", 102, 8),
            ("later", 102, 10),
            ("card", 103, 8),
            ("later", 103, 10),
        ]
    assert compare_replay(a) == {101: "card"}


@pytest.mark.parametrize("rollback", [False, True])
def test_scan_overlapping_scopes_during_partial_response(journal, cluster, rollback):
    a, b = journal
    register(a, "card", None)
    register(a, "other", [102, 103], start=5, end=9)
    with a.cursor() as cur:
        assert write_response(cur, "card", [block(102), block()], 6) == 2
    assert interleave(cluster, a, b, lambda: expire(b, 9), {}, rollback=rollback) == (
        5 if rollback else 3
    )
    assert expire(a, 10) == 0
    assert accept_response(b, "card", [block(103, matchNumStr="002"), block()], 7) == 0
    assert compare_replay(a) == ({} if rollback else {101: "card"})


@pytest.mark.parametrize("disconnect", [False, True], ids=["lock_timeout", "disconnect"])
def test_interrupted_scan_recovery(journal, cluster, disconnect):
    blocker, worker = journal
    register(blocker, "early", [101], end=8)
    register(blocker, "late", [102], end=9)
    register(blocker, "independent", [103], end=12)
    pid = worker.get_backend_pid()

    def scan_batches():
        # A connection context would mask the original error by rolling back a dead session.
        try:
            with worker.cursor() as cur:
                if not disconnect:
                    cur.execute("SET LOCAL lock_timeout = '1200ms'")
                assert scan_due(cur, 8) == 1
                return scan_due(cur, 9)
        finally:
            if not worker.closed:
                worker.rollback()

    with blocker.cursor() as cur:
        cur.execute("SELECT game FROM rehearsal.attempt WHERE game=102 FOR UPDATE")
    with (
        closing(
            psycopg2.connect(
                host=cluster, hostaddr="", dbname="postgres", options="-c statement_timeout=2000"
            )
        ) as recovery,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        job = pool.submit(scan_batches)
        try:
            wait_for_lock(blocker, pid)
            assert accept_block(recovery, "independent", block(103, matchNumStr="002"), 10) == 1
            if disconnect:
                with blocker.cursor() as cur:
                    cur.execute("SELECT pg_terminate_backend(%s)", (pid,))
                    assert cur.fetchone() == (True,)
                with pytest.raises(psycopg2.OperationalError):
                    job.result()
                assert worker.closed
            else:
                with pytest.raises(psycopg2.errors.LockNotAvailable):
                    job.result()
            with recovery, recovery.cursor() as cur:
                cur.execute("SELECT game,ended FROM rehearsal.attempt ORDER BY game")
                assert cur.fetchall() == [(101, None), (102, None), (103, 10)]
            # The first batch can be reclaimed while 102 is still locked.
            assert expire(recovery, 8) == 1
        finally:
            blocker.rollback()
        assert expire(recovery, 10) == 1
        assert expire(recovery, 12) == 0
        with recovery, recovery.cursor() as cur:
            cur.execute("SELECT game,ended FROM rehearsal.attempt ORDER BY game")
            assert cur.fetchall() == [(101, 8), (102, 9), (103, 10)]
        assert compare_replay(recovery) == {103: "independent"}
        register(recovery, "fresh", [101, 102], start=13, end=16)
        assert accept_response(recovery, "fresh", [block(), block(102)], 14) == 2
        assert compare_replay(recovery) == {101: "fresh", 102: "fresh", 103: "independent"}


def request_rows(conn, req):
    with conn, conn.cursor() as cur:
        cur.execute(
            """SELECT game,ended,raw,cutoff,failure FROM rehearsal.attempt
               WHERE req=%s ORDER BY game""",
            (req,),
        )
        return {game: row for game, *row in cur}


def reconcile_response(conn, req, blocks, received):
    # A pending read can race the original commit. Reuse the locked conditional write.
    rows = request_rows(conn, req)
    if not rows:
        raise ValueError("unknown request")
    if any(row[0] is None for row in rows.values()):
        accept_response(conn, req, blocks, received)
    return request_rows(conn, req)


@pytest.mark.parametrize("committed", [True, False])
@pytest.mark.parametrize("tick", [7, 8])
def test_lost_ack_with_prior_partial_result(journal, committed, tick):
    sender, recovery = journal
    register(sender, "card", [101, 102])
    assert accept_block(sender, "card", block(), 4) == 1
    original = request_rows(recovery, "card")[101]
    blocks = [block(102)]
    with sender.cursor() as cur:
        assert write_response(cur, "card", blocks, 6) == 1
    # Only the fault injector knows the outcome. No acknowledgement reaches recovery.
    if committed:
        sender.commit()
    sender.close()
    with recovery, recovery.cursor() as cur:
        cur.execute("UPDATE rehearsal.clock SET tick=%s", (tick,))
    before = request_rows(recovery, "card")
    assert before[102][0] == (6 if committed else None)
    rows = reconcile_response(recovery, "card", blocks, 6)
    assert rows[101] == original
    if committed:
        assert rows == before
    accepted = committed or tick < 8
    if accepted:
        assert rows[102][:2] == [6, blocks[0]["subMatchList"][0]]
    else:
        assert rows[102] == [None] * 4
    assert expire(recovery, 8) == int(not accepted)
    final = request_rows(recovery, "card")
    changed = [block(stop="18:00"), block(102, stop="18:00")]
    assert accept_response(recovery, "card", changed, 7) == 0
    assert reconcile_response(recovery, "card", changed, 7) == final
    assert compare_replay(recovery) == ({101: "card", 102: "card"} if accepted else {101: "card"})
    with pytest.raises(ValueError, match="unknown request"):
        reconcile_response(recovery, "unknown", blocks, 6)


@pytest.mark.parametrize("rollback", [False, True])
def test_reconcile_while_commit_unresolved(journal, cluster, rollback):
    a, b = journal
    register(a, "card", [101])
    blocks = [block()]
    with a.cursor() as cur:
        assert write_response(cur, "card", blocks, 5) == 1
    rows = interleave(
        cluster,
        a,
        b,
        lambda: reconcile_response(b, "card", blocks, 5),
        {},
        rollback=rollback,
        tick=8,
    )
    assert rows[101][0] == (None if rollback else 5)
    assert expire(b, 8) == int(rollback)
    assert compare_replay(b) == ({} if rollback else {101: "card"})


def test_reconcile_preserves_conflict_while_completing_sibling(journal):
    a, b = journal
    register(a, "card", [101, 102])
    assert accept_response(a, "card", [block(), block(stop="18:00")], 5) == 0
    a.close()
    rows = reconcile_response(b, "card", [block(), block(102)], 6)
    assert rows[101] == [5, None, None, "conflict"]
    assert rows[102][0] == 6
    assert compare_replay(b) == {102: "card"}

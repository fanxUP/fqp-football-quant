"""Bounded, resumable ESPN cache download. Only --apply imports validated sections."""

import argparse
import fcntl
import json
import os
import time
from datetime import UTC, datetime

import httpx
import psycopg2

from scripts.scoreboard_details import (
    API,
    CLUBS,
    COMP,
    DIR,
    board_day,
    club_name,
    games,
    match,
    provider_fixture,
    run,
)


def fetch(conn, budget, state, progress=None, focus=None):
    root = DIR / "bulk"
    with conn.cursor() as cur:
        cur.execute(
            "select fixture_id from football_match_details where section in ('lineups','appearances') group by 1 having count(*)=2"
        )
        done = {r[0] for r in cur}
    groups = {}
    issues = state["issues"]
    now = time.time()

    def fail(mid, reason, delay=86400):
        issues[str(mid)] = dict(reason=reason, retry=now + delay)

    for g in sorted(games(conn).values(), key=lambda x: x["kickoff"], reverse=True):
        comp = COMP.get(g["source_competition_id"])
        mid = str(g["titan"])
        if focus and mid not in focus:
            continue
        if g["fixture_id"] in done:
            issues.pop(mid, None)
            continue
        if not g["timing_verified"]:
            fail(mid, "比赛时间待核实")
            continue
        if not comp:
            fail(mid, "赛事尚未映射")
            continue
        if not all(club_name(g[s + "_name"]) in CLUBS.values() for s in ("home", "away")):
            fail(mid, "球队尚未映射")
            continue
        if issues.get(mid, {}).get("reason") in ("球队尚未映射", "赛事尚未映射", "比赛时间待核实"):
            issues.pop(mid, None)
        if not focus and issues.get(mid, {}).get("retry", 0) > now:
            continue
        groups.setdefault(comp, []).append(g)
    with httpx.Client(timeout=12) as client:

        def read(path, url):
            nonlocal budget
            if path.exists() and (now - path.stat().st_mtime < 7 * 86400 or not issues.get(mid)):
                return json.loads(path.read_bytes())
            if budget <= 0:
                return
            budget -= 1
            state["requests"] += 1
            if progress:
                progress()
            time.sleep(0.65)
            r = client.get(API + comp + "/" + url)
            if r.status_code in (403, 429):
                state["status"] = f"HTTP {r.status_code}"
                raise SystemExit(r.status_code)
            r.raise_for_status()
            data = r.json()
            if ("events" in data and data["leagues"][0]["slug"] == comp) or (
                "header" in data and data["header"]["id"] == url.split("=")[-1]
            ):
                tmp = path.with_suffix(".part")
                tmp.write_bytes(r.content)
                tmp.replace(path)
                return data
            raise ValueError("invalid response")

        while groups and budget > 0:
            for comp in list(groups):
                g = groups[comp].pop(0)
                if not groups[comp]:
                    del groups[comp]
                mid = str(g["titan"])
                g = provider_fixture(g)
                day = board_day(g)
                try:
                    board = read(root / f"{comp}-{day}.json", "scoreboard?dates=" + day)
                    if not board or board["leagues"][0]["slug"] != comp:
                        continue
                    ids = [e["id"] for e in board["events"] if match(e["competitions"][0], g, True)]
                    if len(ids) != 1:
                        fail(mid, "无唯一常规时间比分及对阵匹配", 604800)
                    if len(ids) == 1:
                        i = ids[0]
                        data = read(root / f"summary-{i}.json", "summary?event=" + i)
                        if data:
                            fail(mid, "报告缺项或未通过核验", 604800)
                            print(comp, g["titan"], i, len(data.get("rosters", [])), budget)
                except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError) as exc:
                    fail(mid, type(exc).__name__, 21600)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=int, default=30)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--focus", nargs="+", help="Restrict downloads to these Titan match IDs")
    args = parser.parse_args()
    from contextlib import closing

    with closing(
        psycopg2.connect(
            os.getenv("DATABASE_URL") or "dbname=fqp",
            options="-c lock_timeout=500 -c statement_timeout=15000",
        )
    ) as conn:
        conn.autocommit = True
        root = DIR / "bulk"
        root.mkdir(parents=True, exist_ok=True)
        path = root / "reports.json"
        with (root / "reports.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            previous = json.loads(path.read_bytes()) if path.exists() else {}
            state = dict(issues=previous.get("issues", {}), requests=0, status="运行中")

            def save():
                if args.apply:
                    state["at"] = datetime.now(UTC).isoformat()
                    tmp = path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(state, ensure_ascii=False))
                    tmp.replace(path)

            save()
            try:
                try:
                    fetch(conn, args.requests, state, save, set(args.focus or []))
                finally:
                    if args.apply:
                        run(conn, True)
                        with conn.cursor() as cur:
                            cur.execute(
                                "select fixture_id from football_match_details where section in ('lineups','appearances') group by 1 having count(*)=2"
                            )
                            complete = {r[0] for r in cur}
                        for g in games(conn).values():
                            if g["fixture_id"] in complete:
                                state["issues"].pop(str(g["titan"]), None)
                        from scripts.player_registry import sync

                        sync(conn)
                state["status"] = "完成"
            except Exception as exc:
                state["status"] = type(exc).__name__
                raise
            finally:
                save()

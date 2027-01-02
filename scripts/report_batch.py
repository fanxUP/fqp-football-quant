"""Bounded, resumable ESPN cache download. Only --apply imports validated sections."""

import argparse
import fcntl
import json
import os
import time
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx
import psycopg2
from psycopg2.extras import Json

from scripts.english_fixture_history import FORM_FIXTURES
from scripts.features.event_report import Deferred, summary
from scripts.incremental import foreground_busy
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
    stats,
)

ZONE = ZoneInfo("Asia/Shanghai")


def bind_report_event(conn, g, event, comp):
    """Persist the exact ESPN event link after a completed report was matched."""
    if not event or not g.get("fixture_id") or not g.get("titan"):
        return "missing_source_identity"
    start = g["kickoff"]
    if not isinstance(start, datetime):
        start = datetime.fromisoformat(start)
    if start.tzinfo is None:
        start = start.replace(tzinfo=ZONE)
    start = start.astimezone(ZONE)
    teams = [int(g["home"]), int(g["away"])]
    if min(teams) <= 0 or teams[0] == teams[1]:
        return "unverified_teams"
    proof = dict(
        method="espn_report_exact",
        team_ids=teams,
        reference_kickoff=start.isoformat(),
        league_name=comp,
    )

    def matches(evidence):
        try:
            other = datetime.fromisoformat(evidence["reference_kickoff"])
            if other.tzinfo is None:
                other = other.replace(tzinfo=ZONE)
            return list(evidence["team_ids"]) == teams and other.astimezone(ZONE) == start
        except KeyError, TypeError, ValueError:
            return False

    with conn, conn.cursor() as cur:
        cur.execute(
            """select evidence from football_fixture_source_links
            where fixture_id=%s and source_name='titan007' and id_system='matchId'
              and source_match_id=%s""",
            (g["fixture_id"], str(g["titan"])),
        )
        titan = cur.fetchall()
        if len(titan) != 1 or not matches(titan[0][0]):
            return "unverified_titan_link"
        cur.execute(
            """select fixture_id,evidence from football_fixture_source_links
            where source_name='espn' and id_system='event' and source_match_id=%s""",
            (str(event),),
        )
        existing = cur.fetchall()
        if existing:
            if len(existing) == 1 and existing[0][0] == g["fixture_id"] and matches(existing[0][1]):
                return "existing"
            raise ValueError("conflicting ESPN event link")
        cur.execute(
            """select source_match_id,evidence from football_fixture_source_links
            where fixture_id=%s and source_name='espn' and id_system='event'""",
            (g["fixture_id"],),
        )
        fixture_links = cur.fetchall()
        if fixture_links:
            if (
                len(fixture_links) == 1
                and fixture_links[0][0] == str(event)
                and matches(fixture_links[0][1])
            ):
                return "existing"
            raise ValueError("conflicting ESPN fixture link")
        cur.execute(
            """insert into football_fixture_source_links
            (source_name,id_system,source_match_id,fixture_id,evidence)
            values('espn','event',%s,%s,%s) on conflict do nothing""",
            (str(event), g["fixture_id"], Json(proof)),
        )
        cur.execute(
            """select fixture_id,evidence from football_fixture_source_links
            where source_name='espn' and id_system='event' and source_match_id=%s""",
            (str(event),),
        )
        linked = cur.fetchall()
        if len(linked) != 1 or linked[0][0] != g["fixture_id"] or not matches(linked[0][1]):
            raise ValueError("ESPN event link was not persisted exactly")
    return "linked"


def fetch(conn, budget, state, progress=None, focus=None, *, targets=None):
    root = DIR / "bulk"
    stats_only = set()
    if targets is not None:
        candidates = games(conn, focus=focus or None, required=("lineups", "appearances", "stats"))
        if candidates:
            with conn.cursor() as cur:
                cur.execute(
                    """select fixture_id from football_match_details
                    where fixture_id=any(%s) and section in ('lineups','appearances')
                    group by fixture_id having count(distinct section)=2""",
                    ([g["fixture_id"] for g in candidates.values()],),
                )
                stats_only = {fid for (fid,) in cur}
        # Another importer may have completed an entry while it was waiting to retry.
        tracked = set(state["issues"]).difference(candidates)
        if focus:
            tracked.intersection_update(focus)
        if tracked:
            with conn.cursor() as cur:
                cur.execute(
                    """select f.titan from ("""
                    + FORM_FIXTURES
                    + """) f
                    join football_match_details d using(fixture_id)
                    where f.titan=any(%s) and d.section in ('lineups','appearances','stats')
                    group by f.titan having count(distinct d.section)=3""",
                    (list(tracked),),
                )
                for (mid,) in cur:
                    state["issues"].pop(str(mid), None)
        done = set()
    else:
        candidates = games(conn)
        with conn.cursor() as cur:
            cur.execute(
                "select fixture_id from football_match_details where section in ('lineups','appearances') group by 1 having count(*)=2"
            )
            done = {r[0] for r in cur}
    groups = {}
    issues = state["issues"]
    now = time.time()

    def fail(mid, reason, delay=86400):
        previous = issues.get(str(mid), {})
        if previous.get("reason") != reason or previous.get("retry", 0) <= now:
            issues[str(mid)] = dict(reason=reason, retry=now + delay)

    for g in sorted(candidates.values(), key=lambda x: x["kickoff"], reverse=True):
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
    if not groups or budget <= 0:
        return
    from contextlib import ExitStack

    with ExitStack() as stack:
        client = None

        def request(url):
            nonlocal budget, client
            if budget <= 0:
                return
            if client is None:
                client = stack.enter_context(httpx.Client(timeout=12))
            budget -= 1
            state["requests"] += 1
            if progress:
                progress()
            time.sleep(0.65)
            r = client.get(API + comp + "/" + url)
            if r.status_code in (403, 429):
                state["status"] = f"HTTP {r.status_code}"
                r.raise_for_status()
            return r

        def read(path, url):
            if path.exists() and (now - path.stat().st_mtime < 7 * 86400 or not issues.get(mid)):
                return json.loads(path.read_bytes())
            r = request(url)
            if r is None:
                return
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
                if foreground_busy():
                    state["deferred"] = True
                    return
                g = groups[comp].pop(0)
                if not groups[comp]:
                    del groups[comp]
                mid = str(g["titan"])
                ids = []
                original = g
                g = provider_fixture(g)
                day = board_day(g)
                try:
                    board = read(root / f"{comp}-{day}.json", "scoreboard?dates=" + day)
                    if not board or board["leagues"][0]["slug"] != comp:
                        continue
                    events = [e for e in board["events"] if match(e["competitions"][0], g, True)]
                    ids = [e["id"] for e in events]
                    if len(ids) != 1:
                        fail(mid, "无唯一常规时间比分及对阵匹配", 604800)
                    if len(ids) == 1:
                        i = ids[0]
                        if original["fixture_id"] in stats_only:
                            game = events[0]["competitions"][0]
                            if (
                                game["status"]["type"]["name"] == "STATUS_FULL_TIME"
                                and all(t.get("statistics") for t in game["competitors"])
                                and stats(game)
                            ):
                                targets[mid] = dict(
                                    original,
                                    stats_only=True,
                                    espn_event=str(i),
                                    espn_comp=comp,
                                )
                                continue
                        data = summary(
                            root,
                            i,
                            lambda i=i: request("summary?event=" + i),
                            refresh=bool(issues.get(mid)),
                        )
                        if data:
                            fail(mid, "报告缺项或未通过核验", 604800)
                            print(comp, g["titan"], i, len(data.get("rosters", [])), budget)
                except Deferred:
                    continue
                except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError) as exc:
                    code = getattr(getattr(exc, "response", None), "status_code", None)
                    fail(mid, type(exc).__name__, 900 if code in (403, 429, 404) else 120)
                    if code in (403, 429):
                        raise SystemExit(code) from exc
                if targets is not None and len(ids) == 1:
                    targets[mid] = dict(
                        original,
                        stats_only=original["fixture_id"] in stats_only,
                        espn_event=str(ids[0]),
                        espn_comp=comp,
                    )


def apply_targets(conn, state, targets, save):
    """Journal pending fixtures before the first autocommitted section insert."""
    from scripts.player_registry import sync

    retry = set(state.get("pending_players", []))
    if retry:
        targets.update(games(conn, fixture_ids=retry))
    if not targets:
        return
    by_id = {g["fixture_id"]: g for g in targets.values() if g["timing_verified"]}
    for g in by_id.values():
        if g.get("espn_event") and g.get("espn_comp"):
            bind_report_event(conn, g, g["espn_event"], g["espn_comp"])
    state["pending_players"] = sorted(retry | set(by_id))
    save()
    changed = set(retry)
    run(conn, True, targets=targets, changed=changed)
    with conn.cursor() as cur:
        cur.execute(
            """select fixture_id,bool_or(section='stats') from football_match_details where fixture_id=any(%s)
            group by fixture_id having count(distinct section) filter(where section in ('lineups','appearances'))=2""",
            (list(by_id),),
        )
        for fid, has_stats in cur:
            if not has_stats and "stats_only" in by_id[fid]:
                continue
            state["issues"].pop(str(by_id[fid]["titan"]), None)
    state["pending_players"] = sorted(changed)
    save()
    ids = sorted(changed.intersection(by_id))
    for start in range(0, len(ids), 16):
        if foreground_busy():
            state["deferred"] = True
            break
        batch = {fid: by_id[fid] for fid in ids[start : start + 16]}
        if not sync(conn, batch):
            break
        changed.difference_update(batch)
        state["pending_players"] = sorted(changed)
        save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=int, default=30)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--focus", nargs="+", help="Restrict downloads to these Titan match IDs")
    args = parser.parse_args()
    from contextlib import closing

    if foreground_busy():
        print("赛前任务运行中，下一轮继续补录")
        raise SystemExit(0)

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

            targets: dict[str, dict[str, object]] = {}
            state["pending_players"] = previous.get("pending_players", [])

            def save():
                if args.apply:
                    state["at"] = datetime.now(UTC).isoformat()
                    tmp = path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(state, ensure_ascii=False))
                    tmp.replace(path)

            initial = json.dumps([state["issues"], state["pending_players"]], sort_keys=True)
            try:
                try:
                    fetch(conn, args.requests, state, save, set(args.focus or []), targets=targets)
                finally:
                    if args.apply and foreground_busy():
                        state["deferred"] = True
                    elif args.apply:
                        apply_targets(conn, state, targets, save)
                if state.get("deferred"):
                    state["status"] = "赛前任务运行中，下一轮继续补录"
                else:
                    state["status"] = "球员同步待重试" if state.get("pending_players") else "完成"
            except Exception as exc:
                state["status"] = type(exc).__name__
                raise
            finally:
                if (
                    state["requests"]
                    or targets
                    or state["status"] != "完成"
                    or initial
                    != json.dumps([state["issues"], state["pending_players"]], sort_keys=True)
                ):
                    save()

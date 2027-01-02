"""Bounded detail collector. A page and each validated section are independently resumable."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import socket
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta

import psycopg2
from psycopg2.extras import Json

from scripts.english_fixture_history import FORM_FIXTURES
from scripts.english_other_competitions import DIR
from scripts.sources.titan007.analysis import parse_zq_analysis
from scripts.sources.titan007.client import AcquisitionStopped, TitanClient, acquisition_session
from scripts.sources.titan007.parsers import parse_detail_page

URL = {
    "d": "https://live.titan007.com/detail/{}cn.htm",
    "a": "https://zq.titan007.com/analysis/{}cn.htm",
}


def minutes(players, events, stats):
    """Regulation estimates only. Decline ambiguous changes and extra time."""
    # Only reconstruct regulation. Substitutions after 90 and dismissals
    # in added time cannot change minutes already played in the first 90.
    if any(not re.fullmatch(r"(\d+)(?:\+\d+)?['′]?", e["minute"]) for e in events):
        return []
    regulation = [e for e in events if int(re.match(r"\d+", e["minute"])[0]) <= 90]
    changes = [e for e in regulation if e["event_type"] == "换人"]
    if (
        any(e["side"] not in ("home", "away") for e in events)
        or not changes
        or any(
            re.search("[红紅]", e["event_type"]) and not e["minute"].startswith("90+")
            for e in regulation
        )
    ):
        return []
    result = []
    for side in ("home", "away"):
        group = [p for p in players if p["side"] == side]
        active = {p["player_id"]: 0 for p in group if p["starter"]}
        appeared = set(active)
        subs = [e for e in changes if e["side"] == side]
        total = sum(e["event_type"] == "换人" and e["side"] == side for e in events)
        if len(active) != 11 or str(total) != stats.get("换人数", {}).get(side, str(total)):
            return []
        for e in subs:
            m = re.fullmatch(r"(\d+)(?:\+\d+)?['′]?", e["minute"])
            ids = list(map(int, re.findall(r"/player/\d+/(\d+)\.html", e["raw"])))
            if not m or len(ids) != 2:
                return []
            t = int(m[1])
            new, old = ids if ids[1] in active else ids[::-1]
            if (
                t > 90
                or old not in active
                or new in appeared
                or new not in {p["player_id"] for p in group}
                or active[old] > t
            ):
                return []
            result.append(dict(side=side, player_id=old, minutes=t - active.pop(old)))
            active[new] = t
            appeared.add(new)
        result.extend(dict(side=side, player_id=k, minutes=90 - v) for k, v in active.items())
    return result


def sections(g, kind, html):
    mid = int(g["titan"])
    if kind == "a":
        a = parse_zq_analysis(html)
        h = a["meta"]
        if (
            h["match_id"] != mid
            or [h[s + "_id"] for s in ("home", "away")] != g["ids"]
            or datetime.fromisoformat(h["kickoff"]) != g["kickoff"]
        ):
            raise ValueError("analysis identity")
        yield (
            "injuries",
            [
                r
                for r in a["injuries"]
                if r["team_id"] in g["ids"] and r["player_name"] and r["reason"]
            ],
        )
        return
    if not re.search(rf"var\s+scheduleID\s*=\s*{mid}\s*;", html):
        raise ValueError("source id")
    d = parse_detail_page(html, mid)
    h = d["header"]
    if (
        h["state"] != -1
        or datetime.fromisoformat(h["kickoff"]) != g["kickoff"]
        or any(h[k] != g[k] for k in ("home_name", "away_name"))
        or (d["home_score"], d["away_score"]) != (g["hg"], g["ag"])
    ):
        raise ValueError("detail identity")
    # Cardiff's match report records a saved Ashford shot and blocked Colwill effort.
    # Reject this incomplete feed only, still accept independent events and rosters.
    away_shots = str(d["stats"].get("射门", {}).get("away"))
    if mid != 2893638 or (away_shots.isdecimal() and int(away_shots) >= 2):
        yield (
            "stats",
            {
                k: v
                for k, v in d["stats"].items()
                if all(re.fullmatch(r"\d+(?:\.\d+)?%?", str(v.get(s))) for s in ("home", "away"))
            },
        )
    yield "events", [{k: v for k, v in e.items() if k != "raw"} for e in d["events"]]
    players = [
        {k: p[k] for k in ("side", "player_id", "player_name", "number", "starter", "position")}
        for p in d["lineups"]
    ]
    if (
        any(sum(p["starter"] for p in players if p["side"] == s) != 11 for s in ("home", "away"))
        or not all(p["player_id"] for p in players)
        or len({p["player_id"] for p in players}) != len(players)
    ):
        return
    yield "lineups", players
    # A pre-existing FPL lineup has different IDs from these event estimates.
    names = {p["player_id"]: p["player_name"] for p in players}
    yield (
        "appearances",
        {
            "method": "estimated_regulation_90",
            "players": [dict(p, player_name=names[p["player_id"]]) for p in v],
        }
        if (v := minutes(players, d["events"], d["stats"]))
        else None,
    )


def linked_scheduled_games(conn, *, focus=None, fixture_ids=None, required=()):
    """Return uniquely linked, completed Titan schedules that still need details."""
    schedule_filters = []
    schedule_params = []
    if focus is not None:
        if not focus:
            return {}
        schedule_filters.append("s.titan=any(%s)")
        schedule_params.append(list(focus))
    if fixture_ids is not None:
        if not fixture_ids:
            return {}
        schedule_filters.append("linked.fixture_id=any(%s)")
        schedule_params.append(list(fixture_ids))
    if required:
        schedule_filters.append(
            """not exists(select from football_match_details d
            where d.fixture_id=linked.fixture_id and d.section=any(%s)
            group by d.fixture_id having count(distinct d.section)=%s)"""
        )
        schedule_params.extend([list(required), len(set(required))])
    schedule_extra = " AND " + " AND ".join(schedule_filters) if schedule_filters else ""
    with conn.cursor() as cur:
        cur.execute(
            f"""select s.titan,linked.fixture_id,s.kickoff,linked.competition,h.team_id,a.team_id,
                       ht.team_name_cn,at.team_name_cn,
                       h.source_team_id::int,a.source_team_id::int,
                       score.home_goals,score.away_goals,s.source_file
                from football_cross_schedule s
                join football_team_source_links h on h.source_name='titan007'
                  and h.id_system='league_team' and h.source_team_id=s.home_source
                join football_team_source_links a on a.source_name='titan007'
                  and a.id_system='league_team' and a.source_team_id=s.away_source
                join teams ht on ht.id=h.team_id
                join teams at on at.id=a.team_id
                join lateral (
                    select count(distinct x.titan) schedule_matches
                    from football_cross_schedule x
                    join football_team_source_links xh on xh.source_name='titan007'
                      and xh.id_system='league_team' and xh.source_team_id=x.home_source
                    join football_team_source_links xa on xa.source_name='titan007'
                      and xa.id_system='league_team' and xa.source_team_id=x.away_source
                    where x.kickoff=s.kickoff and xh.team_id=h.team_id and xa.team_id=a.team_id
                ) unique_schedule on unique_schedule.schedule_matches=1
                join lateral (
                    select count(distinct l.fixture_id) matches,
                           count(distinct l.source_match_id) events,
                           min(l.fixture_id) fixture_id,min(l.source_match_id) source_match_id,
                           min(l.evidence->>'league_name') competition
                    from football_fixture_source_links l
                    where l.source_name='espn' and l.id_system='event'
                      and l.evidence->'team_ids'=jsonb_build_array(h.team_id,a.team_id)
                      and l.evidence->>'reference_kickoff' is not null
                      and (l.evidence->>'reference_kickoff')::timestamptz
                            at time zone 'Asia/Shanghai'=s.kickoff
                ) linked on linked.matches=1 and linked.events=1
                join lateral (
                    select count(distinct (r.full_home_goals,r.full_away_goals)) score_versions,
                           min(r.full_home_goals) home_goals,min(r.full_away_goals) away_goals
                    from football_fixture_result_facts r
                    where r.fixture_id=linked.fixture_id and r.source_name='espn'
                      and r.id_system='event' and r.source_match_id=linked.source_match_id
                      and r.model_eligible and r.match_status='completed'
                      and r.score_basis='on_field' and r.score_period='regulation'
                ) score on score.score_versions=1
                where not exists(select from football_fixture_source_links t
                    where t.source_name='titan007' and t.id_system='matchId'
                      and t.source_match_id=s.titan)
                {schedule_extra}
                order by s.kickoff desc,s.titan""",
            schedule_params or None,
        )
        return {
            mid: dict(
                titan=mid,
                fixture_id=fid,
                home=home,
                away=away,
                home_name=home_name,
                away_name=away_name,
                start=start,
                end=start + timedelta(hours=3),
                early=start,
                kickoff=start,
                round_id=None,
                timing_verified=True,
                hg=hg,
                ag=ag,
                ids=[home_titan, away_titan],
                source_file=source_file,
                source_competition_id=competition,
                source_season=None,
            )
            for mid, fid, start, competition, home, away, home_name, away_name, home_titan, away_titan, hg, ag, source_file in cur.fetchall()
        }


def games(
    conn, *, focus=None, fixture_ids=None, missing=False, required=(), include_schedules=False
):
    filters = []
    params = []
    for column, values in (("f.titan", focus), ("f.fixture_id", fixture_ids)):
        if values is not None:
            if not values:
                return {}
            filters.append(column + "=any(%s)")
            params.append(list(values))
    if missing:
        required = ("lineups", "appearances")
    if required:
        filters.append("""not exists(select from football_match_details d
            where d.fixture_id=f.fixture_id and section=any(%s)
            group by d.fixture_id having count(distinct section)=%s)""")
        params.extend([list(required), len(set(required))])
    extra = "".join(" and " + clause for clause in filters)
    with conn.cursor() as cur:
        cur.execute(
            f"""select f.*,array[h.source_team_id::int,a.source_team_id::int] ids
        from ({FORM_FIXTURES}) f
        join football_team_source_links h on h.team_id=f.home and h.source_name='titan007' and h.id_system='league_team'
        join football_team_source_links a on a.team_id=f.away and a.source_name='titan007' and a.id_system='league_team'
        where hg>=0 and ag>=0 {extra}
        order by row_number() over(partition by source_competition_id,source_season order by start desc,titan),start desc,titan""",
            params or None,
        )
        keys = [x[0] for x in cur.description]
        result = {r[1]: dict(zip(keys, r, strict=True)) for r in cur.fetchall()}
    if include_schedules:
        result.update(
            linked_scheduled_games(
                conn,
                focus=focus,
                fixture_ids=fixture_ids,
                required=required,
            )
        )
    return result


def write_page(conn, g, kind, html):
    sha = hashlib.sha256(html.encode()).hexdigest()
    saved = []
    for section, value in sections(g, kind, html):
        if not value:
            continue
        with conn.cursor() as cur:
            cur.execute(
                """insert into football_match_details(fixture_id,section,payload,source_url,source_sha256)
            values(%s,%s,%s,%s,%s) on conflict do nothing""",
                (g["fixture_id"], section, Json(value), URL[kind].format(g["titan"]), sha),
            )
        saved.append(section)
    return saved


def batch(conn, limit, *, focus=None, kinds=None):
    if focus is not None:
        focus = list(dict.fromkeys(map(str, focus)))
        if not focus:
            return
    kinds = tuple(dict.fromkeys(kinds or URL))
    if not kinds or any(kind not in URL for kind in kinds):
        raise ValueError("detail kinds must be selected from the supported source pages")
    required_by_kind = {
        "d": {"stats", "events", "lineups", "appearances"},
        "a": {"injuries"},
    }
    required = tuple(section for kind in kinds for section in sorted(required_by_kind[kind]))
    required = tuple(dict.fromkeys(required))
    queue = DIR / "queue.json"
    if not queue.exists():
        queue.write_text(json.dumps(list(games(conn, focus=focus, include_schedules=True))))
    ids = json.loads(queue.read_text())
    scheduled = linked_scheduled_games(
        conn,
        focus=focus,
        required=required,
    )
    updated = list(dict.fromkeys([*ids, *scheduled]))
    if updated != ids:
        tmp = queue.with_suffix(".tmp")
        tmp.write_text(json.dumps(updated))
        tmp.replace(queue)
        ids = updated
    if focus is not None:
        selected = set(focus)
        ids = [mid for mid in ids if str(mid) in selected]
    done = DIR / "details-v2.jsonl"
    attempts = Counter()
    seen = set()
    if done.exists():
        with done.open() as stream:
            for line in stream:
                record = json.loads(line)
                key = record["key"]
                attempts[key] += 1
                if "error" not in record or attempts[key] >= 3:
                    seen.add(key)
    pending = [mid for mid in ids if any(kind + mid not in seen for kind in kinds)]
    if not pending:
        return
    targets = games(conn, focus=pending, include_schedules=True)
    if not targets:
        return
    with conn.cursor() as cur:
        cur.execute(
            """select fixture_id,array_agg(section) from football_match_details
            where fixture_id=any(%s) group by fixture_id""",
            ([g["fixture_id"] for g in targets.values()],),
        )
        sections_by_id = {fid: set(names) for fid, names in cur}
    base = {"stats", "lineups", "appearances"}
    covered = {fid for fid, names in sections_by_id.items() if base <= names}
    tasks = []
    for mid, g in targets.items():
        present = sections_by_id.get(g["fixture_id"], set())
        for kind in kinds:
            needed = required_by_kind[kind]
            if kind + mid not in seen and not needed <= present:
                tasks.append((kind, mid))
    if not tasks:
        return
    client = TitanClient()
    tasks.sort(
        key=lambda pair: (
            not (DIR / "".join(pair)).exists(),
            -attempts["".join(pair)],
            pair[0] == "d" and targets[pair[1]]["fixture_id"] in covered,
        )
    )
    failures = 0
    for kind, mid in tasks:
        key = kind + mid
        path = DIR / key
        if not path.exists() and not limit:
            break
        try:
            if not path.exists():
                limit -= 1
                options = {}
                if kind == "a":
                    # Use the OS resolver also used by the detail transport.
                    from curl_cffi import CurlOpt

                    host = "zq.titan007.com"
                    addresses = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
                    address = addresses[0][4][0]
                    options["curl_options"] = {CurlOpt.RESOLVE: [f"{host}:443:{address}".encode()]}
                html = client.get(
                    URL[kind].format(mid), referer="https://zq.titan007.com/", **options
                )
                if len(html) < 500:
                    raise ValueError("empty page")
                tmp = path.with_suffix(".tmp")
                tmp.write_text(html)
                tmp.replace(path)
            saved = write_page(conn, targets[mid], kind, path.read_text())
            status = {"key": key, "sections": saved}
            failures = 0
        except AcquisitionStopped:
            raise
        except psycopg2.Error:
            raise
        except Exception as exc:
            status = {"key": key, "error": type(exc).__name__}
            failures += 1
        with done.open("a") as stream:
            print(json.dumps(status), file=stream)
        print(status, flush=True)
        if failures >= 3:
            break


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=int, choices=range(0, 25), default=0)
    parser.add_argument("--match", dest="matches", action="append")
    parser.add_argument("--kind", dest="kinds", choices=tuple(URL), action="append")
    args = parser.parse_args()
    limit = args.requests
    with (
        (DIR / "details.lock").open("a") as lock,
        closing(
            psycopg2.connect(
                os.getenv("DATABASE_URL") or "dbname=fqp",
                options="-c lock_timeout=1000 -c statement_timeout=30000",
            )
        ) as conn,
    ):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        conn.autocommit = True
        try:
            with acquisition_session(DIR, max(1, limit)):
                batch(conn, limit, focus=args.matches, kinds=args.kinds)
        except AcquisitionStopped as exc:
            print(str(exc))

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
from datetime import datetime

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


def games(conn, *, focus=None, fixture_ids=None, missing=False):
    filters = []
    params = []
    for column, values in (("f.titan", focus), ("f.fixture_id", fixture_ids)):
        if values is not None:
            if not values:
                return {}
            filters.append(column + "=any(%s)")
            params.append(list(values))
    if missing:
        filters.append("""not exists(select from football_match_details d
            where d.fixture_id=f.fixture_id and section in ('lineups','appearances')
            group by d.fixture_id having count(*)=2)""")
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
        return {r[1]: dict(zip(keys, r, strict=True)) for r in cur.fetchall()}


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


def batch(conn, limit):
    targets = games(conn)
    queue = DIR / "queue.json"
    if not queue.exists():
        queue.write_text(json.dumps(list(targets)))
    ids = json.loads(queue.read_text())
    done = DIR / "details-v2.jsonl"
    records = [json.loads(line) for line in done.read_text().splitlines()] if done.exists() else []
    attempts = Counter(r["key"] for r in records)
    seen = {r["key"] for r in records if "error" not in r or attempts[r["key"]] >= 3}
    if len(seen) == 2 * len(ids):
        return
    client = TitanClient()
    tasks = [(k, m) for m in ids for k in URL if k + m not in seen and m in targets]
    if not tasks:
        return
    # Preserve outstanding events but schedule redundant detail pages last.
    with conn.cursor() as cur:
        cur.execute("""select fixture_id from football_match_details
            where section in ('stats','lineups','appearances')
            group by fixture_id having count(*)=3""")
        covered = {r[0] for r in cur.fetchall()}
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
    limit = parser.parse_args().requests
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
                batch(conn, limit)
        except AcquisitionStopped as exc:
            print(str(exc))

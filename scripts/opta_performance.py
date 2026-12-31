"""Match player stat lines against verified Opta fixtures, keeping regulation only."""

import hashlib
from collections import Counter, defaultdict

import psycopg2
from psycopg2.extras import Json, execute_values

from scripts import opta_season as opta


def validated(batch, rows):
    roster = {(r[2], r[1]) for r in batch}
    if len({r[0] for r in rows}) != len(rows) or any((p, s) not in roster for p, s, *_ in rows):
        return
    for side in ("home", "away"):
        team = [r for r in rows if r[1] == side]
        if not 890 <= sum(r[3] for r in team) <= 1000 or not any(r[4] is not None for r in team):
            return
    full = all(any(r[1] == s and r[8] for r in rows) for s in ("home", "away"))
    result = []
    for p, s, name, m, *metrics in rows:
        if (
            not name
            or not 0 <= m <= 90
            or any(x is not None and (x < 0 or x != int(x)) for x in [m, *metrics])
        ):
            return
        values = [int(x or 0) if full or i < 4 else None for i, x in enumerate(metrics)]
        if values[1] > values[0] or (full and values[5] > values[4]):
            return
        result.append(("opta:" + p, s, name, int(m), *values))
    return result


def run(db, apply):
    import duckdb

    path = opta.ROOT / "player_stats.parquet"
    with path.open("rb") as fp:
        digest = hashlib.file_digest(fp, "sha256").hexdigest()
    matches = {mid: (g, batch) for g, mid, batch in opta.candidates(db)}
    data = defaultdict(list)
    with duckdb.connect(config={"threads": 2}) as d:
        for mid, *row in d.execute(
            """select match_id, player_id,team_position,player_name,minsPlayed,totalScoringAtt,ontargetScoringAtt,goals,goalAssist,totalPass,accuratePass,totalTackle,interception,saves from read_parquet(?) where season>='2024' and competition in (select unnest(?)) and minsPlayed is not null""",
            [str(path), list(opta.LEAGUES)],
        ).fetchall():
            if mid in matches:
                data[mid].append(row)
    count = Counter()
    with db.cursor() as c:
        c.execute("select fixture_id from football_match_details where section='stats'")
        done = {r[0] for r in c}
        c.execute("select distinct fixture_id from football_player_performance")
        saved = {r[0] for r in c}
        for mid, (g, batch) in matches.items():
            fid = g["fixture_id"]
            if fid in done and fid in saved:
                continue
            rows = validated(batch, data[mid])
            if not rows:
                count["excluded"] += 1
                continue
            if fid not in done:
                stats = {
                    label: {s: str(sum(r[i] for r in rows if r[1] == s)) for s in ("home", "away")}
                    for i, label in [(4, "射门"), (5, "射正")]
                }
                count[g["source_competition_id"]] += 1
                if apply:
                    try:
                        c.execute(
                            """insert into football_match_details(fixture_id,section,payload,source_url,source_sha256) values(%s,'stats',%s,%s,%s) on conflict do nothing""",
                            (
                                fid,
                                Json(stats),
                                "https://github.com/peteowen1/pannadata/releases/tag/opta-latest#"
                                + mid,
                                digest,
                            ),
                        )
                        count["stats"] += c.rowcount
                    except psycopg2.Error as e:
                        print(fid, e.pgcode)
                        count["errors"] += 1
            if fid not in saved:
                count["players"] += len(rows)
                if apply:
                    try:
                        execute_values(
                            c,
                            "insert into football_player_performance values %s on conflict do nothing",
                            [(fid, *r, mid, digest) for r in rows],
                        )
                        count["added"] += c.rowcount
                    except psycopg2.Error as e:
                        print(fid, e.pgcode)
                        count["errors"] += 1
    print(count, flush=True)
    if count["errors"]:
        raise RuntimeError("performance insert failures")


def regulation(events, g):
    shots = Counter()
    goals = Counter()
    on = Counter()
    seen = set()
    for eid, side, kind, qual in events:
        if side not in ("home", "away") or eid in seen:
            return
        seen.add(eid)
        if kind == 16:
            if "28" in qual:
                goals["away" if side == "home" else "home"] += 1
                continue
            goals[side] += 1
        shots[side] += 1
        if kind == 16 or (kind == 15 and "82" not in qual):
            on[side] += 1
    if (goals["home"], goals["away"]) == (g["hg"], g["ag"]) and shots:
        return {
            k: {s: str(counter[s]) for s in ("home", "away")}
            for k, counter in [("射门", shots), ("射正", on)]
        }


def events(db, apply):
    import json

    import duckdb

    with db.cursor() as c:
        c.execute("select fixture_id from football_match_details where section='stats'")
        done = {r[0] for r in c}
        missing = {
            g["fixture_id"]: g
            for g in opta.games(db).values()
            if g["fixture_id"] not in done and g["timing_verified"]
        }
        if not missing:
            return
        refs = {mid: g for g, mid, _ in opta.candidates(db) if g["fixture_id"] in missing}
        for g in missing.values():
            if (str(g["titan"]), g["home_name"], g["away_name"], str(g["kickoff"])) == (
                "2786425",
                "曼彻斯特城",
                "利雅得新月",
                "2025-07-01 09:00:00",
            ):
                refs["3a41pluoc9xamo3hurovcbehg"] = g
        if not refs:
            return
        count = Counter()
        with duckdb.connect(config={"threads": 2}) as d:
            for path in opta.ROOT.glob("events_*.parquet"):
                data = defaultdict(list)
                for mid, eid, side, kind, q in d.execute(
                    """select f.match_id,e.event_id,case when e.team_id=f.home_team_id then 'home' when e.team_id=f.away_team_id then 'away' end,e.type_id,e.qualifier_json from read_parquet(?) e join read_parquet(?) f using(match_id,competition,season)
                    where e.period_id in (1,2) and e.type_id between 13 and 16 and f.match_id in (select unnest(?))""",
                    [str(path), str(opta.ROOT / "fixtures.parquet"), list(refs)],
                ).fetchall():
                    data[mid].append((eid, side, kind, json.loads(q)))
                for mid, rows in data.items():
                    g = refs[mid]
                    stats = regulation(rows, g)
                    if stats:
                        count[path.name] += 1
                        if apply:
                            try:
                                c.execute(
                                    """insert into football_match_details(fixture_id,section,payload,source_url,source_sha256) values(%s,'stats',%s,%s,%s) on conflict do nothing""",
                                    (
                                        g["fixture_id"],
                                        Json(stats),
                                        "https://github.com/peteowen1/pannadata/releases/tag/opta-latest#"
                                        + path.name
                                        + "/"
                                        + mid,
                                        hashlib.sha256(
                                            json.dumps(sorted(rows)).encode()
                                        ).hexdigest(),
                                    ),
                                )
                                count["added"] += c.rowcount
                            except psycopg2.Error as e:
                                print(g["titan"], e.pgcode)
                                count["errors"] += 1
        print(count, flush=True)
        if count["errors"]:
            raise RuntimeError("event insert failures")

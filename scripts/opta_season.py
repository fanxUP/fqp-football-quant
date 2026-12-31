"""Offline ingestion of verified pannadata opta-latest fixtures and lineups Parquet."""

import argparse
import hashlib
import json
import os
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path

import psycopg2
from psycopg2.extras import Json

from scripts.cross_details import DIR, games
from scripts.player_registry import sync

ROOT = DIR / "bulk/opta"
TEAMS = json.loads(
    (Path(__file__).resolve().parents[1] / "configs/titan007/english_opta_clubs.json").read_text()
)
LEAGUES = {
    "Championship": "37",
    "League_One": "英甲",
    "FA_Cup": "英足总杯",
    "League_Cup": "英联杯",
    "UCL": "欧冠杯",
    "UEL": "欧罗巴杯",
    "Conference_League": "欧协联",
    "EPL": "36",
}


def grouped():
    import duckdb

    with duckdb.connect(config={"threads": 2}) as d:
        d.read_parquet(str(ROOT / "fixtures.parquet")).create_view("fixtures")
        d.read_parquet(str(ROOT / "lineups.parquet")).create_view("lineups")
        data = d.execute(
            """select f.match_id,f.competition,left(f.match_date,10),try_cast(home_score as int),try_cast(away_score as int),
        l.team_name,l.team_position,l.player_id,l.player_name,l.is_starter,l.minutes_played,l.position,l.shirt_number
        from fixtures f join lineups l using(match_id,competition,season,match_date)
        where f.match_status='Played' and f.season>='2024' and f.competition in (select unnest(?))
        and ((l.team_position='home' and l.team_id=f.home_team_id) or (l.team_position='away' and l.team_id=f.away_team_id))
        order by f.match_id,l.player_id""",
            [list(LEAGUES)],
        )
        current = None
        batch = []
        for row in data.fetchall():
            if current and current != row[:5]:
                yield current, batch
                batch = []
            current = row[:5]
            batch.append(row[5:])
        if batch:
            yield current, batch


def sections(batch):
    players = []
    ids = set()
    for _, s, i, name, start, _m, pos, number in batch:
        if not i or i in ids or not name or start is None or s not in ("home", "away"):
            return
        ids.add(i)
        players.append(
            dict(
                player_id="opta:" + i,
                side=s,
                player_name=name,
                starter=int(start),
                position=pos,
                number=number,
            )
        )
    if Counter(p["side"] for p in players if p["starter"]) != {"home": 11, "away": 11}:
        return
    yield "lineups", players
    totals = Counter()
    played = []
    for p, row in zip(players, batch, strict=True):
        m = row[5]
        if m is None or not 0 <= m <= 90 or m != int(m):
            return
        totals[p["side"]] += int(m)
        if m or p["starter"]:
            played.append(dict(p, minutes=int(m)))
    if all(890 <= totals[s] <= 1000 for s in ("home", "away")):
        yield "appearances", dict(method="opta_reported", players=played)


def candidates(db):
    ref = defaultdict(list)
    for g in games(db).values():
        if not g["timing_verified"]:
            continue
        ref[
            g["source_competition_id"],
            str((g["kickoff"] - timedelta(hours=8)).date()),
            g["hg"],
            g["ag"],
            TEAMS.get(g["home_name"]),
            TEAMS.get(g["away_name"]),
        ].append(g)
    matches = defaultdict(list)
    for (mid, league, day, hg, ag), batch in grouped():
        teams = {s: {r[0] for r in batch if r[1] == s} for s in ("home", "away")}
        if any(len(t) != 1 for t in teams.values()):
            continue
        gs = ref.get((LEAGUES[league], day, hg, ag, teams["home"].pop(), teams["away"].pop()), [])
        home = next(r[0] for r in batch if r[1] == "home")
        away = next(r[0] for r in batch if r[1] == "away")
        if not gs:
            aliases = {"Bournemouth": "AFC Bournemouth", "MK Dons": "Milton Keynes Dons"}
            gs = ref.get(
                (LEAGUES[league], day, hg, ag, aliases.get(home, home), aliases.get(away, away)), []
            )
        if len(gs) == 1:
            matches[gs[0]["fixture_id"]].append((gs[0], mid, batch))
    for rows in matches.values():
        if len(rows) == 1:
            yield rows[0]


def run(db, apply, league=None, limit=None):
    counts = Counter()
    with db.cursor() as c:
        c.execute(
            "select fixture_id,section from football_match_details where section in ('lineups','appearances')"
        )
        done = set(c.fetchall())
        for g, i, batch in candidates(db):
            fid = g["fixture_id"]
            if league and g["source_competition_id"] not in league:
                continue
            if all((fid, k) in done for k in ("lineups", "appearances")):
                continue
            if limit and counts["fixtures"] >= limit:
                break
            counts["fixtures"] += 1
            for k, v in sections(batch):
                if (fid, k) in done:
                    continue
                counts[k] += 1
                counts[g["source_competition_id"] + k] += 1
                if apply:
                    try:
                        c.execute(
                            """insert into football_match_details(fixture_id,section,payload,source_url,source_sha256)
                        values(%s,%s,%s,%s,%s) on conflict do nothing""",
                            (
                                fid,
                                k,
                                Json(v),
                                "https://github.com/peteowen1/pannadata/releases/tag/opta-latest#"
                                + i,
                                hashlib.sha256(json.dumps(batch).encode()).hexdigest(),
                            ),
                        )
                        counts["added_" + k] += c.rowcount
                    except psycopg2.Error as exc:
                        print(fid, k, exc.pgcode)
                        counts["errors"] += 1
    print(counts)
    if apply:
        sync(db)
    if counts["errors"]:
        raise RuntimeError("section insert failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--league", nargs="+")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    db = psycopg2.connect(
        os.getenv("DATABASE_URL") or "dbname=fqp",
        options="-c lock_timeout=500 -c statement_timeout=15000",
    )
    db.autocommit = True
    run(db, args.apply, args.league, args.limit)

"""Project the reviewed six-season history snapshot into league reference batches."""

import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import UTC
from pathlib import Path

from scripts.league_reference_storage import import_season
from scripts.titan007_import import content_hash

LEAGUES = {
    36: ("premier-league", "英超", "英格兰超级联赛", 20),
    37: ("championship", "英冠", "英格兰冠军联赛", 24),
}
COUNTS = {36: [380, 380, 380], 37: [557, 557, 552]}


def publish(conn, batch_id, path):
    """Caller owns the transaction. Abort the entire snapshot on identity conflicts."""
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rounds = {
            mid: row
            for mid, *row in db.execute(
                "select match_id,league_id,season,home_id,away_id,round from league_results where league_id in (36,37)"
            )
        }
    with conn.cursor() as cur:
        cur.execute("""select source_team_id::bigint,team_id from football_team_source_links
            where source_name='titan007' and id_system='league_team'""")
        teams = dict(cur.fetchall())
        cur.execute("""select t.source_match_id,m.id from football_fixture_source_links t
            join football_fixture_source_links j using(fixture_id)
            join official_matches m on m.source_match_id=j.source_match_id and m.sport_type='football'
            where t.source_name='titan007' and t.id_system='matchId'
            and j.source_name='sporttery' and j.id_system='jc.matchId'
            and m.raw_json->>'source' is distinct from '500.com'""")
        links = defaultdict(set)
        for source, pk in cur:
            links[source].add(pk)
        cur.execute(
            """select m.id,m.league_name,a.team_id,b.team_id,m.kickoff_time,m.match_status,
            r.full_home_goals,r.full_away_goals,r.half_home_goals,r.half_away_goals
            from official_matches m
            join team_aliases a on a.source_name='sporttery_id' and a.is_verified and a.alias_name=m.raw_json->>'homeTeamId'
            join team_aliases b on b.source_name='sporttery_id' and b.is_verified and b.alias_name=m.raw_json->>'awayTeamId'
            left join official_results r on r.match_id=m.id and r.result_status='confirmed'
            where m.league_name in %s and m.sport_type='football' and m.raw_json->>'source' is distinct from '500.com'""",
            (tuple(x[2] for x in LEAGUES.values()),),
        )
        official = {}
        pending = defaultdict(set)
        for pk, league, a, b, time, status, *score in cur:
            if pk in official:
                raise ValueError("体彩球队身份冲突")
            official[pk] = (league, a, b, score)
            if status == "scheduled":
                pending[league, a, b, time].add(pk)
        cur.execute(
            """select c.competition_name_cn,c.competition_code,s.season_code
            from competition_seasons cs join competitions c on c.id=cs.competition_id
            join seasons s on s.id=cs.season_id where s.season_name='2026-2027' and c.competition_name_cn in %s""",
            (tuple(x[2] for x in LEAGUES.values()),),
        )
        codes = {name: (code, season) for name, code, season in cur}
        cur.execute(
            """select h.source_match_id,h.source_competition_id,h.source_season,h.source_home_team_id,h.source_away_team_id,
            h.kickoff_at,h.kickoff_at at time zone 'Asia/Shanghai',h.match_status,h.official_match_id,
            h.home_goals,h.away_goals,h.source_metadata->'home_half',h.source_metadata->'away_half'
            from football_history_matches h join football_history_batches b on b.id=h.batch_id
            where b.source_name='titan007' and b.state='published' and b.id=%s and h.source_competition_id in (36,37)
            order by h.source_match_id""",
            (batch_id,),
        )
        groups = defaultdict(list)
        used = set()
        for mid, lid, season, h, a, k, local, status, pk, *score in cur:
            if rounds[mid][:4] != [lid, season, h, a]:
                raise ValueError(mid)
            rnd = rounds[mid][4]
            league = LEAGUES[lid][2]
            ids = links[str(mid)].copy()
            if pk:
                ids.add(pk)
            inferred = not ids and status == "scheduled"
            if inferred:
                ids.update(pending[league, teams[h], teams[a], local])
            if len(ids) > 1 or ids & used:
                raise ValueError(mid)
            used.update(ids)
            pk = next(iter(ids), None)
            fallback = False
            if pk:
                name, x, y, result = official[pk]
                if (name, x, y) != (league, teams[h], teams[a]):
                    raise ValueError((mid, pk))
                if None not in result:
                    if status == "finished" and score != result:
                        raise ValueError((mid, score, result))
                    if status != "finished":
                        status, score, fallback = "finished", result, True
            extra = dict(
                homeHalf=score[2],
                awayHalf=score[3],
                officialResult=fallback,
                officialMatch=dict(id=pk, verification="pending" if inferred else "verified")
                if pk
                else None,
            )
            groups[lid, season].append(
                dict(
                    source_id=str(mid),
                    home_source_id=h,
                    away_source_id=a,
                    kickoff=k.astimezone(UTC).isoformat(),
                    roundId=f"r{rnd}" if rnd else "playoff",
                    status=status,
                    homeGoals=score[0],
                    awayGoals=score[1],
                    extra=extra,
                )
            )
    if len(groups) != 6 or len(used) != 1361:
        raise ValueError((len(groups), len(used)))
    for lid, (code, label, name, n) in LEAGUES.items():
        for year, count in enumerate(COUNTS[lid], 2024):
            season = f"{year}-{year + 1}"
            rows = groups[lid, season]
            ids = sorted({row[key] for row in rows for key in ("home_source_id", "away_source_id")})
            if (
                len(rows) != count
                or len({teams[i] for i in ids}) != n
                or sum(r["roundId"] == "playoff" for r in rows) != count - n * (n - 1)
            ):
                raise ValueError(season)
            config = dict(
                competition_code=code,
                competition_aliases=[codes[name][0]],
                competition_name=label,
                country="英格兰",
                source_league_id=lid,
                season=season,
                season_code=codes[name][1] if year == 2026 else f"eng:{season}",
                start_date=f"{year}-07-01",
                end_date=f"{year + 1}-06-30",
                is_current=year == 2026,
                expected_teams=n,
                total_rounds=2 * (n - 1),
                expected_fixtures=count,
            )
            raw = dict(history_batch=batch_id, fixtures=rows, config=config)
            data = dict(
                config=config,
                raw=raw,
                fixtures=rows,
                teams=[dict(source_id=i) for i in ids],
                standings={},
                source_as_of=None,
                source_acquired_at=None,
                content_sha256=content_hash(raw),
                report=dict(
                    scope_complete={},
                    fixture_coverage_complete=True,
                    details={r["source_id"]: r["extra"] for r in rows},
                ),
            )
            report = import_season(conn, data)
            print(
                label, season, report["competition_season_id"], report["batch_id"], report["status"]
            )

"""Enrich this list only, after schedule commit. No market writes or forecast runs."""

from dataclasses import asdict

from apps.backend.src.db import get_db
from scripts.business_time import business_today
from scripts.features.populate_teams_leagues import LEAGUES, populate_cursor
from scripts.fixture_official import bind_official, start
from scripts.jobs.reconcile_event_seasons import SPORTTERY_SEASON_URL, _candidate, flatten_leagues
from scripts.official_season_retention import retain_season_windows
from scripts.sporttery_client import SportteryClient
from scripts.team_registry import JC_LINK_CONFLICT, JC_TEAM_JOINS


def discover(client, catalog, league, raw, kickoff, seeds=None):
    """Require a matching JC game in the official one-day response."""
    if league in LEAGUES and str(raw.get("leagueId")) != LEAGUES[league][0]:
        return None
    name = raw.get("leagueAbbName")
    refs = [(i, x) for i, x in catalog.items() if name and x.get("leagueAbbCnName") == name]
    if len(refs) != 1:
        return None
    i, ref = refs[0]
    day = kickoff.date()
    hits = []
    for season in (ref.get("seasonList") or [])[:2]:
        response = client.get_uniform_league_matches(
            uniform_league_id=i,
            season_id=int(season["seasonId"]),
            start_date=str(day),
            end_date=str(day),
        )
        games = [
            x
            for d in response["value"].get("matchList", [])
            for x in d["subMatchList"]
            if str(x.get("gmMatchId")) == str(raw["matchId"])
        ]
        if (
            len(games) != 1
            or start(games[0]) != kickoff
            or not all(
                raw.get(s + "TeamAbbName")
                and games[0].get(s + "AbbCnName") == raw[s + "TeamAbbName"]
                for s in ("home", "away")
            )
        ):
            continue
        candidate = _candidate(season, response)
        if candidate.start_date <= day <= candidate.end_date:
            hits.append((candidate, response))
    if len(hits) != 1:
        return None
    candidate, response = hits[0]
    if seeds is not None:
        seeds[int(i), candidate.season_id, day] = response["value"]
    link = dict(uniform_league_id=i, official_name=name)
    return dict(
        league_name=league,
        season_name=candidate.season_name,
        start_date=candidate.start_date,
        end_date=candidate.end_date,
        selection_reason="current_started",
        boundary_source="sporttery",
        source_url=SPORTTERY_SEASON_URL,
        as_of_date=business_today(),
        official_league_refs=[link],
        evidence=[dict(**link, candidates=[asdict(candidate)])],
    )


def supplement(ids, *, seeds=None):
    with get_db() as db, db, db.cursor() as c:
        c.execute(
            """select m.id,m.source_match_id,m.raw_json,m.kickoff_time,m.league_name,l.fixture_id,
            (select count(distinct (season_start_date,season_end_date)) from official_event_season_retention r
            where r.league_name=m.league_name and m.kickoff_time::date between season_start_date and season_end_date)
            from official_matches m left join football_fixture_source_links l on l.source_name='sporttery'
            and l.id_system='jc.matchId' and l.source_match_id=m.source_match_id
            where m.source_match_id=any(%s) and m.kickoff_time>timezone('Asia/Shanghai',now())
            and lower(m.match_status) in ('scheduled','selling','not_started') order by m.kickoff_time,m.id""",
            (ids,),
        )
        rows = c.fetchall()
    if not rows:
        return {"listed": 0}
    missing = {}
    for _, _, raw, kt, league, _, n in rows:
        if n == 0:
            missing.setdefault(league, (raw, kt))
    windows = []
    errors = {}
    if missing:
        client = SportteryClient(timeout=3, max_retries=1)
        try:
            catalog = flatten_leagues(client.get_uniform_league_list())
            for league, (raw, kt) in missing.items():
                try:
                    window = discover(client, catalog, league, raw, kt, seeds)
                    if window:
                        windows.append(window)
                except Exception as exc:
                    errors[league] = type(exc).__name__
        except Exception as exc:
            errors["catalog"] = type(exc).__name__
        finally:
            client.close()
    with get_db() as db:
        with db, db.cursor() as c:
            c.execute("set local lock_timeout='300ms'; set local statement_timeout='3s'")
            if windows:
                retain_season_windows(db, windows)
            result = populate_cursor(c, source_ids=[row[1] for row in rows])
            c.execute(
                """SELECT m.id FROM official_matches m
              LEFT JOIN competitions comp ON comp.competition_name_cn=m.league_name
              LEFT JOIN competition_seasons cs ON cs.competition_id=comp.id
              LEFT JOIN seasons s ON s.id=cs.season_id AND m.kickoff_time::date BETWEEN s.start_date AND s.end_date
              WHERE m.id=ANY(%s) GROUP BY m.id HAVING count(s.id)<>1""",
                ([row[0] for row in rows],),
            )
            unresolved = {mid for (mid,) in c.fetchall()}
            c.execute(
                f"""SELECT m.id FROM official_matches m JOIN football_fixture_source_links l
                ON l.source_name='sporttery' AND l.id_system='jc.matchId' AND l.source_match_id=m.source_match_id
                {JC_TEAM_JOINS}
                WHERE m.id=ANY(%s) AND {JC_LINK_CONFLICT}""",
                ([row[0] for row in rows],),
            )
            gaps = {mid: "identity_conflict" for (mid,) in c.fetchall()}
        linked = 0
        for mid, _, raw, kt, league, fid, _ in rows:
            if fid:
                continue
            try:
                with db, db.cursor() as c:
                    c.execute("set local lock_timeout='300ms'; set local statement_timeout='3s'")
                    bind_official(c, mid, raw, kt, league, [])
                linked += 1
            except Exception as exc:
                gaps[mid] = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
    return dict(
        result,
        listed=len(rows),
        linked=linked,
        identity_gaps=gaps,
        season_errors=errors,
        seasons_added=len(windows),
        season_gaps=[
            mid
            for mid, _, _, kt, league, _, n in rows
            if mid in unresolved
            or n != 1
            and not any(
                w["league_name"] == league and w["start_date"] <= kt.date() <= w["end_date"]
                for w in windows
            )
        ],
    )

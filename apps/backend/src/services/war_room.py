"""Read-only match board. Official IDs and football fixture IDs are separate namespaces."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from scripts.fixture_archive import ROOT, read
from scripts.fixture_cycle import snapshots
from scripts.live_squads import ALIASES, CLUBS, roster_sheet

ZONE = ZoneInfo("Asia/Shanghai")


def catalog(cur, day, official, fixture=None):
    if fixture:
        cur.execute(
            """
            select distinct ( (evidence->>'reference_kickoff')::timestamptz
                              at time zone 'Asia/Shanghai')::date
            from football_fixture_source_links
            where fixture_id=%s and (source_name,id_system) in
                  (('sporttery','jc.matchId'),('espn','event'))
              and evidence->>'reference_kickoff' is not null
        """,
            (fixture,),
        )
        dates = cur.fetchall()
        if len(dates) != 1:
            return {"day": None, "matches": [], "conflict": bool(dates)}
        day = dates[0][0]
    if official:
        cur.execute("select kickoff_time::date from official_matches where id=%s", (official,))
        row = cur.fetchone()
        if not row:
            return {"day": None, "matches": []}
        day = row[0]
    cur.execute(
        """
        select m.id,m.kickoff_time,m.league_name,m.home_team_name,m.away_team_name,
               j.fixture_id,j.evidence->'team_ids',m.raw_json->>'matchNumStr'
        from official_matches m left join football_fixture_source_links j
          on j.source_name='sporttery' and j.id_system='jc.matchId'
          and j.source_match_id=m.source_match_id
          and (j.evidence->>'reference_kickoff')::timestamptz=m.kickoff_time at time zone 'Asia/Shanghai'
        where m.kickoff_time >= %s and m.kickoff_time < %s
        """,
        (day, day + timedelta(days=1)),
    )
    rows = [
        dict(
            official=official_id,
            kickoff=kickoff.isoformat(),
            league=league_name,
            home=home_team,
            away=away_team,
            fixture=fixture_id,
            teams=team_ids,
            code=code,
        )
        for official_id, kickoff, league_name, home_team, away_team, fixture_id, team_ids, code in cur.fetchall()
    ]
    linked = {r["fixture"] for r in rows}
    cur.execute(
        """
        select e.fixture_id,e.evidence,h.team_name_cn,a.team_name_cn
        from football_fixture_source_links e
        join teams h on h.id=(e.evidence->'team_ids'->>0)::bigint
        join teams a on a.id=(e.evidence->'team_ids'->>1)::bigint
        where e.source_name='espn' and e.id_system='event'
          and ((e.evidence->>'reference_kickoff')::timestamptz at time zone 'Asia/Shanghai')::date=%s
        """,
        (day,),
    )
    for fid, proof, home, away in cur.fetchall():
        if fid not in linked:
            start = datetime.fromisoformat(proof["reference_kickoff"]).astimezone(ZONE)
            rows.append(
                dict(
                    official=None,
                    fixture=fid,
                    teams=proof["team_ids"],
                    kickoff=start.replace(tzinfo=None).isoformat(),
                    league=proof["league_name"],
                    home=home,
                    away=away,
                )
            )
    return dict(day=day, matches=sorted(rows, key=lambda r: r["kickoff"]))


def post_sheets(event, start, names):
    """The post-match file is never a fallback for a prematch sheet."""
    path = ROOT / "post" / f"r{event}.json"
    if not path.is_file():
        return {}
    try:
        data = read(path)
        header = data["header"]
        game = header["competitions"][0]
        if (
            str(header["id"]) != event
            or datetime.fromisoformat(game["date"]) != start
            or game["status"]["type"]["state"] != "post"
        ):
            return {}
        result = {}
        for r in data["rosters"]:
            side = r["homeAway"]
            name = CLUBS.get(str(r["team"]["id"]))
            if ALIASES.get(name, name) != names[side] or side in result:
                return {}
            sheet = roster_sheet(r)
            if sheet:
                result[side] = sheet
        return result
    except OSError, KeyError, ValueError, TypeError, IndexError, AttributeError:
        return {}


def board(cur, fid):
    cur.execute(
        """
        select source_match_id,evidence from football_fixture_source_links
        where fixture_id=%s and source_name='espn' and id_system='event'
        """,
        (fid,),
    )
    links = cur.fetchall()
    cur.execute(
        """select kickoff,prediction,saved_at from football_fixture_forecasts
                   where fixture_id=%s and version='form5-poisson/v1'""",
        (fid,),
    )
    forecasts = cur.fetchall()
    base = forecasts[0][1] if len(forecasts) == 1 else None
    if len(links) == 1:
        event, proof = links[0]
        teams = proof["team_ids"]
        start = datetime.fromisoformat(proof["reference_kickoff"])
    elif not links and base:
        teams = [base["home"], base["away"]]
        start = forecasts[0][0]
    else:
        return None
    if len(teams) != 2 or teams[0] == teams[1] or not start.tzinfo:
        return None
    out = dict(
        fixture=fid,
        teams=teams,
        kickoff=start.astimezone(ZONE).replace(tzinfo=None).isoformat(),
        live={},
        post={},
        injuries={},
        badges={},
    )
    if (
        base
        and forecasts[0][0] == start
        and forecasts[0][2] < start
        and base.get("mode") == "prematch"
        and base.get("kickoff") == out["kickoff"]
        and datetime.fromisoformat(base["cutoff"]).replace(tzinfo=ZONE) < start
        and [base["home"], base["away"]] == teams
        and base.get("fixture_id") == fid
    ):
        out["form"] = {k: base.get(k) for k in ("samples", "cutoff", "probabilities", "prior_only")}
    if not links or not event.isdigit():
        return out
    cur.execute("select id,team_name_cn from teams where id=any(%s)", (teams,))
    names = dict(cur.fetchall())
    sides = dict(home=teams[0], away=teams[1])
    for side, team in sides.items():
        ids = [k for k, v in CLUBS.items() if ALIASES.get(v, v) == names.get(team)]
        if len(ids) == 1:
            out["badges"][side] = ids[0]
    now = datetime.now(ZONE)
    target = dict(**sides, kickoff=start, event=event, league=proof["league_name"])
    for team, provider, payload, at in snapshots(
        cur, target, min(now, start - timedelta(microseconds=1))
    ):
        side = "home" if team == teams[0] else "away"
        if provider != "espn":
            out["injuries"].setdefault(side, []).append(
                dict(
                    source=provider,
                    at=at,
                    names=[p["name"] for p in payload if p.get("status") == "i"],
                )
            )
            continue
        xi = payload.get("starters", [])
        if (
            payload.get("side") == side
            and payload.get("opponent") == teams[1 - teams.index(team)]
            and payload.get("competition") == target["league"]
            and len(xi) == 11
            and len({p["source_key"] for p in xi}) == 11
        ):
            out["live"][side] = dict(
                at=at, starters=xi, bench=payload.get("bench"), formation=payload.get("formation")
            )
    if now > start:
        out["post"] = post_sheets(event, start, {s: names[t] for s, t in sides.items()})
    players = []
    for sheets in (out["live"], out["post"]):
        keys = set()
        for sheet in sheets.values():
            group = sheet["starters"] + (sheet.get("bench") or [])
            players.extend(group)
            keys.update(p["source_key"] for p in group)
        if len(keys) != sum(
            len(s["starters"]) + len(s.get("bench") or []) for s in sheets.values()
        ):
            sheets.clear()
    if players:
        cur.execute(
            """select e.source_key,min(pl.source_key)
            from football_player_sources e join football_player_sources pl using(player_id)
            where e.source_key=any(%s) and pl.source_key ~ '^pl:[0-9]+$'
            group by e.source_key having count(*)=1""",
            ([p["source_key"] for p in players],),
        )
        photos = dict(cur.fetchall())
        for p in players:
            if p["source_key"] in photos:
                p["photo"] = photos[p["source_key"]][3:]
    return out

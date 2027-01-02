"""Read-only match board. Official IDs and football fixture IDs are separate namespaces."""

import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apps.backend.src.services.war_room_assets import player_asset_paths
from scripts.fixture_archive import ROOT, read
from scripts.fixture_cycle import snapshots
from scripts.live_squads import ALIASES, CLUBS, roster_sheet
from scripts.live_squads import ROOT as BULK

ZONE = ZoneInfo("Asia/Shanghai")


def catalog(cur, day, official, fixture=None):
    if fixture:
        cur.execute(
            """
            select distinct case
                when right(evidence->>'reference_kickoff',1)='Z'
                  or right(evidence->>'reference_kickoff',6) ~ '^[+-][0-9]{2}:[0-9]{2}$'
                  then ((evidence->>'reference_kickoff')::timestamptz at time zone 'Asia/Shanghai')::date
                else (evidence->>'reference_kickoff')::timestamp::date
              end
            from football_fixture_source_links
            where fixture_id=%s and (source_name,id_system) in
                  (('sporttery','jc.matchId'),('espn','event'),('titan007','matchId'))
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
          and case
            when right(e.evidence->>'reference_kickoff',1)='Z'
              or right(e.evidence->>'reference_kickoff',6) ~ '^[+-][0-9]{2}:[0-9]{2}$'
              then (e.evidence->>'reference_kickoff')::timestamptz at time zone 'Asia/Shanghai'
            else (e.evidence->>'reference_kickoff')::timestamp
          end::date=%s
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
            linked.add(fid)
    cur.execute(
        """
        select e.fixture_id,e.source_match_id,e.evidence,h.team_name_cn,a.team_name_cn
        from football_fixture_source_links e
        join teams h on h.id=(e.evidence->'team_ids'->>0)::bigint
        join teams a on a.id=(e.evidence->'team_ids'->>1)::bigint
        where e.source_name='titan007' and e.id_system='matchId'
          and e.evidence->>'reference_kickoff' is not null
          and ((e.evidence->>'reference_kickoff')::timestamptz at time zone 'Asia/Shanghai')::date=%s
        order by e.evidence->>'reference_kickoff',e.fixture_id
        """,
        (day,),
    )
    for fid, match_id, proof, home, away in cur.fetchall():
        if fid in linked:
            continue
        start = datetime.fromisoformat(proof["reference_kickoff"])
        if start.tzinfo is None:
            start = start.replace(tzinfo=ZONE)
        rows.append(
            dict(
                official=None,
                fixture=fid,
                teams=proof["team_ids"],
                kickoff=start.astimezone(ZONE).replace(tzinfo=None).isoformat(),
                league=proof["league_name"],
                home=home,
                away=away,
                code=str(match_id),
            )
        )
        linked.add(fid)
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


def season_form(fid, start, teams):
    """Display only linked pre-match aggregates. Never reconstruct an archived prediction."""
    try:
        with (BULK / "listed" / f"fixture-{fid}.json").open("rb") as stream:
            if os.fstat(stream.fileno()).st_mtime >= start.timestamp():
                return {}
            data = json.load(stream)
        if (
            data["fixture_id"] != fid
            or data["kickoff"] != start.astimezone(ZONE).replace(tzinfo=None).isoformat()
        ):
            return {}
        result = {}
        for side, team in zip(("home", "away"), teams, strict=True):
            row = data["form"][side]
            if row["team_id"] != team:
                return {}
            if row["played"] == 0:
                continue
            values = {k: row[k] for k in ("played", "points", "goals", "against")}
            if (
                any(type(v) is not int or v < 0 for v in values.values())
                or values["points"] > 3 * values["played"]
            ):
                return {}
            result[side] = values
        return result
    except OSError, KeyError, TypeError, ValueError:
        return {}


def _kickoff(value):
    result = datetime.fromisoformat(value) if isinstance(value, str) else value
    return result.replace(tzinfo=ZONE) if result.tzinfo is None else result.astimezone(ZONE)


def _stat_values(payload):
    if not isinstance(payload, dict):
        return {}
    fields = (("射门", "shots"), ("射正", "on_target"), ("角球", "corners"))
    result = {}
    for label, key in fields:
        sides = payload.get(label)
        if not isinstance(sides, dict):
            continue
        values = {}
        for side in ("home", "away"):
            try:
                value = float(sides[side])
            except KeyError, TypeError, ValueError:
                continue
            if value >= 0:
                values[side] = value
        if values:
            result[key] = values
    return result


def _recent_statistics(cur, teams, start):
    """Summarize only verified Titan fixtures completed before the target kickoff."""
    cur.execute(
        """
        select d.fixture_id,l.evidence,d.payload
        from football_match_details d
        join football_fixture_source_links l on l.fixture_id=d.fixture_id
          and l.source_name='titan007' and l.id_system='matchId'
        where d.section='stats'
          and jsonb_typeof(l.evidence->'team_ids')='array'
          and jsonb_array_length(l.evidence->'team_ids')=2
          and (l.evidence->'team_ids'->>0) ~ '^[1-9][0-9]*$'
          and (l.evidence->'team_ids'->>1) ~ '^[1-9][0-9]*$'
          and ((l.evidence->'team_ids'->>0)::bigint=any(%s)
            or (l.evidence->'team_ids'->>1)::bigint=any(%s))
          and l.evidence->>'reference_kickoff' is not null
          and case
            when right(l.evidence->>'reference_kickoff',1)='Z'
              or right(l.evidence->>'reference_kickoff',6) ~ '^[+-][0-9]{2}:[0-9]{2}$'
              then (l.evidence->>'reference_kickoff')::timestamptz at time zone 'Asia/Shanghai'
            else (l.evidence->>'reference_kickoff')::timestamp
          end < %s
        order by (l.evidence->>'reference_kickoff')::timestamp desc,d.fixture_id desc
        limit 80
        """,
        (teams, teams, start.astimezone(ZONE).replace(tzinfo=None)),
    )
    rows = cur.fetchall()
    samples = {team: [] for team in teams}
    for _, proof, payload in rows:
        try:
            home, away = map(int, proof["team_ids"])
            if home == away:
                continue
        except KeyError, TypeError, ValueError:
            continue
        values = _stat_values(payload)
        for team, side in ((home, "home"), (away, "away")):
            if team in samples and len(samples[team]) < 5:
                samples[team].append(
                    {key: value[side] for key, value in values.items() if side in value}
                )
    result = {}
    for side, team in zip(("home", "away"), teams, strict=True):
        useful = [row for row in samples[team] if row]
        if not useful:
            continue
        summary = {"samples": len(useful)}
        for key in ("shots", "on_target", "corners"):
            numbers = [row[key] for row in useful if key in row]
            if numbers:
                summary[key] = round(sum(numbers) / len(numbers), 1)
        result[side] = summary
    return result


def _detail_sheet(payload, side, source):
    if not isinstance(payload, list):
        return None
    players = []
    for row in payload:
        if not isinstance(row, dict) or row.get("side") != side:
            continue
        raw_key = row.get("player_id") or row.get("source_key")
        name = row.get("player_name") or row.get("name")
        if not raw_key or not isinstance(name, str) or not name.strip():
            return None
        key = str(raw_key)
        if ":" not in key:
            key = "titan:" + key
        players.append(
            dict(
                source_key=key,
                name=name.strip(),
                position=row.get("position"),
                number=row.get("number"),
            )
        )
    starters = [
        p
        for p, row in zip(
            players,
            [r for r in payload if isinstance(r, dict) and r.get("side") == side],
            strict=False,
        )
        if row.get("starter")
    ]
    bench = [
        p
        for p, row in zip(
            players,
            [r for r in payload if isinstance(r, dict) and r.get("side") == side],
            strict=False,
        )
        if not row.get("starter")
    ]
    if len(starters) != 11 or len({p["source_key"] for p in players}) != len(players):
        return None
    return dict(kind="historical", source=source, starters=starters, bench=bench)


def _badge_provider_id(team_code, team_name):
    if isinstance(team_code, str) and team_code.startswith("espn:"):
        provider_id = team_code[5:]
        if provider_id.isascii() and provider_id.isdecimal() and provider_id[0] != "0":
            return provider_id
    matches = [key for key, name in CLUBS.items() if ALIASES.get(name, name) == team_name]
    return matches[0] if len(matches) == 1 else None


def board(cur, fid):
    cur.execute(
        """
        select source_name,source_match_id,evidence,null,null from football_fixture_source_links
        where fixture_id=%s and ((source_name='espn' and id_system='event')
          or (source_name='titan007' and id_system='matchId'))
        union all
        select null,null,prediction,kickoff,saved_at from football_fixture_forecasts
        where fixture_id=%s and version='form5-poisson/v1'
        """,
        (fid, fid),
    )
    links, forecasts = [], []
    for provider, source, payload, kickoff, saved in cur.fetchall():
        if provider:
            links.append((provider, str(source), payload))
        else:
            forecasts.append((kickoff, payload, saved))
    base = forecasts[0][1] if len(forecasts) == 1 else None
    if len({provider for provider, _, _ in links}) != len(links):
        return None
    if links:
        provider, source, proof = next(
            (row for row in links if row[0] == "espn"),
            next((row for row in links if row[0] == "titan007"), links[0]),
        )
        teams = proof["team_ids"]
        start = _kickoff(proof["reference_kickoff"])
        for _, _, other in links:
            if list(other.get("team_ids", [])) != list(teams):
                return None
            if _kickoff(other.get("reference_kickoff")) != start:
                return None
        event = source if provider == "espn" else None
    elif not links and base:
        teams = [base["home"], base["away"]]
        start = _kickoff(forecasts[0][0])
        event = None
        proof = {"league_name": base.get("league")}
    else:
        return None
    if len(teams) != 2 or teams[0] == teams[1]:
        return None
    if base and (
        [base.get("home"), base.get("away")] != list(teams) or _kickoff(forecasts[0][0]) != start
    ):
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
    season = season_form(fid, start, teams)
    if season:
        out["season"] = season
    cur.execute("select id,team_name_cn,team_code from teams where id=any(%s)", (teams,))
    team_rows = cur.fetchall()
    names = {team_id: team_name for team_id, team_name, _ in team_rows}
    team_codes = {team_id: team_code for team_id, _, team_code in team_rows}
    if len(names) != 2:
        return None
    cur.execute(
        """select team_id,source_team_id from football_team_source_links
        where source_name='titan007' and id_system='league_team' and team_id=any(%s)""",
        (teams,),
    )
    titan_ids = {}
    conflicts = set()
    for team_id, source_team_id in cur.fetchall():
        if team_id in titan_ids and titan_ids[team_id] != source_team_id:
            conflicts.add(team_id)
        titan_ids[team_id] = source_team_id
    out["titan_teams"] = {
        side: titan_ids[team]
        for side, team in (("home", teams[0]), ("away", teams[1]))
        if team in titan_ids and team not in conflicts
    }
    sides = dict(home=teams[0], away=teams[1])
    now = datetime.now(ZONE)
    if event and event.isdigit():
        for side, team in sides.items():
            provider_id = _badge_provider_id(team_codes.get(team), names.get(team))
            if provider_id:
                out["badges"][side] = provider_id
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
                    at=at,
                    starters=xi,
                    bench=payload.get("bench"),
                    formation=payload.get("formation"),
                )
    cur.execute(
        """select section,payload,source_url from football_match_details
        where fixture_id=%s and section in ('stats','lineups')""",
        (fid,),
    )
    details = {section: (payload, source_url) for section, payload, source_url in cur.fetchall()}
    detail_stats, stats_source = details.get("stats", ({}, None))
    parsed_stats = _stat_values(detail_stats)
    if parsed_stats and now > start:
        out["stats"] = {
            side: {key: values[side] for key, values in parsed_stats.items() if side in values}
            for side in ("home", "away")
        }
        out["stats_source"] = "ESPN" if "espn.com" in (stats_source or "") else "Titan007"
    out["recent_stats"] = _recent_statistics(cur, teams, start)
    if now > start:
        if event and event.isdigit():
            out["post"] = post_sheets(event, start, {s: names[t] for s, t in sides.items()})
        if "lineups" in details:
            lineup_data, lineup_source = details["lineups"]
            source_name = "ESPN" if "espn.com" in (lineup_source or "") else "Titan007"
            for side in ("home", "away"):
                if side not in out["post"]:
                    sheet = _detail_sheet(lineup_data, side, source_name)
                    if sheet:
                        out["post"][side] = sheet
    players = []
    for sheets in (out["live"], out["post"]):
        group = [
            p for sheet in sheets.values() for p in sheet["starters"] + (sheet.get("bench") or [])
        ]
        if len({p["source_key"] for p in group}) != len(group):
            sheets.clear()
        else:
            players.extend(group)
    if players:
        cur.execute(
            """select e.source_key,
            count(distinct alias.source_key) filter(where alias.source_key ~ '^pl:[0-9]+$'),
            min(split_part(alias.source_key,':',2)) filter(where alias.source_key ~ '^pl:[0-9]+$'),
            count(distinct alias.source_key) filter(where alias.source_key ~ '^titan:[0-9]+$'),
            min(split_part(alias.source_key,':',2)) filter(where alias.source_key ~ '^titan:[0-9]+$')
            from football_player_sources e left join football_player_sources alias
              on alias.player_id=e.player_id
            where e.source_key=any(%s)
            group by e.source_key""",
            (sorted({p["source_key"] for p in players}),),
        )
        photos = {
            source: (pl_count, pl_id, titan_count, titan_id)
            for source, pl_count, pl_id, titan_count, titan_id in cur.fetchall()
        }
        local = player_asset_paths(
            {
                int(titan_id)
                for _, _, titan_count, titan_id in photos.values()
                if titan_count == 1 and titan_id
            }
        )
        for p in players:
            mapped = photos.get(p["source_key"])
            if not mapped:
                continue
            pl_count, pl_id, titan_count, titan_id = mapped
            if titan_count == 1 and titan_id and int(titan_id) in local:
                p["photo_url"] = f"/api/war-room/assets/player/{int(titan_id)}"
            elif pl_count == 1 and pl_id:
                p["photo"] = pl_id
    return out

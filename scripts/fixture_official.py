"""Official-day adapter for the existing independent forecast and report."""

from datetime import datetime, timedelta
from functools import lru_cache

from psycopg2.extras import Json

from scripts.fixture_daily import VERSION
from scripts.fixture_forecast import ZONE, forecast
from scripts.sporttery_client import SportteryClient


def local_time():
    return datetime.now(ZONE).replace(tzinfo=None)


class LeagueFeed:
    def __init__(self):
        self.games = lru_cache(maxsize=32)(self.games)
        self.client = SportteryClient(timeout=5, max_retries=1)

    def games(self, i, season, day, first=None, covered=frozenset()):
        from scripts.features.listed_context import season_rows

        return season_rows(
            self.client,
            i,
            season,
            max(first or day - timedelta(days=70), day - timedelta(days=70)),
            day,
            local_time(),
            covered=covered,
        )


def start(x):
    return datetime.fromisoformat(x["matchDate"] + "T" + x["matchTime"])


def league_history(rows, raw, end, teams):
    targets = [x for x in rows if str(x.get("gmMatchId")) == str(raw["matchId"])]
    if not targets:
        return None, {}
    (target,) = targets
    if start(target) != end or any(
        target[s + "AbbCnName"] != raw[s + "TeamAbbName"] for s in ("home", "away")
    ):
        raise ValueError("league identity conflict")
    mapping = {
        int(target["uniform" + s + "TeamId"]): team
        for s, team in zip(("Home", "Away"), teams, strict=True)
    }
    if len(mapping) != 2 or min(mapping) <= 0:
        raise ValueError("team identity conflict")
    history = {}
    for x in rows:
        if x["wbsjMatchSc"] != "Played" or x["uniformMatchId"] == target["uniformMatchId"]:
            continue
        h, a = (mapping.get(int(x["uniform" + s + "TeamId"])) for s in ("Home", "Away"))
        if not (h or a):
            continue
        score = x["sectionsNo999"].split(":")
        if len(score) != 2 or not all(v.isdigit() for v in score):
            continue
        key = "uniform:" + str(x["uniformMatchId"])
        row = dict(start=start(x), home=h, away=a, hg=int(score[0]), ag=int(score[1]))
        if history.setdefault(key, row) != row:
            raise ValueError("score conflict")
    return target, dict(sorted(history.items(), key=lambda r: r[1]["start"], reverse=True))


def season_window(records, name, day):
    """JC leagueId and uniformLeagueId are separate namespaces."""
    hits = {
        (
            int(ref["uniform_league_id"]),
            int(candidate["season_id"]),
            datetime.fromisoformat(candidate["start_date"]).date(),
        )
        for record in records
        for ref in record.get("evidence", [])
        if ref.get("official_name") == name and ref.get("uniform_league_id")
        for candidate in ref.get("candidates", [])
        if candidate.get("season_id")
        and candidate["start_date"] <= day.isoformat() <= candidate["end_date"]
    }
    return next(iter(hits)) if len(hits) == 1 else None


def season_ids(records, name, day):
    window = season_window(records, name, day)
    return window[:2] if window else None


def bind_official(c, mid, raw, end, league, rows):
    from scripts.features.populate_teams_leagues import LEAGUES

    if league in LEAGUES and str(raw.get("leagueId") or "") != LEAGUES[league][0]:
        raise ValueError("league identity conflict")

    c.execute(
        """select source_match_id,home_team_name,away_team_name,match_status from official_matches
    where id=%s and kickoff_time=%s and source_match_id=%s and league_name=%s
    and raw_json->>'homeTeamId'=%s and raw_json->>'awayTeamId'=%s
    and lower(match_status)<>'schedule_conflict'""",
        (mid, end, str(raw["matchId"]), league, str(raw["homeTeamId"]), str(raw["awayTeamId"])),
    )
    match = c.fetchone()
    if not match:
        raise ValueError("stale official identity")
    jc, hn, an, status = match
    teams = []
    for s, n in [("home", hn), ("away", an)]:
        c.execute(
            """select distinct t.id from teams t join team_aliases a on a.team_id=t.id
        where a.source_name='sporttery_id' and a.alias_name=%s and t.team_name_cn=%s""",
            (str(raw[s + "TeamId"]), n),
        )
        candidates = c.fetchall()
        if len(candidates) != 1:
            raise ValueError(f"unresolved {s} team")
        teams.append(candidates[0][0])
    if teams[0] == teams[1]:
        raise ValueError("same team")
    target, games = league_history(rows, raw, end, teams)
    keys = {"jc.matchId": jc}
    if target:
        keys["uniformMatchId"] = str(target["uniformMatchId"])
    proof = dict(
        method="official_day",
        team_ids=teams,
        reference_kickoff=end.replace(tzinfo=ZONE).isoformat(),
        league_name=league,
        official_match_id=mid,
        home_team_name=hn,
        away_team_name=an,
    )
    c.execute(
        """select distinct fixture_id from football_fixture_source_links where
    (source_name='sporttery' and ((id_system='jc.matchId' and source_match_id=%s) or (id_system='uniformMatchId' and source_match_id=%s)))
    or (evidence->'team_ids'=%s and (evidence->>'reference_kickoff')::timestamptz=%s)""",
        (jc, keys.get("uniformMatchId"), Json(teams), end.replace(tzinfo=ZONE)),
    )
    found = c.fetchall()
    if found:
        ((fid,),) = found
    else:
        c.execute("insert into football_fixtures default values returning id")
        fid = c.fetchone()[0]
    for kind, key in keys.items():
        c.execute(
            """select source_match_id,evidence from football_fixture_source_links where fixture_id=%s and source_name='sporttery' and id_system=%s""",
            (fid, kind),
        )
        existing = c.fetchone()
        if existing:
            v = existing[1]
            if (
                existing[0] != key
                or v.get("team_ids", teams) != teams
                or v.get("home_team_name", hn) != hn
                or v.get("away_team_name", an) != an
                or datetime.fromisoformat(v.get("reference_kickoff", proof["reference_kickoff"]))
                != end.replace(tzinfo=ZONE)
            ):
                raise ValueError("link conflict")
        else:
            c.execute(
                """insert into football_fixture_source_links(source_name,id_system,source_match_id,fixture_id,evidence) values('sporttery',%s,%s,%s,%s)""",
                (kind, key, fid, Json(proof)),
            )
    return fid, teams, status, games


def prepare(c, mid, raw, end, league, rows, *, local=None):
    fid, teams, status, games = bind_official(c, mid, raw, end, league, rows)
    c.execute(
        "select 1 from football_fixture_forecasts where fixture_id=%s and kickoff=%s",
        (fid, end.replace(tzinfo=ZONE)),
    )
    if c.fetchone():
        return fid, None
    if local:
        from scripts.features.season_prefix import related

        games.update(related(local, teams))
        games = dict(sorted(games.items(), key=lambda item: item[1]["start"], reverse=True))
    if not games:
        from scripts.fixture_forecast import history

        games = history(c)
    now = local_time()
    p = forecast(dict(fixture_id=fid, home=teams[0], away=teams[1], kickoff=end), games, now)
    if p["prior_only"]:
        return fid, None
    p.update(
        official_id=mid,
        league=league,
        calibrated=False,
        prior="two 1-1 games per team",
        sample_times={
            str(k): games[k]["start"].isoformat()
            for side in p["samples"].values()
            for k, _, _ in side
        },
    )
    if now >= end:
        return fid, p
    if status.lower() not in ("scheduled", "selling", "not_started"):
        return fid, None
    p.update(mode="prematch", version=VERSION)
    c.execute(
        """insert into football_fixture_forecasts(fixture_id,kickoff,version,prediction) values(%s,%s,%s,%s) on conflict do nothing""",
        (fid, end.replace(tzinfo=ZONE), VERSION, Json(p)),
    )
    return fid, None


def official_context(cur, a, at):
    oid = a["official_id"]
    cur.execute(
        """select home_team_name,away_team_name from official_matches m join football_fixture_source_links l on l.source_name='sporttery' and l.id_system='jc.matchId' and l.source_match_id=m.source_match_id where m.id=%s and l.fixture_id=%s and m.kickoff_time=%s and l.evidence->'team_ids'=%s""",
        (oid, a["fixture_id"], a["kickoff"], Json([a["home"], a["away"]])),
    )
    h, g = cur.fetchone()
    ctx = dict(
        official_id=oid, home_name=h, away_name=g, cutoff=at.isoformat(), official=[], verified=True
    )
    cur.execute(
        """select snapshot_time,array_agg(sp_value order by strpos('hda',option_code))
    from official_odds_snapshots where match_id=%s and play_type='spf' and is_open and sp_value>1 and snapshot_time<%s and option_code in ('h','d','a')
    group by snapshot_time having count(distinct option_code)=3 and count(*)=3 order by snapshot_time""",
        (oid, at),
    )
    rows = [(t, list(map(float, q))) for t, q in cur]
    if rows:
        ctx["official"].append(
            dict(
                market="spf",
                company="",
                count=len(rows),
                first=rows[0][1],
                last=rows[-1][1],
                since=rows[0][0].isoformat(),
                until=rows[-1][0].isoformat(),
                changes=sum(x[1] != y[1] for x, y in zip(rows, rows[1:], strict=False)),
            )
        )
    return ctx


def reconcile(cur, a, result, now):
    if now < datetime.fromisoformat(a["kickoff"]) or result["status"] == "conflict":
        return result
    cur.execute(
        """select r.full_home_goals,r.full_away_goals,r.half_home_goals,r.half_away_goals
    from official_matches m join official_results r on r.match_id=m.id
    join football_fixture_source_links l on l.source_match_id=m.source_match_id and l.source_name='sporttery' and l.id_system='jc.matchId'
    where l.fixture_id=%s and l.evidence->'team_ids'=%s and m.kickoff_time=%s and r.result_status in ('confirmed','final')""",
        (a["fixture_id"], Json([a["home"], a["away"]]), a["kickoff"]),
    )
    rows = cur.fetchall()
    if not rows:
        return result
    ((h, g, hh, gg),) = rows
    if h is None or g is None or min(h, g) < 0:
        return result
    if result.get("score", [h, g]) != [h, g]:
        return dict(status="conflict")
    key = "3" if h > g else "0" if h < g else "1"
    result = dict(
        status="matched",
        score=[h, g],
        actual=key,
        probability=a["probabilities"][key],
        result_source="sporttery",
    )
    if None not in (hh, gg):
        result["half"] = [hh, gg]
    return result


def selling(cur, mid, at, *, single=True):
    from scripts.sporttery_sales import (
        LIVE_STATUS_MAX_AGE,
        get_sporttery_sales_window,
        live_match_quote_sql,
        live_match_sale_sql,
    )

    if not get_sporttery_sales_window(at.replace(tzinfo=ZONE)).is_open:
        return False
    cur.execute(
        f"""with t as (select %s::timestamp as local_at, %s::timestamp as utc_at)
    select count(*)=3 and count(distinct q.option_code)=3 and bool_and((not %s or q.is_single_allowed is true) and ({live_match_quote_sql("q", "t.local_at")}))
    from official_matches m cross join t join official_odds_snapshots q on q.match_id=m.id
    where m.id=%s and ({live_match_sale_sql("t.local_at", "t.utc_at - %s", "t.utc_at")})
    and q.play_type='spf' and q.snapshot_time=(select max(snapshot_time) from official_odds_snapshots where match_id=m.id and play_type='spf' and snapshot_time<t.local_at)""",
        (at, at - timedelta(hours=8), single, mid, LIVE_STATUS_MAX_AGE),
    )
    return bool(cur.fetchone()[0])


def baseline(c, mid, end):
    c.execute(
        """select mp.predict_time,jsonb_object_agg(mp.option_code,mp.market_probability)
    from model_predictions mp join model_versions mv on mv.id=mp.model_version_id
    where mp.match_id=%s and mp.play_type='spf' and mv.model_name='market_baseline'
    and mp.validation_status='valid' and mp.predict_time<%s and mp.predict_time<=timezone('Asia/Shanghai',clock_timestamp())
    group by mp.predict_time having count(*)=3 and count(distinct mp.option_code)=3 order by mp.predict_time limit 1""",
        (mid, end),
    )
    row = c.fetchone()
    if not row:
        return None
    at, p = row
    return dict(at=at.isoformat(), probabilities=p)


def day_cycle(db, root, day):
    """Commit one fixture at a time. Never hold a transaction across HTTP."""
    from scripts.features import season_prefix
    from scripts.fixture_archive import header, publish, run, save
    from scripts.fixture_publication import publish as project
    from scripts.fixture_report import OUTCOME, prob

    feed = None
    batches = {}
    with db, db.cursor() as c:
        c.execute(
            """select m.id,m.raw_json,m.kickoff_time,m.league_name,l.fixture_id,l.evidence->'team_ids',
        ARRAY(SELECT r.raw_json FROM official_event_season_retention r WHERE r.league_name=m.league_name
              AND m.kickoff_time::date BETWEEN r.season_start_date AND r.season_end_date),
        exists(select from football_fixture_forecasts f where f.fixture_id=l.fixture_id and f.kickoff=(m.kickoff_time at time zone 'Asia/Shanghai'))
        from official_matches m left join football_fixture_source_links l on l.source_name='sporttery'
        and l.id_system='jc.matchId' and l.source_match_id=m.source_match_id
        where m.business_date=%s or (m.business_date=%s::date-1 and m.kickoff_time>timezone('Asia/Shanghai',now()))
        or (m.business_date=%s::date+1 and m.kickoff_time>timezone('Asia/Shanghai',now()))
        order by least(m.sale_stop_time,m.kickoff_time),m.id""",
            (day, day, day),
        )
        scheduled = c.fetchall()
    ids = set()
    states = {}
    for mid, raw, end, league, fid, teams, records, stored in scheduled:
        phase = "identity"
        try:
            if not stored:
                if (
                    fid
                    and (root / "replay" / str(fid) / "source.json").exists()
                    and (root / f"official-{mid}.json").exists()
                ):
                    states[mid] = "replay"
                    continue
                local = {}
                covered = set()
                try:
                    ids_for_day = season_window(records, raw["leagueAbbName"], end.date())
                    if ids_for_day and teams and end > local_time():
                        key = (league, ids_for_day)
                        if key not in batches:
                            batches[key] = season_prefix.published(
                                db, league, ids_for_day[2], end.date()
                            )
                        first, local = season_prefix.prefix(
                            batches[key],
                            ids_for_day[2],
                            local_time(),
                            [(end, teams)],
                            covered=covered,
                        )
                        local = {
                            k: g
                            for k, g in local.items()
                            if g["start"].date() >= end.date() - timedelta(days=70)
                        }
                    else:
                        first = ids_for_day[2] if ids_for_day else None
                    if ids_for_day and feed is None:
                        feed = LeagueFeed()
                    rows = (
                        feed.games(*ids_for_day[:2], end.date(), first, frozenset(covered))
                        if ids_for_day
                        else []
                    )
                    issue = "" if ids_for_day else "unresolved_season"
                except Exception as exc:
                    issue = type(exc).__name__
                    rows = []
                with db, db.cursor() as c:
                    fid, replay = prepare(c, mid, raw, end, league, rows, local=local)
                    c.execute(
                        "select exists(select from football_fixture_forecasts where fixture_id=%s and kickoff=%s)",
                        (fid, end.replace(tzinfo=ZONE)),
                    )
                    stored = c.fetchone()[0]
                if not stored:
                    phase = "replay"
                    with db, db.cursor() as c:
                        original = baseline(c, mid, end)
                        if replay:
                            data = run(c, fid, None, local_time(), replay=replay)
                            data["baseline"] = original
                            identity = header(c, data)
                    if replay and data["review"]["status"] == "matched":
                        publish(identity, root, data, replay=True)
                        states[mid] = "replay"
                    else:
                        states[mid] = "market_only" if original else "missing_history"
                        if issue:
                            states[mid] += ":" + issue
                        if original:
                            p = original["probabilities"]
                            md = f"""# {raw["matchNumStr"]} {raw["homeTeamAllName"]} vs {raw["awayTeamAllName"]}

球队历史不足，暂按体彩市场判断为{OUTCOME[max(p, key=p.get)]}。胜平负去水概率 {prob(p)}。无独立优势证据，不购买。"""
                            path = root / "baseline" / str(fid) / "source.json"
                            if not path.exists():
                                save(path, original, once=True)
                            save(
                                root / f"official-{mid}.json",
                                dict(
                                    official_id=mid,
                                    fixture_id=fid,
                                    mode="市场参考",
                                    pages=[dict(label="市场参考", markdown=md)],
                                ),
                            )
                    continue
            if end > local_time():
                ids.add(fid)
                phase = "publication"
                with db:
                    states[mid] = project(db, mid)
            else:
                states[mid] = "archived"
        except Exception as exc:
            states[mid] = phase + ":" + type(exc).__name__
    if feed is not None:
        feed.client.close()
    return ids, states

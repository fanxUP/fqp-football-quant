"""Demand-driven match context. No transactions while fetching provider data."""

import fcntl
import hashlib
import json
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta

import httpx

from apps.backend.src.db import get_db
from scripts.bind_live_day import bind
from scripts.features import season_prefix
from scripts.fixture_official import ZONE, league_history, local_time, season_ids, start
from scripts.live_squads import ROOT, club_registry, event_pair, scoreboard
from scripts.season_update import save
from scripts.sporttery_client import SportteryClient
from scripts.team_registry import JC_LINK_CONFLICT, JC_TEAM_JOINS

CACHE = ROOT / "listed"
ESPN = {
    "25": "eng.1",
    "20": "eng.2",
    "40": "ita.1",
    "32": "fra.1",
    "62": "esp.1",
    "55": "por.1",
    "2": "aus.1",
}
DAY = timedelta(days=1)


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def read(path):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError, ValueError:
        return {}


def season_rows(client, league, season, first, last, now, *, budget=None, seeds=None, covered=()):
    """Keep a coverage calendar including empty days. Recheck only volatile dates."""
    if not 0 <= (last - first).days <= 550:
        raise ValueError("invalid season window")
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"season-{league}-{season}.json"
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = read(path)
        rows = state.get("rows", {})
        checked = state.get("checked", {})
        pending = set()
        for row in rows.values():
            if row.get("wbsjMatchSc") != "Played" or not row.get("sectionsNo999"):
                pending.add(start(row).date())
        due = []
        seeds = seeds or {}
        for offset in range((last - first).days + 1):
            day = first + offset * DAY
            if day in covered:
                continue
            stamp = checked.get(str(day))
            if stamp and (league, season, day) not in seeds:
                age = now - datetime.fromisoformat(stamp)
                if (
                    day < now.date() - DAY
                    and day not in pending
                    and datetime.fromisoformat(stamp).date() > day
                ):
                    continue
                ttl = timedelta(hours=6) if day < now.date() - DAY else timedelta(minutes=30)
                if timedelta() <= age < ttl:
                    continue
            if (
                due
                and (league, season, day) not in seeds
                and (league, season, due[-1][1]) not in seeds
                and due[-1][1] + DAY == day
                and (day - due[-1][0]).days < 60
            ):
                due[-1][1] = day
            else:
                due.append([day, day])
        # Fetch the target first. Completed spans survive a subsequent HTTP failure.
        for lo, hi in reversed(due):
            data = seeds.get((league, season, lo))
            if data is None:
                if budget:
                    budget()
                data = client.get_uniform_league_matches(
                    uniform_league_id=league, season_id=season, start_date=str(lo), end_date=str(hi)
                )["value"]
            if (
                int(data.get("seasonId") or season) != season
                or int(data.get("uniformLeagueId") or league) != league
            ):
                raise ValueError("wrong season")
            fresh = {}
            for block in data["matchList"]:
                for row in block["subMatchList"]:
                    key = str(int(row["uniformMatchId"]))
                    if not lo <= start(row).date() <= hi:
                        continue
                    if fresh.setdefault(key, row) != row:
                        raise ValueError("conflicting fixture")
            if not fresh and (hi - lo).days >= 14:
                raise ValueError("empty multi-week season response")
            old = {
                k
                for k, r in rows.items()
                if lo <= start(r).date() <= hi and r.get("wbsjMatchSc") == "Played"
            }
            if any(fresh.get(k, {}).get("wbsjMatchSc") != "Played" for k in old):
                raise ValueError("completed game disappeared")
            if any(rows[k].get("sectionsNo999") and not fresh[k].get("sectionsNo999") for k in old):
                raise ValueError("completed score disappeared")
            # Evict superseded schedules only within the refreshed span.
            rows = {k: r for k, r in rows.items() if not lo <= start(r).date() <= hi}
            rows.update(fresh)
            for n in range((hi - lo).days + 1):
                checked[str(lo + n * DAY)] = now.isoformat()
            save(path, encode(dict(rows=rows, checked=checked)))
        return [
            r
            for r in rows.values()
            if first <= start(r).date() <= last and start(r).date() not in covered
        ]


def match_event(board, kickoff, teams, *, registry, strict=False):
    unresolved = False
    hits = []
    for event in board["events"]:
        instant = datetime.fromisoformat(event["date"])
        if not instant.tzinfo or instant.astimezone(ZONE).replace(tzinfo=None) != kickoff:
            continue
        (game,) = event["competitions"]
        if (
            not str(event.get("id", "")).isdecimal()
            or datetime.fromisoformat(game.get("date", event["date"])) != instant
        ):
            continue
        clubs = game["competitors"]
        try:
            pair = event_pair(event, registry)
        except KeyError, ValueError:
            unresolved = True
            continue
        if pair == list(reversed(teams)):
            unresolved = True
        if pair == list(teams):
            hits.append(
                dict(
                    id=str(event["id"]),
                    date=event["date"],
                    state=event.get("status", {}).get("type", {}).get("state"),
                    venue=game.get("venue"),
                    status=game.get("status"),
                    competitors=clubs,
                    weather=event.get("weather"),
                )
            )
    if strict and (len(hits) > 1 or (not hits and unresolved)):
        raise ValueError("provider conflict")
    return hits[0] if len(hits) == 1 else None


def index_season(rows, now):
    """One pass per season, including matches outside the JC list."""
    targets = defaultdict(list)
    history = defaultdict(dict)
    completed = 0
    for row in rows:
        targets[str(row.get("gmMatchId"))].append(row)
        if row.get("wbsjMatchSc") != "Played" or start(row) + timedelta(hours=3) >= now:
            continue
        completed += 1
        for side in ("uniformHomeTeamId", "uniformAwayTeamId"):
            history[int(row[side])][int(row["uniformMatchId"])] = row
    return targets, history, completed


def project(fid, raw, kt, teams, key, index, event, *, local=None, gap=None):
    local = local or {}
    prior = season_prefix.related(local, teams)
    path = CACHE / f"fixture-{int(fid)}.json"
    previous = read(path)
    targets, history, completed = index
    hits = targets.get(str(raw["matchId"]), [])
    if len(hits) != 1:
        raise ValueError("unconfirmed league fixture")
    target = hits[0]
    sides = ("uniformHomeTeamId", "uniformAwayTeamId")
    relevant = history.get(int(target[sides[0]]), {}) | history.get(int(target[sides[1]]), {})
    related = [relevant[k] for k in sorted(relevant)]
    facts = [
        (
            r["uniformMatchId"],
            r["matchDate"],
            r["matchTime"],
            r[sides[0]],
            r[sides[1]],
            r.get("sectionsNo999"),
        )
        for r in related
    ]
    signature = hashlib.sha256(
        encode(
            [
                key,
                teams,
                raw["matchId"],
                raw["homeTeamAbbName"],
                raw["awayTeamAbbName"],
                kt.isoformat(),
                [
                    target.get(k)
                    for k in (
                        *sides,
                        "uniformMatchId",
                        "homeAbbCnName",
                        "awayAbbCnName",
                        "matchDate",
                        "matchTime",
                    )
                ],
                [
                    [k, g["start"].isoformat(), g["home"], g["away"], g["hg"], g["ag"]]
                    for k, g in sorted(prior.items())
                ],
                facts,
            ]
        )
    ).hexdigest()
    if previous.get("signature") == signature:
        result = previous
    else:
        target, games = league_history([target, *related], raw, kt, teams)
        if not target:
            raise ValueError("unconfirmed league fixture")
        games.update(prior)
        form = {}
        for side, team in zip(("home", "away"), teams, strict=True):
            scores = [
                (g["hg"], g["ag"]) if g["home"] == team else (g["ag"], g["hg"])
                for g in games.values()
                if team in (g["home"], g["away"])
            ]
            form[side] = (
                dict(
                    team_id=team,
                    played=len(scores),
                    goals=sum(x for x, _ in scores),
                    against=sum(y for _, y in scores),
                    points=sum(3 if x > y else int(x == y) for x, y in scores),
                )
                if scores
                else dict(team_id=team, played=0)
            )
        result = dict(
            signature=signature,
            fixture_id=fid,
            kickoff=kt.isoformat(),
            uniform_league_id=key[0],
            season_id=key[1],
            uniform_match_id=target["uniformMatchId"],
            form=form,
        )
    result["league_completed"] = completed + len(local)
    result["espn_gap"] = gap
    result["espn_confirmed"] = event is not None
    if (
        event
        or previous.get("season_id") != key[1]
        or previous.get("uniform_league_id") != key[0]
        or previous.get("kickoff") != kt.isoformat()
        or previous.get("form", {}).get("home", {}).get("team_id") != teams[0]
        or previous.get("form", {}).get("away", {}).get("team_id") != teams[1]
    ):
        result["espn"] = event
    else:
        result["espn"] = previous.get("espn")
    save(path, encode(result))


def supplement(ids, *, seeds=None):
    if not ids:
        return dict(ready=0, espn=0, requests=0, gaps={})
    with get_db() as db, db, db.cursor() as c:
        c.execute(
            f"""select m.id,l.fixture_id,m.raw_json,m.kickoff_time,jh.team_id,ja.team_id,
        r.season_start_date,r.raw_json,e.source_match_id,e.evidence,m.league_name
        from official_matches m join football_fixture_source_links l on l.source_name='sporttery'
        and l.id_system='jc.matchId' and l.source_match_id=m.source_match_id
        left join football_fixture_source_links e on e.fixture_id=l.fixture_id and e.source_name='espn' and e.id_system='event'
        {JC_TEAM_JOINS}
        join official_event_season_retention r on r.league_name=m.league_name
        and m.kickoff_time::date between r.season_start_date and r.season_end_date
        where m.source_match_id=any(%s) and m.kickoff_time>timezone('Asia/Shanghai',now())
        and lower(m.match_status) in ('scheduled','selling','not_started') and not {JC_LINK_CONFLICT}
        order by m.kickoff_time,m.id""",
            (ids,),
        )
        matches = c.fetchall()
        registry = club_registry(c) if matches else {}
    now = local_time()
    groups = defaultdict(list)
    gaps = {}
    seen = set()
    for mid, fid, raw, kt, h, a, first, record, ref, proof, name in matches:
        key = season_ids([record], raw.get("leagueAbbName"), kt.date())
        if not key or mid in seen:
            gaps[mid] = "ambiguous season"
        else:
            groups[(*key, first, name)].append((mid, fid, raw, kt, [h, a], ref, proof))
        seen.add(mid)
    if not groups or seen == gaps.keys():
        return dict(ready=0, espn=0, requests=0, gaps=gaps)
    deadline = time.monotonic() + 12
    requests = ready = events = 0

    def budget():
        nonlocal requests
        if time.monotonic() >= deadline:
            raise TimeoutError("next schedule tick")
        requests += 1

    def fetch(url):
        budget()
        return httpx.get(url, timeout=3)

    client = SportteryClient(timeout=3, max_retries=1)
    boards = {}
    try:
        for (league, season, first, name), batch in groups.items():
            batch = [x for x in batch if x[0] not in gaps]
            if not batch:
                continue
            try:
                with get_db() as db:
                    published = season_prefix.published(db, name, first, batch[0][3].date())
                covered = set()
                first, local = season_prefix.prefix(
                    published, first, now, [(x[3], x[4]) for x in batch], covered=covered
                )
                rows = season_rows(
                    client,
                    league,
                    season,
                    first,
                    max(x[3].date() for x in batch),
                    now,
                    budget=budget,
                    seeds=seeds,
                    covered=covered,
                )
                index = index_season(rows, now)
            except Exception as exc:
                gaps.update({x[0]: type(exc).__name__ for x in batch})
                continue
            for mid, fid, raw, kt, teams, ref, proof in batch:
                if mid in gaps:
                    continue
                event = None
                comp = ESPN.get(str(raw.get("leagueId")))
                day = kt.replace(tzinfo=ZONE).astimezone(UTC).date()
                if comp:
                    try:
                        if ref and (
                            proof.get("team_ids") != teams
                            or proof.get("league_name") != comp
                            or datetime.fromisoformat(proof["reference_kickoff"])
                            != kt.replace(tzinfo=ZONE)
                        ):
                            raise ValueError("provider conflict")
                        if (comp, day) not in boards:
                            boards[comp, day] = None
                            boards[comp, day] = scoreboard(comp, day, fetch, ttl=1800)
                        if boards[comp, day] is None:
                            raise OSError("scoreboard unavailable")
                        candidate = match_event(
                            boards[comp, day], kt, teams, registry=registry, strict=True
                        )
                        if candidate:
                            if ref and ref != candidate["id"]:
                                raise ValueError("provider conflict")
                            if not ref:
                                source = next(
                                    e
                                    for e in boards[comp, day]["events"]
                                    if str(e["id"]) == candidate["id"]
                                )
                                row = dict(
                                    home=teams[0],
                                    away=teams[1],
                                    fixture_id=fid,
                                    kickoff=kt.isoformat(),
                                )
                                with get_db() as db:
                                    bind(db, row, source, comp, True, registry=registry)
                            event = candidate
                    except Exception as exc:
                        gaps[mid] = (
                            "espn_conflict"
                            if str(exc) == "provider conflict"
                            else "deferred"
                            if isinstance(exc, TimeoutError)
                            else "espn_fetch_failed"
                            if isinstance(exc, (httpx.HTTPError, OSError))
                            else "espn_invalid"
                        )
                if not event:
                    gaps.setdefault(mid, "espn_not_listed" if comp else "espn_unsupported")
                try:
                    project(
                        fid,
                        raw,
                        kt,
                        teams,
                        (league, season),
                        index,
                        event,
                        local=local,
                        gap=gaps.get(mid),
                    )
                    ready += 1
                    events += int(bool(event))
                except Exception as exc:
                    gaps[mid] = type(exc).__name__
    finally:
        client.close()
    return dict(ready=ready, espn=events, requests=requests, gaps=gaps)

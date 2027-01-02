"""Bind nearby ESPN events to verified schedules using the collector's existing cache."""

import json
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

import psycopg2

from scripts.bind_live_day import bind
from scripts.english_fixture_history import ENGLISH_FIXTURES
from scripts.fixture_forecast import ZONE
from scripts.live_squads import ROOT, club_registry, event_pair


def discover(db, now, apply=False):
    counts = Counter()
    cross_by_key = defaultdict(list)
    cross_days = set()
    with db, db.cursor() as cur:
        teams = club_registry(cur)
        by_key = defaultdict(list)
        cur.execute(
            f"""select distinct source_competition_id,home,away,kickoff,fixture_id
            from ({ENGLISH_FIXTURES}) e where kickoff>%s and kickoff<=%s""",
            (
                now.astimezone(ZONE).replace(tzinfo=None),
                (now + timedelta(hours=24)).astimezone(ZONE).replace(tzinfo=None),
            ),
        )
        for label, h, a, start, fid in cur:
            by_key[str(label), h, a, start].append(fid)
        cur.execute(
            """select s.titan,s.kickoff,h.team_id,a.team_id
            from football_cross_schedule s
            join football_team_source_links h on h.source_name='titan007'
              and h.id_system='league_team' and h.source_team_id=s.home_source
            join football_team_source_links a on a.source_name='titan007'
              and a.id_system='league_team' and a.source_team_id=s.away_source
            where s.kickoff between %s and %s
              and not exists(select from football_fixture_source_links l
                where l.source_name='titan007' and l.id_system='matchId'
                  and l.source_match_id=s.titan)""",
            (
                (now - timedelta(hours=72)).astimezone(ZONE).replace(tzinfo=None),
                (now + timedelta(hours=24)).astimezone(ZONE).replace(tzinfo=None),
            ),
        )
        for titan, kickoff, home, away in cur:
            local_start = (
                kickoff.replace(tzinfo=ZONE) if kickoff.tzinfo is None else kickoff.astimezone(ZONE)
            )
            cross_by_key[home, away, local_start.replace(tzinfo=None)].append(str(titan))
            cross_days.add(local_start.astimezone(UTC).date())
    for day in sorted(
        {
            now.astimezone(UTC).date(),
            (now + timedelta(hours=24)).astimezone(UTC).date(),
            *cross_days,
        }
    ):
        for number, label in enumerate(("36", "37", "英甲", "英乙"), 1):
            comp = f"eng.{number}"
            path = ROOT / f"live-{comp}-{day}.json"
            if not path.exists():
                continue
            try:
                board = json.loads(path.read_bytes())
                if board["leagues"][0]["slug"] != comp:
                    raise ValueError("league")
                events = board["events"]
            except OSError, ValueError, IndexError, KeyError, TypeError:
                counts["bad_board"] += 1
                continue
            refs = [str(e["id"]) for e in events if isinstance(e, dict) and e.get("id")]
            if not refs:
                continue
            with db, db.cursor() as cur:
                cur.execute(
                    "select source_match_id from football_fixture_source_links where source_name='espn' and id_system='event' and source_match_id=any(%s)",
                    (refs,),
                )
                known = {x[0] for x in cur}
            for e in events:
                if not isinstance(e, dict):
                    counts["bad_event"] += 1
                    continue
                try:
                    start = datetime.fromisoformat(e["date"])
                    state = e["status"]["type"]["state"]
                    status_name = e["status"]["type"]["name"]
                    upcoming = state == "pre" and now < start <= now + timedelta(hours=24)
                    completed = (
                        state == "post"
                        and status_name == "STATUS_FULL_TIME"
                        and e["status"]["type"].get("completed") is True
                        and e["status"].get("period") == 2
                        and now - timedelta(hours=72) <= start <= now
                    )
                    event_id = str(e["id"])
                    if event_id in known or not (upcoming or completed):
                        continue
                    if start.astimezone(UTC).date() != day or (
                        upcoming and status_name != "STATUS_SCHEDULED"
                    ):
                        continue
                    (match,) = e["competitions"]
                    if (
                        datetime.fromisoformat(match["date"]) != start
                        or match["status"]["type"] != e["status"]["type"]
                    ):
                        raise ValueError("event mismatch")
                    home, away = event_pair(e, teams)
                    sides = dict(home=home, away=away)
                    local = start.astimezone(ZONE).replace(tzinfo=None)
                    cross_ids = cross_by_key[home, away, local]
                    if completed and not cross_ids:
                        continue
                    if completed and len(cross_ids) != 1:
                        counts[f"review/cross/{event_id}/AmbiguousTitanSchedule"] += 1
                        continue
                    ids = by_key[label, sides["home"], sides["away"], local]
                    if len(ids) > 1 or (number <= 2 and not ids):
                        raise ValueError("fixture identity")
                    row = dict(sides, fixture_id=ids[0] if ids else None, kickoff=local.isoformat())
                    if completed:
                        row["source_schedule"] = "titan007_cross"
                    counts[
                        bind(
                            db,
                            row,
                            e,
                            comp,
                            apply,
                            registry=teams,
                            allow_completed=completed,
                        )
                    ] += 1
                except (psycopg2.Error, ValueError, TypeError, KeyError, IndexError) as exc:
                    counts[f"review/{comp}/{e.get('id')}/{type(exc).__name__}"] += 1
    return dict(counts)

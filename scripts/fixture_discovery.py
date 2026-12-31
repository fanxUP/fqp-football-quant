"""Register upcoming events from the collector's existing cache without fetching or editing it."""

import json
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

import psycopg2

from scripts.bind_live_day import bind
from scripts.english_analysis import fixtures
from scripts.fixture_forecast import ZONE
from scripts.live_squads import ALIASES, CLUBS, ROOT


def discover(db, now, apply=False):
    counts = Counter()
    with db, db.cursor() as cur:
        cur.execute(
            "select source_match_id from football_fixture_source_links where source_name='espn' and id_system='event'"
        )
        known = {x[0] for x in cur}
        cur.execute("select team_name_cn,min(id) from teams group by 1 having count(*)=1")
        teams = dict(cur.fetchall())
        by_key = defaultdict(list)
        for f in fixtures(cur):
            by_key[str(f["source_competition_id"]), f["home"], f["away"], f["kickoff"]].append(
                f["fixture_id"]
            )
    for day in sorted(
        {now.astimezone(UTC).date(), (now + timedelta(hours=24)).astimezone(UTC).date()}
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
            for e in events:
                if not isinstance(e, dict):
                    counts["bad_event"] += 1
                    continue
                try:
                    start = datetime.fromisoformat(e["date"])
                    if e["id"] in known or not now < start <= now + timedelta(hours=24):
                        continue
                    if (
                        start.astimezone(UTC).date() != day
                        or e["status"]["type"]["name"] != "STATUS_SCHEDULED"
                    ):
                        continue
                    (match,) = e["competitions"]
                    if (
                        datetime.fromisoformat(match["date"]) != start
                        or match["status"]["type"] != e["status"]["type"]
                    ):
                        raise ValueError("event mismatch")
                    sides = {}
                    for s in match["competitors"]:
                        name = CLUBS[s["team"]["id"]]
                        sides[s["homeAway"]] = teams[ALIASES.get(name, name)]
                    local = start.astimezone(ZONE).replace(tzinfo=None)
                    ids = by_key[label, sides["home"], sides["away"], local]
                    if len(ids) > 1 or (number <= 2 and not ids):
                        raise ValueError("fixture identity")
                    row = dict(sides, fixture_id=ids[0] if ids else None, kickoff=local.isoformat())
                    counts[bind(db, row, e, comp, apply)] += 1
                except (psycopg2.Error, ValueError, TypeError, KeyError, IndexError) as exc:
                    counts[f"review/{comp}/{e.get('id')}/{type(exc).__name__}"] += 1
    return dict(counts)

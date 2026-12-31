"""Read-only per-fixture replay of live evidence from a cached ESPN UTC matchday."""

import argparse
import json
import os
from contextlib import closing
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg2

from scripts.detail_evidence import enrich
from scripts.english_analysis import fixtures, with_cross_results
from scripts.live_squads import ALIASES, CLUBS, ROOT

ZONE = ZoneInfo("Asia/Shanghai")


def displayed_checks(lines):
    """Audit what the analysis actually displays. Missing text is not a negative finding."""
    line = next((item for item in lines if item.startswith("ESPN 首发")), None)
    if not line:
        return {"status": "待首发核验"}
    return {
        "status": "已关联首发",
        "conflict": "忽略旧伤停提示" in line,
        "regular_change": "近5场主力变化" in line,
        "rotation": "最多更换" in line,
        "replacement": "同位置新增首发" in line,
        "comparison": "近5场每90分钟" in line,
    }


def audit(cur, day, now):
    cur.execute("select team_name_cn,min(id) from teams group by 1 having count(*)=1")
    teams = dict(cur.fetchall())
    base = fixtures(cur)
    history = with_cross_results(cur, base)
    for number, comp in enumerate(("36", "37", "英甲", "英乙"), 1):
        board = json.loads((ROOT / f"live-eng.{number}-{day}.json").read_bytes())
        for event in board["events"]:
            start = datetime.fromisoformat(event["date"]).astimezone(ZONE).replace(tzinfo=None)
            cutoff = min(start, now)
            row = dict(
                event=event["id"],
                competition=comp,
                kickoff=start.isoformat(),
                cutoff=cutoff.isoformat(),
            )
            for t in event["competitions"][0]["competitors"]:
                name = CLUBS.get(t["team"]["id"])
                name = ALIASES.get(name, name)
                row[t["homeAway"] + "_name"] = name
                row[t["homeAway"]] = teams.get(name)
            matches = [
                t
                for t in base
                if t["home"] == row.get("home")
                and t["away"] == row.get("away")
                and t["kickoff"] == start
                and str(t["source_competition_id"]) == comp
            ]
            row["fixture_id"] = matches[0]["fixture_id"] if len(matches) == 1 else None
            cur.execute(
                """select fixture_id,evidence from football_fixture_source_links
            where source_name='espn' and id_system='event' and source_match_id=%s""",
                (event["id"],),
            )
            link = cur.fetchone()
            if link:
                fid, proof = link
                if (
                    proof.get("team_ids") != [row.get("home"), row.get("away")]
                    or proof.get("league_name") != f"eng.{number}"
                    or proof.get("reference_kickoff") != start.replace(tzinfo=ZONE).isoformat()
                    or row["fixture_id"] not in (None, fid)
                ):
                    yield dict(row, error="fixture_conflict")
                    continue
                row["fixture_id"] = fid
            if not row.get("home") or not row.get("away") or (number <= 2 and len(matches) != 1):
                yield dict(row, error="unresolved_fixture")
                continue
            target = matches[0] if matches else dict(row, source_competition_id=comp, kickoff=start)
            data = dict(
                verified=True,
                cutoff=cutoff.isoformat(),
                home={"recent": {"samples": []}},
                away={"recent": {"samples": []}},
            )
            try:
                enrich(cur, data, history, target)
                row["live"] = {s: data[s]["details"]["squad"]["live"] for s in ("home", "away")}
                row["displayed"] = {s: displayed_checks(lines) for s, lines in row["live"].items()}
                row["starter_sides"] = sum(
                    any(x.startswith("ESPN 首发") for x in lines) for lines in row["live"].values()
                )
                row["window"] = (
                    "closed"
                    if now >= start
                    else "open"
                    if start - now <= timedelta(minutes=90)
                    else "early"
                )
            except (psycopg2.Error, ValueError, KeyError, TypeError) as exc:
                row["error"] = type(exc).__name__
            yield row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day", type=date.fromisoformat)
    args = parser.parse_args()
    with closing(
        psycopg2.connect(
            os.getenv("DATABASE_URL") or "dbname=fqp",
            options="-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=500",
        )
    ) as db:
        db.autocommit = True
        with db.cursor() as c:
            for entry in audit(c, args.day, datetime.now(ZONE).replace(tzinfo=None)):
                print(json.dumps(entry, ensure_ascii=False), flush=True)

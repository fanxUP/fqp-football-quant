"""Register verified ESPN pre-match or completed entries without inferring lottery availability."""

import argparse
import json
from datetime import date, datetime
from pathlib import Path

import psycopg2
from psycopg2.extras import Json

from scripts.audit_live_squads import ZONE
from scripts.live_squads import ROOT, club_registry, event_pair


def bind(db, row, event, comp, apply, *, registry=None, allow_completed=False):
    instant = datetime.fromisoformat(event["date"])
    (game,) = event["competitions"]
    expected_state = "post" if allow_completed else "pre"
    status = event["status"]["type"]
    if (
        not instant.tzinfo
        or datetime.fromisoformat(game.get("date", event["date"])) != instant
        or game.get("status", event["status"])["type"]["state"] != expected_state
        or status["state"] != expected_state
        or (
            allow_completed
            and (
                status.get("name") != "STATUS_FULL_TIME"
                or status.get("completed") is not True
                or event["status"].get("period") != 2
                or game.get("status", event["status"]).get("period") != 2
                or game.get("status", event["status"])["type"].get("completed") is not True
            )
        )
    ):
        raise ValueError("conflicting schedule")
    start = instant.astimezone(ZONE)
    if (
        start.replace(tzinfo=None).isoformat() != row["kickoff"]
        or row.get("error")
        or row["home"] == row["away"]
    ):
        raise ValueError("invalid fixture")
    ids = [row["home"], row["away"]]
    proof = dict(
        method="espn_schedule", team_ids=ids, reference_kickoff=start.isoformat(), league_name=comp
    )
    with db, db.cursor() as c:
        c.execute("set local lock_timeout='500ms'")
        c.execute("select pg_advisory_xact_lock(hashtext(%s))", ("espn:" + str(event["id"]),))
        if event_pair(event, registry if registry is not None else club_registry(c)) != ids:
            raise ValueError("team")
        c.execute(
            "select fixture_id,evidence from football_fixture_source_links where source_name='espn' and id_system='event' and source_match_id=%s",
            (str(event["id"]),),
        )
        existing = c.fetchone()
        if existing:
            if existing[1] != proof or row["fixture_id"] not in (None, existing[0]):
                raise ValueError("stale binding")
            return "existing"
        c.execute(
            """select distinct fixture_id from football_fixture_source_links
        where evidence->'team_ids'=%s and (left(evidence->>'reference_kickoff',10)=any(%s))""",
            (Json(ids), [start.date().isoformat(), event["date"][:10]]),
        )
        hits = c.fetchall()
        fid = row["fixture_id"]
        if hits != ([(fid,)] if fid else []) or (
            not fid
            and comp not in ("eng.3", "eng.4")
            and not (allow_completed and row.get("source_schedule") == "titan007_cross")
        ):
            raise ValueError("identity conflict")
        if not apply:
            return "ready"
        if not fid:
            c.execute("insert into football_fixtures default values returning id")
            fid = c.fetchone()[0]
        c.execute(
            "insert into football_fixture_source_links(source_name,id_system,source_match_id,fixture_id,evidence) values('espn','event',%s,%s,%s)",
            (str(event["id"]), fid, Json(proof)),
        )
        return "linked"


if __name__ == "__main__":
    from collections import Counter
    from contextlib import closing

    parser = argparse.ArgumentParser()
    parser.add_argument("day", type=date.fromisoformat)
    parser.add_argument("audit", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    rows = {r["event"]: r for r in map(json.loads, args.audit.read_text().splitlines())}
    counts: Counter[str] = Counter()
    with closing(psycopg2.connect("dbname=fqp")) as db:
        for i, label in enumerate(("36", "37", "英甲", "英乙"), 1):
            comp = f"eng.{i}"
            board = json.loads((ROOT / f"live-{comp}-{args.day}.json").read_bytes())
            if board["leagues"][0]["slug"] != comp:
                raise ValueError(comp)
            for event in board["events"]:
                try:
                    row = rows[event["id"]]
                    if row["competition"] != label or event["date"][:10] != str(args.day):
                        raise ValueError("day/league")
                    counts[bind(db, row, event, comp, args.apply)] += 1
                except (KeyError, ValueError, psycopg2.Error) as exc:
                    print(str(event["id"]), type(exc).__name__)
                    counts["review"] += 1
    print(counts)

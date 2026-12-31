"""Audit historical AIrsenal intervals against same-game FPL rosters."""

import argparse
import csv
import json
import os
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg2

from scripts.bulk_stats import NAMES
from scripts.cross_details import DIR, games
from scripts.detail_evidence import identities, identity


def audit(conn):
    root = DIR / "bulk"
    links = identities()
    names = {**NAMES, "Spurs": "托特纳姆热刺", "Man Utd": "曼彻斯特联"}
    index = defaultdict(list)
    for g in games(conn).values():
        if g["timing_verified"] and g["source_competition_id"] == "36":
            index[g["kickoff"].date(), g["hg"], g["ag"]].append(g)
    played = defaultdict(set)
    with conn.cursor() as c:
        c.execute(
            "select fixture_id,payload from football_match_details where section='appearances'"
        )
        for fid, d in c:
            played[fid].update(identity(p["player_id"], links) for p in d["players"])
    roster = defaultdict(dict)
    appearances = defaultdict(list)
    clubs_by_id = {}
    for season in ["2024-25", "2025-26"]:
        year = season[2:4] + season[-2:]
        groups = defaultdict(list)
        with (root / season).open(encoding="utf-8-sig") as stream:
            for r in csv.DictReader(stream):
                groups[r["fixture"]].append(r)
        for rows in groups.values():
            r = rows[0]
            utc = datetime.fromisoformat(r["kickoff_time"])
            dt = utc.astimezone(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
            day = utc.astimezone(ZoneInfo("Europe/London")).date().isoformat()
            sides = {"True": "home", "False": "away"}
            clubs = {
                s: {names.get(x["team"]) for x in rows if x["was_home"] == k and x["starts"] == "1"}
                for k, s in sides.items()
            }
            found = [
                g
                for g in index[dt.date(), int(r["team_h_score"]), int(r["team_a_score"])]
                if abs(g["kickoff"] - dt) <= timedelta(minutes=30)
                and all(clubs[s] == {g[s + "_name"]} for s in sides.values())
            ]
            if len(found) != 1:
                continue
            g = found[0]
            for x in rows:
                code = links.get(f"fpl:{season}:{x['element']}")
                s = sides.get(x["was_home"])
                if (
                    not code
                    or not s
                    or names.get(x["team"]) != g[s + "_name"]
                    or x["position"] not in ("GK", "DEF", "MID", "FWD")
                ):
                    continue
                fid = g["fixture_id"]
                status = (
                    "missing_minutes"
                    if not played[fid]
                    else "played"
                    if "pl:" + code in played[fid] or int(x["minutes"]) or int(x["starts"])
                    else "linked"
                )
                clubs_by_id[fid, s] = g[s]
                if int(x["minutes"]) or int(x["starts"]):
                    appearances[year, code].append((date.fromisoformat(day), g[s]))
                entries = roster[year, code]
                item = (day, s, x["name"], status)
                if entries.get(fid, item) != item:
                    item = (day, s, x["name"], "conflict")
                entries[fid] = item
    with (root / "absence-candidates.csv").open() as stream:
        for r in csv.DictReader(stream):
            code = r["candidate_pl_code"]
            hits = []
            for fid, (day, s, name, status) in roster[r["season"], code].items():
                if r["from"] <= day <= r["until"]:
                    if status == "linked":
                        nearby = {
                            club
                            for dt, club in appearances[r["season"], code]
                            if abs((dt - date.fromisoformat(day)).days) <= 90
                        }
                        if nearby != {clubs_by_id[fid, s]}:
                            status = "tenure_pending"
                    hits.append(
                        (
                            status,
                            (
                                fid,
                                s,
                                code,
                                r["tm_id"],
                                name,
                                r["from"],
                                r["until"],
                                r["reason"],
                                r["details"],
                                r["season"],
                            ),
                        )
                    )
            yield r, hits


def run(conn, apply=False):
    counts = Counter()
    with conn.cursor() as cur, (DIR / "bulk/absence-audit.jsonl").open("w") as out:
        for r, hits in audit(conn):
            status = (
                "unmapped"
                if not r["candidate_pl_code"]
                else "no_game"
                if not hits
                else "linked"
                if any(k == "linked" for k, _ in hits)
                else "excluded"
            )
            counts[status] += 1
            print(json.dumps([r, hits], ensure_ascii=False), file=out)
            for k, v in hits:
                counts[v[7] + "_" + k] += 1
                if apply and k == "linked":
                    try:
                        cur.execute(
                            "insert into football_absence_links(fixture_id,side,pl_code,tm_id,player_name,since,until_date,reason,details,season) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing",
                            v,
                        )
                        counts["added"] += cur.rowcount
                    except psycopg2.Error as exc:
                        counts["error"] += 1
                        print(v[0], exc.pgcode)
    print(counts)
    if counts["error"]:
        raise RuntimeError("Check failed fixtures")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    conn = psycopg2.connect(
        os.getenv("DATABASE_URL") or "dbname=fqp",
        options="-c lock_timeout=500 -c statement_timeout=15000",
    )
    conn.autocommit = True
    run(conn, args.apply)

"""Season FPL archives. Only starters and participants, never infer unused bench."""

import argparse
import csv
import hashlib
import os
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg2
from psycopg2.extras import Json

from scripts.bulk_stats import NAMES
from scripts.cross_details import DIR, games


def players(rows, season):
    lineup = []
    minutes = []
    for r in rows:
        if r["position"] not in ("GK", "DEF", "MID", "FWD"):
            continue
        m = int(r["minutes"])
        start = int(r["starts"])
        if not (0 <= m <= 90 and start in (0, 1)):
            return
        if not (start or m):
            continue
        if r["was_home"] not in ("True", "False"):
            return
        side = "home" if r["was_home"] == "True" else "away"
        pid = f"fpl:{season}:{int(r['element'])}"
        lineup.append(
            dict(
                side=side,
                player_id=pid,
                player_name=r["name"],
                position=r["position"],
                starter=start,
                number=None,
            )
        )
        minutes.append(dict(side=side, player_id=pid, player_name=r["name"], minutes=m))
    if len({x["player_id"] for x in lineup}) != len(lineup):
        return
    valid_minutes = True
    for side in ("home", "away"):
        team = [p for p in lineup if p["side"] == side]
        if sum(p["starter"] for p in team) != 11 or len(team) > 17:
            return
        if (
            len(
                {
                    r["team"]
                    for r in rows
                    if r["was_home"] == str(side == "home")
                    and (int(r["starts"]) or int(r["minutes"]))
                    and r["position"] in ("GK", "DEF", "MID", "FWD")
                }
            )
            != 1
        ):
            return
        if sum(p["minutes"] for p in minutes if p["side"] == side) > 990:
            valid_minutes = False
    result = {"lineups": lineup}
    if valid_minutes:
        result["appearances"] = dict(method="fpl_reported", players=minutes)
    return result


def run(conn, apply, *, season=None, targets=None, covered=None):
    for path in sorted((DIR / "bulk").glob("20??-??")):
        if season and path.name != season:
            continue
        grouped = defaultdict(list)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        url = f"https://raw.githubusercontent.com/vaastav/Fantasy-Premier-League/master/data/{path.name}/gws/merged_gw.csv"
        with path.open(encoding="utf-8-sig") as stream:
            for r in csv.DictReader(stream):
                grouped[r["fixture"]].append(r)
        import_groups(conn, apply, path.name, grouped, url, sha, targets, covered)


def import_groups(conn, apply, season, grouped, url, sha, targets=None, covered=None):
    if targets is None:
        targets = games(conn)
    if covered is None:
        with conn.cursor() as cur:
            cur.execute(
                "select fixture_id,section from football_match_details where section in ('lineups','appearances')"
            )
            covered = set(cur.fetchall())
    index = {
        (g["kickoff"], g["home_name"], g["away_name"], g["hg"], g["ag"]): g["fixture_id"]
        for g in targets.values()
        if g["source_competition_id"] == "36" and g["timing_verified"]
    }
    names = {
        **NAMES,
        "Coventry City": "考文垂",
        "Hull City": "赫尔城",
        "Ipswich Town": "伊普斯维奇",
        "Man Utd": "曼彻斯特联",
        "Spurs": "托特纳姆热刺",
    }
    counts = Counter()
    for rows in grouped.values():
        try:
            # Collapse identical sporting records only. Conflicting duplicate IDs still fail.
            rows = list(
                {
                    tuple(
                        r[k]
                        for k in (
                            "fixture",
                            "kickoff_time",
                            "team_h_score",
                            "team_a_score",
                            "element",
                            "team",
                            "name",
                            "was_home",
                            "minutes",
                            "position",
                            "starts",
                        )
                    ): r
                    for r in rows
                }.values()
            )
            result = players(rows, season)
            if not result:
                counts["invalid"] += 1
                continue
            ((dt, h, a),) = {
                (r["kickoff_time"], int(r["team_h_score"]), int(r["team_a_score"])) for r in rows
            }
            dt = (
                datetime.fromisoformat(dt)
                .astimezone(ZoneInfo("Asia/Shanghai"))
                .replace(tzinfo=None)
            )
            home, away = [
                names[
                    next(
                        r["team"]
                        for r in rows
                        if r["was_home"] == side and int(r["starts"]) == 1 and r["position"] == "GK"
                    )
                ]
                for side in ("True", "False")
            ]
        except ValueError, KeyError, StopIteration, TypeError:
            counts["invalid"] += 1
            continue
        matches = [
            index[k]
            for offset in range(-30, 31)
            if (k := (dt + timedelta(minutes=offset), home, away, h, a)) in index
        ]
        fid = matches[0] if len(matches) == 1 else None
        if not fid:
            counts["unmatched"] += 1
            continue
        counts["matched"] += 1
        if apply:
            with conn.cursor() as cur:
                for section, payload in result.items():
                    if (fid, section) in covered:
                        continue
                    cur.execute(
                        """insert into football_match_details(fixture_id,section,payload,source_url,source_sha256)
  values(%s,%s,%s,%s,%s) on conflict do nothing""",
                        (fid, section, Json(payload), url, sha),
                    )
                    counts[section] += cur.rowcount
                    covered.add((fid, section))
    print(season, counts)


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

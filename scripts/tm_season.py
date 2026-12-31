"""Import downloaded davidcariboo/player-scores season CSVs, preserving existing sections."""

import argparse
import csv
import hashlib
import json
import os
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path

import psycopg2
from psycopg2.extras import Json

from scripts.cross_details import DIR, games
from scripts.player_registry import sync

ROOT = DIR / "bulk/tm"
CLUBS = json.loads(
    (Path(__file__).resolve().parents[1] / "configs/titan007/english_tm_clubs.json").read_text()
)
LEAGUES = {
    "36": ["GB1"],
    "英足总杯": ["FAC"],
    "欧冠杯": ["CL"],
    "欧罗巴杯": ["EL"],
    "欧协联": ["UCOL", "ECLQ"],
    "英社盾": ["GBCS"],
    "欧超杯": ["USC"],
}


def rows(name):
    with (ROOT / (name + ".csv")).open(encoding="utf-8-sig") as f:
        yield from csv.DictReader(f)


def fixtures(conn):
    ref = defaultdict(list)
    for g in games(conn).values():
        if not g["timing_verified"]:
            continue
        for league in LEAGUES.get(g["source_competition_id"], []):
            day = str((g["kickoff"] - timedelta(hours=8)).date())
            ref[
                league,
                day,
                CLUBS.get(g["home_name"]),
                CLUBS.get(g["away_name"]),
                str(g["hg"]),
                str(g["ag"]),
            ].append(g)
    matches = {}
    for r in rows("games"):
        k = tuple(
            r[x]
            for x in (
                "competition_id",
                "date",
                "home_club_id",
                "away_club_id",
                "home_club_goals",
                "away_club_goals",
            )
        )
        if len(ref[k]) == 1:
            matches[r["game_id"]] = (ref[k][0], r)
    counts = Counter(g["fixture_id"] for g, _ in matches.values())
    return {i: v for i, v in matches.items() if counts[v[0]["fixture_id"]] == 1}


def sections(game, xi, apps):
    teams = {game[s + "_club_id"]: s for s in ("home", "away")}
    roster = {}
    for r in xi:
        i = r["player_id"]
        if (
            not i.isdigit()
            or i in roster
            or r["club_id"] not in teams
            or r["type"] not in ("starting_lineup", "substitutes")
        ):
            return
        roster[i] = dict(
            player_id="tm:" + i,
            player_name=r["player_name"],
            side=teams[r["club_id"]],
            starter=int(r["type"] == "starting_lineup"),
            position=r["position"],
            number=r["number"],
        )
    starts = {i for i, p in roster.items() if p["starter"]}
    if Counter(roster[i]["side"] for i in starts) != {"home": 11, "away": 11}:
        return
    yield "lineups", list(roster.values())
    played = {}
    for r in apps:
        i = r["player_id"]
        if (
            i not in roster
            or i in played
            or teams.get(r["player_club_id"]) != roster[i]["side"]
            or not r["minutes_played"].isdigit()
        ):
            return
        m = int(r["minutes_played"])
        if m > 90:
            return
        played[i] = dict(**roster[i], minutes=m)
    if not starts <= played.keys():
        return
    for s in teams.values():
        total = sum(p["minutes"] for p in played.values() if p["side"] == s)
        if not 900 <= total <= 1000:
            return
    yield "appearances", dict(method="tm_reported", players=list(played.values()))


def run(db, apply):
    found = fixtures(db)
    with db.cursor() as c:
        c.execute(
            "select fixture_id from football_match_details where section in ('lineups','appearances') group by 1 having count(*)=2"
        )
        complete = {row[0] for row in c}
    found = {mid: pair for mid, pair in found.items() if pair[0]["fixture_id"] not in complete}
    if not found:
        return
    data = defaultdict(list)
    apps = defaultdict(list)
    for name, target in [("game_lineups", data), ("appearances", apps)]:
        for r in rows(name):
            if r["game_id"] in found:
                target[r["game_id"]].append(r)
    counts = Counter()
    with db.cursor() as c:
        c.execute(
            "select fixture_id,section from football_match_details where section in ('lineups','appearances')"
        )
        existing = set(c.fetchall())
        for i, (g, r) in found.items():
            fid = g["fixture_id"]
            counts[r["competition_id"]] += 1
            for k, v in sections(r, data[i], apps[i]):
                if (fid, k) in existing:
                    continue
                if k == "appearances" and (fid, "lineups") in existing:
                    c.execute(
                        "select payload from football_match_details where fixture_id=%s and section='lineups'",
                        (fid,),
                    )
                    if {p["player_id"] for p in c.fetchone()[0]} != {
                        p["player_id"] for p in v["players"]
                    } | {"tm:" + p["player_id"] for p in data[i]}:
                        continue
                counts[k] += 1
                if apply:
                    try:
                        c.execute(
                            """insert into football_match_details(fixture_id,section,payload,source_url,source_sha256)
                        values(%s,%s,%s,%s,%s) on conflict do nothing""",
                            (
                                fid,
                                k,
                                Json(v),
                                "https://www.kaggle.com/datasets/davidcariboo/player-scores#" + i,
                                hashlib.sha256(
                                    json.dumps([r, data[i], apps[i]], sort_keys=True).encode()
                                ).hexdigest(),
                            ),
                        )
                        counts["added_" + k] += c.rowcount
                    except psycopg2.Error as exc:
                        print(fid, k, exc.pgcode)
                        counts["errors"] += 1
    print(counts)
    if apply:
        sync(db)
    if counts["errors"]:
        raise RuntimeError("section insert failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    db = psycopg2.connect(
        os.getenv("DATABASE_URL") or "dbname=fqp",
        options="-c lock_timeout=500 -c statement_timeout=15000",
    )
    db.autocommit = True
    run(db, parser.parse_args().apply)

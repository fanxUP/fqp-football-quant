"""Refresh current English files and finished FPL rounds independently of Titan."""

import argparse
import csv
import fcntl
import hashlib
import json
import os
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime
from tempfile import NamedTemporaryFile

import httpx
import psycopg2

from scripts import bulk_players, bulk_stats, scoreboard_details
from scripts.cross_details import DIR
from scripts.fetch_english_seasons import sources

ROOT = DIR / "bulk"
API = "https://fantasy.premierleague.com/api/"
SEASON = "2026-27"


def save(path, data):
    if path.exists() and path.read_bytes() == data:
        return
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    os.replace(tmp.name, path)


def bootstrap(client, root):
    """Share one validated FPL observation across injury and season workers."""
    path = root / "live-fpl.json"

    def validate(raw):
        data = json.loads(raw)
        if (
            not data["events"][0]["deadline_time"].startswith(SEASON[:4])
            or len(data["teams"]) != 20
            or len(data["elements"]) < 400
        ):
            raise ValueError("season")

    with (root / ".bootstrap.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            stamp = path.stat().st_mtime
            if 0 <= time.time() - stamp < 1500:
                raw = path.read_bytes()
                validate(raw)
                return raw, datetime.fromtimestamp(stamp, UTC)
        except OSError, ValueError, IndexError, KeyError, TypeError, AttributeError:
            pass
        raw = client.get(API + "bootstrap-static/").raise_for_status().content
        validate(raw)
        save(path, raw)
        path.touch()
        return raw, datetime.fromtimestamp(path.stat().st_mtime, UTC)


def refresh_csv(path, data, fields):
    def parse(raw):
        reader = csv.DictReader(raw.decode("utf-8-sig").splitlines())
        if not fields.issubset(reader.fieldnames or []):
            raise ValueError("schema")
        keys = Counter()
        for r in reader:
            if None in r.values():
                raise ValueError("short row")
            if "Div" in r:
                if r["Div"] != path.name[-2:]:
                    raise ValueError("division")
                datetime.strptime(r["Date"] + " " + r["Time"], "%d/%m/%Y %H:%M")
                int(r["FTHG"])
                int(r["FTAG"])
                keys[r["HomeTeam"], r["AwayTeam"]] += 1
            else:
                keys[r["fixture"], r["element"]] += 1
        if not keys:
            raise ValueError("empty")
        return keys

    keys = parse(data)
    if path.exists() and not parse(path.read_bytes()).keys() <= keys.keys():
        raise ValueError("regression")
    save(path, data)


def round_rows(week, live, fixtures, bootstrap):
    clubs = {r["id"]: r["name"] for r in bootstrap["teams"]}
    people = {r["id"]: r for r in bootstrap["elements"]}
    games = {r["id"]: r for r in fixtures if r["event"] == week and r["finished"]}
    grouped = defaultdict(list)
    for item in live["elements"]:
        s = item["stats"]
        if not (s["minutes"] or s["starts"]):
            continue
        links = item["explain"]
        # A double gameweek is aggregated. Never distribute its minutes.
        if len(links) != 1 or links[0]["fixture"] not in games:
            continue
        f = games[links[0]["fixture"]]
        p = people[item["id"]]
        if p["team"] not in (f["team_h"], f["team_a"]):
            continue
        grouped[str(f["id"])].append(
            dict(
                fixture=str(f["id"]),
                kickoff_time=f["kickoff_time"],
                team_h_score=f["team_h_score"],
                team_a_score=f["team_a_score"],
                element=item["id"],
                team=clubs[p["team"]],
                name=p["first_name"] + " " + p["second_name"],
                was_home=str(p["team"] == f["team_h"]),
                minutes=s["minutes"],
                starts=s["starts"],
                position={1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}[p["element_type"]],
            )
        )
    return grouped


def needs_round(week, fixtures, missing_times):
    from scripts.odds_capture_policy import BUSINESS_TIMEZONE

    for row in fixtures:
        if row["event"] != week or not row["finished"] or not row.get("kickoff_time"):
            continue
        local = (
            datetime.fromisoformat(row["kickoff_time"])
            .astimezone(BUSINESS_TIMEZONE)
            .replace(tzinfo=None)
        )
        if any(abs((local - kickoff).total_seconds()) <= 1800 for kickoff in missing_times):
            return True
    return False


def update(conn, apply, fetch):
    errors = []

    def fail(key, e):
        errors.append([key, type(e).__name__])
        print(errors[-1])

    with httpx.Client(timeout=25, follow_redirects=True) as client:
        # Historical CSVs remain available to manual importers only.
        gaps = bulk_players.games(
            conn,
            required=("stats", "lineups", "appearances"),
            include_schedules=True,
        )
        current = {
            k: g
            for k, g in gaps.items()
            if isinstance(g.get("source_season"), str)
            and g["source_season"][:4] == SEASON[:4]
            and g["source_competition_id"] in ("36", "37", "英甲")
        }
        covered = set()
        if current:
            with conn.cursor() as cur:
                cur.execute(
                    """select fixture_id,section from football_match_details
                    where fixture_id=any(%s) and section in ('stats','lineups','appearances')""",
                    ([g["fixture_id"] for g in current.values()],),
                )
                covered = set(cur.fetchall())
        targets = {
            k: g
            for k, g in current.items()
            if g["source_competition_id"] == "36"
            and any(
                (g["fixture_id"], section) not in covered for section in ("lineups", "appearances")
            )
        }
        code = SEASON[2:4] + SEASON[-2:]
        divisions = {"36": "E0", "37": "E1", "英甲": "E2"}
        needed = {
            code + divisions[g["source_competition_id"]]
            for g in current.values()
            if (g["fixture_id"], "stats") not in covered
        }
        if fetch:
            for name, url, fields in sources():
                if name in needed or (name == SEASON and targets):
                    try:
                        refresh_csv(ROOT / name, client.get(url).raise_for_status().content, fields)
                    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
                        fail(name, e)
        if needed:
            bulk_stats.run(conn, apply, targets=current, files=needed)
        if targets:
            bulk_players.run(conn, apply, season=SEASON, targets=targets, covered=covered)

        def read(key, name, refresh):
            path = ROOT / name
            if fetch and (refresh or not path.exists()):
                if key == "bootstrap-static":
                    raw, observed = bootstrap(client, ROOT)
                    save(ROOT / observed.strftime("availability-%Y%m%dT%H%M%SZ.json"), raw)
                    save(path, raw)
                    return raw
                raw = client.get(API + key + "/").raise_for_status().content
                obj = json.loads(raw)
                if not obj:
                    raise ValueError("empty")
                if key == "fixtures" and (
                    len(obj) < 300 or not obj[0]["kickoff_time"].startswith(SEASON[:4])
                ):
                    raise ValueError("fixtures")
                if key.startswith("event/") and len(obj["elements"]) < 400:
                    raise ValueError("round")
                save(path, raw)
            return path.read_bytes()

        b = json.loads(read("bootstrap-static", "bootstrap-static.json", True))
        if not b["events"][0]["deadline_time"].startswith(SEASON[:4]):
            raise ValueError("season")
        f = json.loads(read("fixtures", "fixtures.json", True))
        weeks = [e["id"] for e in b["events"] if e["finished"] and e.get("data_checked")]
        missing_times = {
            g["kickoff"]
            for g in targets.values()
            if any(
                (g["fixture_id"], section) not in covered for section in ("lineups", "appearances")
            )
        }
        for w in weeks:
            if not missing_times or not needs_round(w, f, missing_times):
                continue
            try:
                key = f"event/{w}/live"
                raw = read(key, f"event_{w}_live.json", w in weeks[-2:])
                grouped = round_rows(w, json.loads(raw), f, b)
                bulk_players.import_groups(
                    conn,
                    apply,
                    SEASON,
                    grouped,
                    API + key + "/",
                    hashlib.sha256(raw).hexdigest(),
                    targets,
                    covered,
                )
            except (httpx.HTTPError, OSError, KeyError, TypeError, ValueError) as e:
                fail(w, e)
        if gaps:
            scoreboard_details.run(conn, apply, targets=gaps)
        if apply:
            save(
                ROOT / "last-update.json",
                json.dumps(
                    dict(
                        at=datetime.now(UTC).isoformat(),
                        weeks=weeks,
                        errors=errors,
                        status=Counter(p["status"] for p in b["elements"]),
                    )
                ).encode(),
            )
        return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / "update.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        conn = psycopg2.connect(
            os.getenv("DATABASE_URL") or "dbname=fqp",
            options="-c lock_timeout=500 -c statement_timeout=15000",
        )
        conn.autocommit = True
        try:
            if update(conn, args.apply, args.fetch):
                raise SystemExit(1)
        except Exception as exc:
            if args.apply:
                save(
                    ROOT / "last-update.json",
                    json.dumps(
                        dict(
                            at=datetime.now(UTC).isoformat(),
                            weeks=[],
                            errors=[["更新中断", type(exc).__name__]],
                            status={},
                        )
                    ).encode(),
                )
            raise

"""Stage historical player intervals. A name match is not proof of match absence."""

import argparse
import csv
import io
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date

import httpx

from scripts.detail_evidence import identities
from scripts.season_update import ROOT, save

SOURCE = "https://raw.githubusercontent.com/alan-turing-institute/AIrsenal/main/src/airsenal/data/"
PLAYERS = "https://raw.githubusercontent.com/vaastav/Fantasy-Premier-League/master/data/"


def normalize(name):
    return " ".join(
        "".join(
            c
            for c in unicodedata.normalize("NFKD", name.casefold())
            if not unicodedata.combining(c)
        ).split()
    )


def intervals(rows):
    seen = set()
    for r in rows:
        if r["reason"] not in ("injury", "suspension"):
            continue
        try:
            a, b = date.fromisoformat(r["from"]), date.fromisoformat(r["until"])
        except ValueError, TypeError:
            continue
        if a > b or not re.search("/spieler/[0-9]+$", r["url"]):
            continue
        key = (r["url"].split("/")[-1], a, b, r["reason"], r["details"])
        if key in seen:
            continue
        seen.add(key)
        yield key, r["player"]


def build(fetch):
    links = identities()
    candidates = []
    by_id = defaultdict(set)
    by_code = defaultdict(set)
    for season in ("2024-25", "2025-26"):
        year = season[2:4] + season[-2:]
        names = defaultdict(set)
        player_path = ROOT / (season + "-players.csv")
        path = ROOT / ("absences_" + year + ".csv")
        if fetch:
            for file, url, fields in [
                (
                    player_path,
                    PLAYERS + season + "/players_raw.csv",
                    {"first_name", "second_name", "id", "code"},
                ),
                (path, SOURCE + path.name, {"player", "from", "until", "url", "reason", "details"}),
            ]:
                data = httpx.get(url, timeout=20).raise_for_status().content
                rows = list(csv.DictReader(data.decode("utf-8-sig").splitlines()))
                if not rows or not fields <= rows[0].keys():
                    raise ValueError(file.name)
                save(file, data)
        with player_path.open(encoding="utf-8-sig") as stream:
            for p in csv.DictReader(stream):
                code = links.get("fpl:" + season + ":" + p["id"])
                if code and code == p["code"]:
                    names[normalize(p["first_name"] + " " + p["second_name"])].add(code)
        with path.open(encoding="utf-8-sig") as stream:
            for key, name in intervals(csv.DictReader(stream)):
                codes = names[normalize(name)]
                code = next(iter(codes)) if len(codes) == 1 and " " in normalize(name) else ""
                if code:
                    by_code[code].add(key[0])
                    by_id[key[0]].add(code)
                candidates.append((year, *key, code))
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["season", "tm_id", "from", "until", "reason", "details", "candidate_pl_code"])
    counts = Counter()
    for y, i, a, b, reason, details, code in candidates:
        if len(by_id[i]) != 1 or len(by_code[code]) != 1:
            code = ""
        writer.writerow([y, i, a, b, reason, details, code])
        counts[reason] += 1
        if code:
            counts["candidate"] += 1
    save(ROOT / "absence-candidates.csv", output.getvalue().encode())
    print(counts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true")
    build(parser.parse_args().fetch)

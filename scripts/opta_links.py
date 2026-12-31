"""Propose opta aliases by paired starting XIs; never infer by shirt alone."""

import csv
import os
import sys
from collections import defaultdict

import psycopg2

from scripts.absence_candidates import normalize
from scripts.opta_season import candidates, sections


def comparable(a, b):
    a = normalize(a).replace(".", "").split()
    b = normalize(b).replace(".", "").split()
    return bool(
        a
        and b
        and (a == b or (len(a) > 1 and len(b) > 1 and a[-1] == b[-1] and a[0][0] == b[0][0]))
    )


def propose(db):
    with db.cursor() as c:
        c.execute("select fixture_id,payload from football_match_details where section='lineups'")
        lineups = dict(c.fetchall())
        c.execute("select source_key,player_id from football_player_sources")
        known = dict(c.fetchall())
    evidence = defaultdict(set)
    shirt = set()
    for g, _, batch in candidates(db):
        xi = lineups.get(g["fixture_id"], [])
        if not xi or str(xi[0]["player_id"]).startswith("opta:"):
            continue
        for _, players in list(sections(batch))[:1]:
            for p in players:
                if not p["starter"]:
                    continue
                matches = [
                    r
                    for r in xi
                    if r["side"] == p["side"]
                    and r["starter"]
                    and r["player_id"] in known
                    and comparable(p["player_name"], r["player_name"])
                ]
                if len(matches) != 1:
                    continue
                r = matches[0]
                pair = (p["player_id"], r["player_id"])
                if r.get("number"):
                    if not p["number"] or str(int(p["number"])) != str(r["number"]):
                        continue
                    shirt.add(pair)
                evidence[pair].add(str(g["titan"]))
    choices = defaultdict(set)
    reverse = defaultdict(set)
    for k, r in evidence:
        choices[k].add(known[r])
        reverse[known[r]].add(k)
    result = {}
    for (k, r), ids in sorted(evidence.items(), key=lambda x: len(x[1]), reverse=True):
        if len(choices[k]) != 1 or len(reverse[known[r]]) != 1:
            continue
        if (k, r) in shirt or len(ids) >= 2:
            result.setdefault(
                k, (r, "shirt_name" if (k, r) in shirt else "repeated_name", " ".join(sorted(ids)))
            )
    return result


if __name__ == "__main__":
    db = psycopg2.connect(
        os.getenv("DATABASE_URL") or "dbname=fqp", options="-c default_transaction_read_only=on"
    )
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(["source_key", "anchor", "method", "matches"])
    for k, v in sorted(propose(db).items()):
        out.writerow([k, *v])

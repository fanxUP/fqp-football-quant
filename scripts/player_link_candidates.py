"""Print new unique source mappings for review without editing the mapping file."""

import collections
import os

import psycopg2

from scripts.absence_candidates import normalize
from scripts.cross_details import games
from scripts.detail_evidence import identities

if __name__ == "__main__":
    db = psycopg2.connect(
        os.getenv("DATABASE_URL") or "dbname=fqp", options="-c default_transaction_read_only=on"
    )
    gs = {g["fixture_id"]: g for g in games(db).values()}
    links = identities()
    seen = collections.defaultdict(set)
    codes = collections.defaultdict(set)
    evidence = {}
    names = collections.defaultdict(list)
    data = []
    with db.cursor() as cur:
        cur.execute("select fixture_id,payload from football_match_details where section='lineups'")
        for fid, players in cur:
            if fid not in gs or not gs[fid]["timing_verified"]:
                continue
            g = gs[fid]
            for p in players:
                i = p["player_id"]
                if not isinstance(i, str):
                    continue
                n = normalize(p["player_name"])
                if " " not in n:
                    continue
                key = (g[p["side"]], n)
                if i.startswith("fpl:") and i in links:
                    names[key].append((links[i], g["kickoff"], g["titan"]))
                if i.startswith("espn:"):
                    data.append((i, key, g))
    for i, key, g in data:
        for code, dt, mid in names[key]:
            if abs((g["kickoff"] - dt).total_seconds()) > 90 * 86400:
                continue
            seen[i].add(code)
            codes[code].add(i)
            evidence[i] = (g["titan"], mid)
    for i, v in links.items():
        if i.startswith("espn:"):
            codes[v].add(i)
    with db.cursor() as cur:
        cur.execute("select distinct tm_id,pl_code from football_absence_links order by 1")
        for k, v in cur:
            if "tm:" + k not in links:
                print("tm:" + k, v, "airsenal_fpl_roster_90d", sep=",")
    db.close()
    for i, v in sorted(seen.items()):
        if len(v) == 1 and i not in links:
            code = next(iter(v))
            if len(codes[code]) == 1:
                print(i, code, "club_name_90d_" + "_".join(evidence[i]), sep=",")

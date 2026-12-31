"""Link 2026 summer arrivals and injury notices to archived ESPN team rosters."""

import hashlib
import json
import os
import time
from collections import Counter, defaultdict
from contextlib import closing
from uuid import uuid4

import httpx
import psycopg2

from scripts.live_squads import ALIASES, API, CLUBS
from scripts.pl_window import PEERS, norm

# Reviewed labels only. Each must still resolve uniquely in the same club roster.
INJURY_NAMES = {
    ("tm:533912", "Josh Key"): "Joshua Key",
    ("tm:457341", "Derry Murkin"): "Derry John Murkin",
    ("tm:908779", "Will Dickson"): "William Dickson",
    ("tm:164915", "Lionel Mpasi-Nzau"): "Lionel Mpasi",
    ("tm:487333", "Paolo Gozzi"): "Paolo Gozzi Iweru",
}


# Reviewed Transfermarkt profiles. Require the same club, ESPN ID and birth date.
REVIEWED = {
    "tm:435228": ("239120", "1996-09-30"),
    "tm:706947": ("326234", "2003-04-15"),
    "tm:357628": ("271635", "1999-05-04"),
    "tm:93936": ("135422", "1989-11-25"),
    "tm:633111": ("355902", "2000-06-22"),
    "tm:126737": ("143643", "1993-05-20"),
    "tm:1109577": ("377777", "2007-04-18"),
    "tm:639733": ("347359", "2002-10-04"),
    "tm:1099726": ("362253", "2004-06-25"),
    "tm:649022": ("349838", "2002-06-18"),
    "tm:802560": ("332429", "2005-01-04"),
    "tm:612826": ("279282", "1998-10-06"),
    "tm:1340404": ("395774", "2007-10-02"),
    "tm:585951": ("283692", "2000-01-26"),
}


def roster_index(folder, clubs, year=2026):
    index = defaultdict(set)
    for file in folder.glob("[0-9]*.json"):
        name = CLUBS.get(file.stem)
        club = clubs.get(ALIASES.get(name, name))
        if not club:
            continue
        try:
            data = json.loads(file.read_bytes())
            if str(data["team"]["id"]) != file.stem or data["season"]["year"] != year:
                continue
            players = data["athletes"]
            if not isinstance(players, list):
                continue
        except ValueError, OSError, TypeError, KeyError:
            continue
        for p in players:
            if not isinstance(p, dict) or not str(p.get("id")).isdigit():
                continue
            index[club, str(p["id"]), (p.get("dateOfBirth") or "")[:10]].add("espn:" + str(p["id"]))
            for field in ("displayName", "fullName"):
                label = p.get(field, "")
                if isinstance(label, str) and len(label.split()) >= 2:
                    index[club, norm(label)].add("espn:" + str(p["id"]))
    return index


def link(db, folder, apply=False):
    counts = Counter()
    with db.cursor() as c:
        c.execute("select team_name_cn,min(id) from teams group by 1 having count(*)=1")
        clubs = dict(c.fetchall())
        index = roster_index(folder, clubs)
        previous = roster_index(folder.with_name(folder.name + "prior"), clubs, 2025)
        c.execute("select source_key,player_id from football_player_sources")
        known = dict(c.fetchall())
        history = defaultdict(set)
        c.execute("""select distinct team_id,player_name,player_id from football_player_games
        join football_player_sources using(source_key) where kickoff>='2025-08-01'""")
        for team, name, uid in c:
            history[team, norm(name)].add(uid)
        c.execute("""select distinct team_id,x->>'name',x->>'source_key' from football_live_squads
        cross join lateral jsonb_array_elements(payload)x where provider='tm' and observed_at>now()-interval '7 hours'""")
        todo = [(team, name, key, None) for team, name, key in c if key not in known]
        c.execute("""select season,club_id,direction,player_name,other_club from football_window_announcements
        left join football_window_players using(season,club_id,direction,player_name,other_club)
        where season='2026-summer' and player_id is null and direction in ('Loan In','Loan Out','Transfer In','Transfer Out','Player Released')""")
        for row in c:
            _, team, action, name, other = row
            peer = PEERS.get(other)
            dest = team if action.endswith(" In") else clubs.get(ALIASES.get(peer, peer))
            todo.append((dest, name, None, row))
        for team, name, key, row in todo:
            label = INJURY_NAMES.get((key, name), name)
            matches = set(index.get((team, norm(label)), set()))
            if key in REVIEWED:
                verified = index.get((team, *REVIEWED[key]), set())
                if not verified or matches - verified:
                    counts["ambiguous"] += 1
                    continue
                matches = verified
            if row and row[2].endswith(" In"):
                origin = PEERS.get(row[4])
                prior_team = clubs.get(ALIASES.get(origin, origin))
                matches.update(previous.get((prior_team, norm(name)), set()))
            if row and not row[2].endswith(" In"):
                matches.update(previous.get((row[1], norm(name)), set()))
                if not team:
                    team = row[1]
            if len(matches) != 1 or (len(name.split()) < 2 and key not in REVIEWED):
                continue
            source = next(iter(matches))
            ids = history[team, norm(name)] | {known[k] for k in (source, key) if k in known}
            ids.update(history[team, norm(label)])
            if row and row[1] != team:
                ids.update(history[row[1], norm(name)])
            if len(ids) > 1 or (
                ids
                and source not in known
                and any(k.startswith("espn:") and v in ids for k, v in known.items())
            ):
                counts["ambiguous"] += 1
                continue
            kind = "injury" if key else "window"
            if not apply:
                counts[kind] += 1
                continue
            try:
                with db:
                    uid = next(iter(ids), None)
                    if not uid:
                        uid = str(uuid4())
                        c.execute("insert into football_players(id) values(%s)", (uid,))
                    new = [k for k in (source, key) if k and k not in known]
                    for k in new:
                        c.execute(
                            "insert into football_player_sources values(%s,%s,%s)",
                            (k, uid, f"ESPN 2025/26-2026/27 roster {source}"),
                        )
                    if row:
                        c.execute("insert into football_window_players values %s", ((*row, uid),))
                known.update(dict.fromkeys(new, uid))
                counts[kind] += 1
            except psycopg2.Error:
                counts["errors"] += 1
    return counts


LEAGUES = {
    "eng.1": 20,
    "eng.2": 24,
    "eng.3": 24,
    "eng.4": 24,
    "esp.1": 20,
    "ita.1": 20,
    "ger.1": 18,
    "fra.1": 18,
}


def cache_roster(folder, team, raw):
    data = json.loads(raw)
    players = data["athletes"]
    ids = {str(x["id"]) for x in players}
    if (
        str(data["team"]["id"]) != team
        or data["season"]["year"] != 2026
        or len(ids) < 11
        or len(ids) != len(players)
        or not all(x.isdigit() for x in ids)
        or not all(
            isinstance(x.get("displayName"), str) and x["displayName"].strip() for x in players
        )
    ):
        raise ValueError("invalid roster")
    path = folder / (team + ".json")
    if path.exists():
        old = path.read_bytes()
        if old == raw:
            return False
        previous = json.loads(old)
        if previous.get("timestamp", "") > data["timestamp"]:
            raise ValueError("older snapshot")
        if previous["athletes"] == players:
            return False
        archive = folder / "history" / team
        archive.mkdir(parents=True, exist_ok=True)
        backup = archive / (hashlib.sha256(old).hexdigest() + ".json")
        if not backup.exists():
            backup.write_bytes(old)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(raw)
    tmp.replace(path)
    return True


def refresh(folder, client):
    folder.mkdir(parents=True, exist_ok=True)
    result = {"checked": 0, "changed": 0, "failed": []}
    for league, size in LEAGUES.items():
        base = API + league + "/teams"
        try:
            groups = client.get(base + "?limit=100&season=2026").raise_for_status().json()
            teams = {str(t["team"]["id"]) for t in groups["sports"][0]["leagues"][0]["teams"]}
            if len(teams) != size or not teams.issubset(CLUBS):
                raise ValueError("league membership")
        except httpx.HTTPError, KeyError, IndexError, ValueError, TypeError:
            result["failed"].append(league)
            continue
        for team in sorted(teams):
            time.sleep(0.75)
            try:
                raw = (
                    client.get(base + "/" + team + "/roster?season=2026").raise_for_status().content
                )
                result["changed"] += cache_roster(folder, team, raw)
                result["checked"] += 1
            except httpx.HTTPError, OSError, KeyError, ValueError, TypeError:
                result["failed"].append(league + "/" + team)
    return result


def daily(folder, apply):
    result = {}
    if apply:
        with httpx.Client(timeout=8) as client:
            result = refresh(folder, client)
    with closing(
        psycopg2.connect(
            os.getenv("DATABASE_URL") or "dbname=fqp",
            options="-c lock_timeout=500 -c statement_timeout=15000",
        )
    ) as db:
        result["linked"] = dict(link(db, folder, apply))
    return result


if __name__ == "__main__":
    import argparse

    from scripts.live_squads import ROOT

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with closing(
        psycopg2.connect(os.getenv("DATABASE_URL") or "dbname=fqp", options="-c lock_timeout=500")
    ) as db:
        result = link(db, ROOT / "rosters14", args.apply)
        print(result)
        if result["errors"]:
            raise SystemExit(1)

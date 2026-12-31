"""Attach reported minutes to estimated appearances without rewriting history."""

import hashlib
import json
from collections import Counter, defaultdict

import psycopg2
from psycopg2.extras import execute_values

from scripts import opta_season, scoreboard_details
from scripts.pl_window import norm
from scripts.tm_season import fixtures, rows, sections


def key(p):
    i = p["player_id"]
    return str(i) if isinstance(i, str) else f"titan:{i}"


def side_sheet(rows):
    sheet = {}
    for p in rows:
        number = str(p.get("number") or "").removesuffix(".0")
        if not number.isdigit() or not int(number) or int(number) in sheet:
            return {}
        sheet[int(number)] = (p["starter"], p["minutes"])
    if sum(x[0] for x in sheet.values()) != 11:
        return {}
    return sheet


# Reviewed localised labels on two incomplete Titan sheets. The source IDs
# are only paired within the named match, never propagated to other games.
MATCH_PAIRS = {
    # Palace v Rayo. Reviewed starters by shirt and substitutes by name,
    # side and minutes. The Titan substitute records have no shirt numbers.
    (6381, "5jhi4ghtxaooz8ucg6d63gh78"): {
        201044: "opta:4eezya3lwcwur6c8s6rl0rzvu",
        200300: "opta:31hruvmsmvb0f8cvr63le2kgk",
        152030: "opta:2ge9oa66xgsefhhpvuboua76x",
        179604: "opta:7k0r5crdh9blj3edt31zwy0dm",
        124221: "opta:u04ao1ldrjjesgqq52o7ghqt",
        171552: "opta:8onruhr4es313aq52xsl7nxlh",
        177833: "opta:c157xhi78x9cykn7xz816bjd",
        119251: "opta:8eh38t4oyyt728co362f6uqqd",
        171391: "opta:3ca7tqrdasmeop6ud9zot0wdl",
        165565: "opta:7ppmuz6ays7s0v3gk2x4ecb1l",
        174741: "opta:38dhmhce7deuqgqmc3p7nhai2",
        90563: "opta:533095rnz0k8mxqe6gzn0mfo5",
        161164: "opta:1ho7koiegfhsuevuum2meibu2",
        199359: "opta:amt4voyjzhnvr55t08hzlw50q",
        129216: "opta:9h6xf4ac4rpsjpummcdx26z9",
        166718: "opta:7vb4xrwk7sbgpxzgiwwbt4s89",
        231519: "opta:cdsidpd0i3ub2tvw47qt813x0",
        174835: "opta:1bdnkqbxm2u5ror7ipig5m73e",
        143371: "opta:2qauzcv74cd8uqfv2ibl52ymt",
        220466: "opta:73jvx4opw9wvawwpg0bnt8ay2",
    },
    (3232, "4362876"): {
        244124: 1011147,
        146790: 410425,
        78107: 91845,
        119357: 262980,
        138923: 316125,
        231504: 967319,
        201865: 747009,
    },
    (4181, "4626168"): {
        229192: 1012534,
        244528: 1060087,
        109622: 209212,
        224696: 973085,
        167741: 538977,
        48944: 240306,
        295886: 926309,
        166588: 435648,
        303545: 1049911,
        225599: 923831,
        158792: 339340,
    },
}


def correlate(old, lineup, reported, links, match=None):
    roster = {key(p): p for p in lineup}
    # A complete side can corroborate localised names for this match only.
    verified = set()
    for side in ("home", "away"):
        local = [p for p in old if p["side"] == side]
        if not all(key(p) in roster and roster[key(p)]["side"] == side for p in local):
            continue
        a = side_sheet([dict(roster[key(p)], minutes=p["minutes"]) for p in local])
        b = side_sheet([p for p in reported if p["side"] == side])
        if (
            a
            and a.keys() == b.keys()
            and all(a[n][0] == b[n][0] and abs(a[n][1] - b[n][1]) <= 2 for n in a)
        ):
            verified.add(side)
    pairs = []
    for p in old:
        k = key(p)
        if k not in links or k not in roster or roster[k]["side"] != p["side"]:
            continue
        candidates = []
        for x in reported:
            if x["side"] != p["side"] or x["starter"] != roster[k]["starter"]:
                continue
            tm = key(x)
            reviewed = MATCH_PAIRS.get(match, {}).get(p["player_id"])
            if isinstance(reviewed, int):
                reviewed = f"tm:{reviewed}"
            if reviewed and tm == reviewed and abs(x["minutes"] - p["minutes"]) <= 1:
                candidates.append((tm, x["minutes"], "reviewed_match_sheet"))
                continue
            if links[k] == links.get(tm):
                candidates.append((tm, x["minutes"], "identity"))
                continue
            number = str(roster[k].get("number") or "")
            if (
                p["side"] in verified
                and tm.startswith("opta:")
                and number == str(x["number"]).removesuffix(".0")
                and (
                    p["minutes"] == x["minutes"]
                    or 0 < min(p["minutes"], x["minutes"]) < 90
                    or (
                        k.startswith("espn:")
                        and not x["starter"]
                        and p["minutes"] == 0
                        and x["minutes"] == 1
                    )
                )
            ):
                candidates.append((tm, x["minutes"], "full_side_shirts"))
                continue
            name = norm(p.get("player_name") or roster[k].get("player_name") or "")
            other = norm(x.get("player_name") or "")
            if (
                number.isdigit()
                and number == str(x["number"]).removesuffix(".0")
                and len(name) >= 4
                and (
                    name == other
                    or (
                        len(name) >= 5
                        and norm((p.get("player_name") or roster[k]["player_name"]).split()[-1])
                        == norm(x["player_name"].split()[-1])
                        and len(
                            norm((p.get("player_name") or roster[k]["player_name"]).split()[-1])
                        )
                        >= 4
                        and name[0] == other[0]
                    )
                )
            ):
                candidates.append((tm, x["minutes"], "shirt_name"))
        if len(candidates) == 1:
            tm, m, reason = candidates[0]
            if abs(m - p["minutes"]) <= 5:
                pairs.append((k, tm, p["side"], m, reason))
    sources = Counter(x[0] for x in pairs)
    targets = Counter(x[1] for x in pairs)
    for pair in pairs:
        if sources[pair[0]] == targets[pair[1]] == 1:
            yield pair


def candidates(db, estimates, opta):
    if opta:
        for g, i, batch in opta_season.candidates(db):
            fid = g["fixture_id"]
            if fid in estimates:
                yield fid, i, dict(opta_season.sections(batch)).get("appearances"), batch
        return
    found = {
        i: (g["fixture_id"], r)
        for i, (g, r) in fixtures(db).items()
        if g["fixture_id"] in estimates
    }
    data = defaultdict(list)
    apps = defaultdict(list)
    for name, target in [("game_lineups", data), ("appearances", apps)]:
        for r in rows(name):
            if r["game_id"] in found:
                target[r["game_id"]].append(r)
    for i, (fid, r) in found.items():
        v = dict(sections(r, data[i], apps[i])).get("appearances")
        yield fid, i, v, [r, data[i], apps[i]]


def appearance_roster(game, players, lineup, url, digest):
    if (
        not url.startswith("https://site.api.espn.com/")
        or not players
        or key(players[0]) in {key(p) for p in lineup}
    ):
        return lineup
    mid = url.split("=")[-1]
    if not mid.isdigit():
        return lineup
    try:
        raw = (scoreboard_details.DIR / "bulk" / f"summary-{mid}.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            return lineup
        report = json.loads(raw)
        if str(report["header"]["id"]) != mid:
            return lineup
        g = scoreboard_details.provider_fixture(game)
        _, xi = next(scoreboard_details.sections(report, g))
        if g.get("reverse_sides"):
            for p in xi:
                p["side"] = "home" if p["side"] == "away" else "away"
        return xi
    except ValueError, KeyError, TypeError, StopIteration, OSError, IndexError:
        return lineup


def ingest(db, apply, opta=False):
    with db.cursor() as c:
        c.execute("""select a.fixture_id,a.payload,l.payload,a.source_url,a.source_sha256 from football_match_details a join football_match_details l using(fixture_id)
        where a.section='appearances' and a.payload->>'method'='estimated_regulation_90' and l.section='lineups'""")
        pending = c.fetchall()
        games = {g["fixture_id"]: g for g in opta_season.games(db).values() if g["timing_verified"]}
        estimates = {
            fid: (a["players"], appearance_roster(games[fid], a["players"], lineup, url, sha))
            for fid, a, lineup, url, sha in pending
            if fid in games
        }
        c.execute("select source_key,player_id from football_player_sources")
        links = dict(c.fetchall())
        namespaces = defaultdict(set)
        for source, uid in links.items():
            namespaces[uid, source.split(":")[0]].add(source)
        counts = Counter()
        for fid, i, v, raw in candidates(db, estimates, opta):
            if not v:
                continue
            old, lineup = estimates[fid]
            sha = hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()
            batch = [
                (fid, k, t, s, m, i, why, sha)
                for k, t, s, m, why in correlate(old, lineup, v["players"], links, (fid, str(i)))
                if (
                    why == "identity"
                    or (
                        namespaces[links[k], t.split(":")[0]] <= {t}
                        and namespaces[links.get(t), k.split(":")[0]] <= {k}
                    )
                )
            ]
            if not batch:
                continue
            counts["full" if len(batch) == len(old) == len(v["players"]) else "partial"] += 1
            counts["players"] += len(batch)
            if apply and batch:
                try:
                    with db:
                        execute_values(
                            c,
                            "insert into football_reported_minutes(fixture_id,source_key,provider_key,side,minutes,game_id,evidence,source_sha256) values %s on conflict do nothing",
                            batch,
                        )
                        counts["added"] += c.rowcount
                except psycopg2.Error:
                    counts["errors"] += 1
        print(counts, flush=True)
        if counts["errors"]:
            raise RuntimeError("minute import failed")
        return dict(counts)


def run(db, apply):
    return ingest(db, apply)


def opta_minutes(db, apply):
    return ingest(db, apply, True)

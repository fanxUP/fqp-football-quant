"""IND03 offline only. Compare one replacement at a time against fixed DYN1."""

import hashlib
import json
import subprocess
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from statistics import mean
from typing import Any

from scripts.fixture_events import fetch
from scripts.fixture_independent import (
    LEAGUES,
    ROOT,
    europe,
    france,
    interval,
    loss,
    prepare,
    rows,
    simulate,
)

OUT = ROOT.parent / "ind03"
SIDES = ("home", "away")


def events():
    path = OUT / "11.json"
    if not path.exists():
        path.write_bytes(
            subprocess.check_output(
                [
                    "curl",
                    "-fsSL",
                    "https://raw.githubusercontent.com/statsbomb/open-data/master/data/matches/11/27.json",
                ]
            )
        )
    matches = json.loads(path.read_bytes())
    if len(matches) != 380:
        raise ValueError("incomplete season")
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda m: fetch(m, OUT), matches))
    return france(OUT, path.name, "ES1")


def prior(games):
    # Previous season European goal difference residuals after team and venue effects.
    old = {r["fixture_id"]: r for r in json.loads((ROOT / "tm.json").read_bytes())["rows"]}
    if set(old).intersection(g["fixture_id"] for g in games) or max(
        r["date"] for r in old.values()
    ) >= min(g["start"].isoformat() for g in games):
        raise ValueError("overlap")
    levels = defaultdict(list)
    domestic = {}
    for g in sorted(
        (r for r in rows("games") if int(r["game_id"]) in old), key=lambda r: r["date"]
    ):
        r = old[int(g["game_id"])]
        clubs = [g[s + "_club_id"] for s in SIDES]
        if r["league"] in LEAGUES:
            for c in clubs:
                domestic[c] = r["league"]
        elif r["cross"] is not None:
            h, a = r["rates"]
            err = int(g["home_club_goals"]) - int(g["away_club_goals"]) - h + a
            for c, sign in zip(clubs, (1, -1), strict=True):
                levels[domestic[c]].append(sign * max(-3, min(3, err)))
    return {k: sum(v) / (len(v) + 12) / 6 for k, v in levels.items()}


def quality(records):
    # Shrink minutes per appearance and attacking production to neutral.
    if not records:
        return None
    mins = sum(m for m, _ in records)
    return (mins - 60 * len(records)) / (90 * (len(records) + 5)) + (
        sum(x for _, x in records) - 0.2 * mins / 90
    ) / (mins / 90 + 10)


def roles(games, sheets, details):
    levels = prior(games)
    apps = sorted(
        (r["date"], r["player_id"], int(r["minutes_played"]), int(r["goals"]) + int(r["assists"]))
        for r in rows("appearances")
        if "2022-07" <= r["date"] <= "2024-07"
        and r["competition_id"] in LEAGUES | {"CL", "EL", "UCOL"}
        and r["minutes_played"]
    )
    records = defaultdict(lambda: deque(maxlen=20))
    history = defaultdict(lambda: deque(maxlen=8))
    domestic = {}
    i = 0
    for g in games:
        t = g["start"]
        while i < len(apps) and apps[i][0] < t.date().isoformat():
            _, p, m, x = apps[i]
            records[p].append((m, x))
            i += 1
        fid = g["fixture_id"]
        if g["league"] in LEAGUES:
            for s in SIDES:
                domestic[g[s]] = g["league"]
        ds = [domestic.get(g[s]) for s in SIDES]
        if ds[0] != ds[1] and all(d in levels for d in ds):
            g["prior"] = max(-0.2, min(0.2, levels[ds[0]] - levels[ds[1]]))
        effects = []
        for side in SIDES:
            c = g[side]
            xi = sheets.get((fid, side), ({},))[0]
            bench = details["bench"][fid, c] - set(xi)
            past = history[c]
            if xi and len(past) >= 3:
                changes = [0.0, 0.0, None]
                # Match new starters to displaced regulars at the same position.
                for pos in sorted(set(xi.values()) - {None}):
                    freq = defaultdict(int)
                    for prev, _ in past:
                        for p, u in prev.items():
                            if u == pos:
                                freq[p] += 1
                    unit = {p for p, u in xi.items() if u == pos}
                    regular = set(sorted(freq, key=lambda p: (-freq[p], p))[: len(unit)])
                    for p, q in zip(sorted(unit - regular), sorted(regular - unit), strict=False):
                        a, b = quality(records[p]), quality(records[q])
                        if a is None or b is None:
                            continue
                        moved = any(0 < (t - d).days <= 90 for d in details["moves"][p, c])
                        changes[int(moved)] += (a - b) / 11

                def depth(players):
                    vals = [quality(records[p]) for p in sorted(players) if records[p]]
                    return mean(sorted(vals)[-5:]) if len(vals) >= 5 else None

                now = depth(bench)
                prev = [v for _, b in past if (v := depth(b)) is not None]
                if now is not None and prev:
                    changes[2] = (now - mean(prev)) * 3 / 11
                effects.append(changes)
            if xi:
                past.append((xi, bench))
        if len(effects) == 2:
            for k, a, b in zip(("xi", "move", "bench"), *effects, strict=True):
                if a is not None and b is not None:
                    g[k] = a - b


def compare(games, stats, sheets, xg, details=None):
    prepare(games, stats, sheets)
    if details is not None:
        roles(games, sheets, details)

    def replay(group, **kwargs):
        return list(simulate(group, stats, divisions_set=LEAGUES, **kwargs))

    base = replay(games)
    variants = {"conditional": replay(games, draw=False)}
    if xg:
        variants["xg"] = replay(games, xg=xg)
    else:
        variants["no_moves"] = replay([dict(g, arrivals=[0, 0]) for g in games])
        for k in ("prior", "xi", "bench", "move"):
            group = [dict(g, lineup=(g.get("lineup") or 0) + g.get(k, 0)) for g in games]
            if k == "move":
                for g in group:
                    g["arrivals"] = [0, 0]
            variants[k] = replay(group)
    for i, (g, r) in enumerate(zip(games, base, strict=True)):
        r["effects"] = {k: g[k] for k in ("prior", "xi", "bench", "move") if k in g}
        for k, b in variants.items():
            assert r["fixture_id"] == b[i]["fixture_id"]
            r[k] = b[i]["dyn1"]
        h, a = r["rates"]
        if abs(h - a) <= 0.5 and h + a <= 2.5:
            r["conditional"] = r["dyn1"]
    return base, ["lean1", "ad1", "dyn1", *variants]


def report(name, result):
    batch, keys = result
    data = json.dumps(batch, sort_keys=True, allow_nan=False).encode()
    locks = {
        "tm": "a0486dc5885cc132c19e7773f2d462656e29c192a0669e711736a9dd03f29e2e",
        "es": "ebfa77297c8fec563966d262a72e2c94088725b2b28ee87a6a5eaf3fcb4d5b1f",
    }
    if hashlib.sha256(data).hexdigest() != locks[name]:
        raise ValueError("frozen IND03 drift")
    path = OUT / (name + ".json")
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError("drift")
    else:
        with path.open("xb") as f:
            f.write(data)
    print(name, len(batch), hashlib.sha256(data).hexdigest())
    for k in keys:
        print(
            k,
            round(mean(loss(r[k], r["actual"]) for r in batch), 6),
            round(mean((r[k]["1"] - (r["actual"] == "1")) ** 2 for r in batch), 6),
            [round(x, 6) for x in interval(batch, k)],
        )
        direct = [r for r in batch if r["effects"].get(k)]
        if direct:
            print("direct", len(direct), [round(x, 6) for x in interval(direct, k)])
    if name == "tm":
        print("EU", sum(r["league"] not in LEAGUES for r in batch))
        print("move vs removal", interval([dict(r, dyn1=r["no_moves"]) for r in batch], "move"))


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True, parents=True)
    details: dict[str, Any] = {"bench": defaultdict(set)}
    games, stats, sheets, xg = europe(2023, details)
    report("tm", compare(games, stats, sheets, xg, details))
    report("es", compare(*events()))

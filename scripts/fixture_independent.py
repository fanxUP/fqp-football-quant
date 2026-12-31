"""Independent offline matched ablations. StatsBomb Open Data and player-scores."""

import hashlib
import json
from collections import defaultdict
from datetime import datetime
from random import Random
from statistics import mean

from scripts.fixture_dynamic import (
    corrected,
    derive_1x2,
    forecast,
    lean,
    loss,
    replay,
    simulate,
    summary,
    walk,
)
from scripts.fixture_events import ROOT
from scripts.tm_season import rows

LEAGUES = set("GB1 FR1 L1 IT1 ES1 NL1 PO1 BE1 TR1 SC1 DK1 GR1 UKR1".split())


def fixture(fid, t, h, a, league, x, y):
    return dict(
        fixture_id=fid,
        start=t,
        kickoff=t,
        home=h,
        away=a,
        neutral=False,
        league=league,
        hg=x,
        ag=y,
        score=[x, y],
        actual="3" if x > y else "0" if x < y else "1",
    )


def france(root=ROOT, file="7.json", league="FR1"):
    games = []
    stats = {}
    sheets = {}
    xg = {}
    for m in json.loads((root / file).read_bytes()):
        fid = m["match_id"]
        t = datetime.fromisoformat(m["match_date"] + "T" + m["kick_off"])
        games.append(
            fixture(
                fid,
                t,
                m["home_team"]["home_team_id"],
                m["away_team"]["away_team_id"],
                league,
                m["home_score"],
                m["away_score"],
            )
        )
        data = json.loads((root / f"{fid}.events").read_bytes())["sides"]
        stats[fid] = [(d["shots"], d["on"]) for d in data]
        xg[fid] = [d["xg"] for d in data]
        for side, d in zip(("home", "away"), data, strict=True):
            xi = {
                p: "门将" if i == 1 else "后卫" if i <= 8 else "中场" if i <= 20 else "前锋"
                for p, i in d["xi"].items()
            }
            sheets[fid, side] = (xi, set(xi))
    return games, stats, sheets, xg


def europe(year=2022, details=None):
    games = {}
    for r in rows("games"):
        c = r["competition_id"]
        if r["season"] == str(year) and (
            c in LEAGUES or (c in {"CL", "EL", "UCOL"} and r["round"].startswith("Group "))
        ):
            fid = int(r["game_id"])
            games[fid] = fixture(
                fid,
                datetime.fromisoformat(r["date"]),
                r["home_club_id"],
                r["away_club_id"],
                c,
                int(r["home_club_goals"]),
                int(r["away_club_goals"]),
            )
    moves = defaultdict(list)
    for r in rows("transfers"):
        if (
            r["transfer_date"][:4] in (str(year), str(year + 1))
            and r["from_club_id"] != r["to_club_id"]
        ):
            moves[r["player_id"], r["to_club_id"]].append(
                datetime.fromisoformat(r["transfer_date"])
            )
    if details is not None:
        details["moves"] = moves
    starters = defaultdict(dict)
    for r in rows("game_lineups"):
        if details is not None and r["type"] == "substitutes" and int(r["game_id"]) in games:
            details["bench"][int(r["game_id"]), r["club_id"]].add(r["player_id"])
        if r["type"] == "starting_lineup" and int(r["game_id"]) in games:
            pos = r["position"]
            unit = (
                "门将"
                if pos == "Goalkeeper"
                else "后卫"
                if "Back" in pos
                else "中场"
                if "Midfield" in pos
                else "前锋"
                if "Forward" in pos or "Wing" in pos or pos == "Striker"
                else None
            )
            starters[int(r["game_id"]), r["club_id"]][r["player_id"]] = unit
    sheets = {}
    for fid, g in games.items():
        counts = []
        for side in ("home", "away"):
            team = g[side]
            xi = starters[fid, team]
            if len(xi) == 11:
                sheets[fid, side] = (xi, set(xi))
                counts.append(
                    sum(any(0 < (g["start"] - d).days <= 90 for d in moves[p, team]) for p in xi)
                )
        if len(counts) == 2:
            g["arrivals"] = counts
    return list(games.values()), {}, sheets, {}


def prepare(games, stats, sheets):
    games.sort(key=lambda g: (g["start"], g["fixture_id"]))
    results = {g["fixture_id"]: g for g in reversed(games)}
    if len(results) != len(games) or len(
        {(g["start"], g[s]) for g in games for s in ("home", "away")}
    ) != 2 * len(games):
        raise ValueError("duplicate")
    shots, attempts = {}, {}
    for fid, pair in stats.items():
        for side, sign in [("home", 1), ("away", -1)]:
            for i, d in enumerate((attempts, shots)):
                d[fid, side] = sign * (pair[0][i] - pair[1][i])
    batch = [
        dict(original=forecast(g, results, g["start"]), review=dict(actual=g["actual"]))
        for g in games
    ]
    for row in replay(batch, results, (sheets, shots, {}, set(), {}, {}, attempts)):
        b = row["original"]
        g = results[b["fixture_id"]]
        g["lean1"] = lean(b, row["candidate"])["probabilities"]
        g["lineup"] = row["candidate"]["changes"].get("lineup")
    for g, (rates, rho, _) in walk(games):
        g["ad1"] = derive_1x2(corrected(*rates, rho))


def delta(batch, k):
    def diff(r):
        return loss(r["dyn1"], r["actual"]) - loss(r[k], r["actual"])

    return dict(
        n=len(batch),
        changed=sum(r["dyn1"] != r[k] for r in batch),
        gain=mean(map(diff, batch)),
        draw_gain=mean(
            (r["dyn1"]["1"] - (r["actual"] == "1")) ** 2 - (r[k]["1"] - (r["actual"] == "1")) ** 2
            for r in batch
        ),
    )


def run(games, stats, sheets, xg):
    prepare(games, stats, sheets)
    base = list(simulate(games, stats, divisions_set=LEAGUES))
    variants = {
        "no_draw": dict(draw=False),
        "no_xi": {},
        "no_moves": {},
        "no_cross": dict(divisions_set=set()),
    }
    if xg:
        variants.update(xg=dict(xg=xg), score_only={})
    for k, kw in variants.items():
        group = games
        if k == "no_xi":
            group = [dict(g, lineup=None) for g in games]
        if k == "no_moves":
            group = [dict(g, arrivals=[0, 0]) for g in games]
        for r, v in zip(
            base,
            simulate(
                group, {} if k == "score_only" else stats, **dict({"divisions_set": LEAGUES}, **kw)
            ),
            strict=True,
        ):
            assert r["fixture_id"] == v["fixture_id"]
            r[k] = v["dyn1"]
    groups = {
        "all": base,
        "xi": [r for r in base if r["lineup"]],
        "moves": [r for r in base if any(r["arrivals"])],
        "cross": [r for r in base if r["cross"]],
    }
    return dict(
        input_hash=hashlib.sha256(repr((games, stats, xg)).encode()).hexdigest(),
        sheets=len(sheets),
        complete=sum("arrivals" in g for g in games),
        metrics=summary(base),
        groups={n: {k: delta(b, k) for k in variants} for n, b in groups.items() if b},
        rows=base,
    )


# Hash every paired probability, including controls, before reporting.
LOCK = {
    "tm": "85f9befd7b209cda6caedf917da55f0efcca4b316eabe9d2eb40cf7801adcad8",
    "sb": "151e266eacae675c25ad463a51e93f69139dd60c0e5c7a2096135d49ec77f420",
}


def interval(batch, key):
    """Variant minus DYN1 Brier. Resample whole calendar weeks as a sensitivity check."""
    weeks = defaultdict(list)
    for r in batch:
        weeks[datetime.fromisoformat(r["date"]).isocalendar()[:2]].append(
            loss(r[key], r["actual"]) - loss(r["dyn1"], r["actual"])
        )
    blocks = [(sum(v), len(v)) for v in weeks.values()]
    rng = Random(55)
    draws = []
    for _ in range(3000):
        sums, counts = zip(*rng.choices(blocks, k=len(blocks)), strict=True)
        draws.append(sum(sums) / sum(counts))
    draws.sort()
    return [len(blocks), mean(v for block in weeks.values() for v in block), draws[75], draws[-76]]


if __name__ == "__main__":
    for label, source in [("tm", europe), ("sb", france)]:
        result = run(*source())
        batch = result["rows"]
        if hashlib.sha256(json.dumps(batch, sort_keys=True).encode()).hexdigest() != LOCK[label]:
            raise ValueError(f"frozen comparison drift: {label}")
        path = ROOT / (label + ".json")
        if path.exists():
            if json.loads(path.read_bytes())["rows"] != batch:
                raise ValueError("saved rows differ")
        else:
            with path.open("x") as f:
                json.dump(result, f, allow_nan=False)
        for key in result["groups"]["all"]:
            if result["groups"]["all"][key]["changed"]:
                print(label, key, interval(batch, key))
        if label == "tm":
            print("direct cross", interval([r for r in batch if r["cross"]], "no_cross"))

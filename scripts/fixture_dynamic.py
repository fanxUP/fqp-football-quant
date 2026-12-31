"""DYN1 offline only. Frozen development cohort and disjoint English League Two."""

import csv
import hashlib
import heapq
import json
import math
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

import psycopg2

from scripts.fixture_attack import Attack, corrected, walk
from scripts.fixture_context import loss
from scripts.fixture_forecast import ZONE, forecast, history
from scripts.fixture_metrics import lean, metrics
from scripts.fixture_squad import load, replay
from scripts.poisson_model import derive_1x2

ROOT = Path("data/analysis/stage5")
DIVISIONS = {"英超", "英冠", "英甲", "英乙"}
MODELS = ("lean1", "ad1", "dyn1")


def external(path):
    if (
        hashlib.sha256(path.read_bytes()).hexdigest()
        != "eff4fa15cb18857091d1f0666d0b8a6c61eda7a8374feef8f2d8a38244e0e45d"
    ):
        raise ValueError("changed holdout")
    games = {}
    stats = {}
    shots = {}
    attempts = {}
    pairs = set()
    with path.open(encoding="utf-8-sig") as stream:
        for r in csv.DictReader(stream):
            t = (
                datetime.strptime(r["Date"] + " " + r["Time"], "%d/%m/%Y %H:%M")
                .replace(tzinfo=ZoneInfo("Europe/London"))
                .astimezone(ZONE)
                .replace(tzinfo=None)
            )
            h, a = r["HomeTeam"], r["AwayTeam"]
            fid = -(len(games) + 1)
            if r["Div"] != "E3" or h == a or (h, a) in pairs:
                raise ValueError(fid)
            pairs.add((h, a))
            score = [int(r[k]) for k in ("FTHG", "FTAG")]
            games[fid] = dict(
                fixture_id=fid,
                home=h,
                away=a,
                kickoff=t,
                start=t,
                league="英乙",
                score=score,
                hg=score[0],
                ag=score[1],
                neutral=False,
            )
            stats[fid] = [(int(r[s + "S"]), int(r[s + "ST"])) for s in "HA"]
            for side, sign in zip(("home", "away"), (1, -1), strict=True):
                for i, d in enumerate((attempts, shots)):
                    d[fid, side] = sign * (stats[fid][0][i] - stats[fid][1][i])
    if len(games) != 552 or len({h for h, a in pairs}) != 24:
        raise ValueError("incomplete division")
    ordered = sorted(games.values(), key=lambda g: g["start"])
    results = {g["fixture_id"]: g for g in reversed(ordered)}
    rows = []
    for g in ordered:
        g["actual"] = "3" if g["hg"] > g["ag"] else "0" if g["hg"] < g["ag"] else "1"
        rows.append(
            dict(original=forecast(g, results, g["start"]), review=dict(actual=g["actual"]))
        )
    for row in replay(rows, games, ({}, shots, {}, set(), {}, {}, attempts)):
        b = row["original"]
        games[b["fixture_id"]]["lean1"] = lean(b, row["candidate"])["probabilities"]
    for g, (rates, rho, _) in walk(ordered):
        g["ad1"] = derive_1x2(corrected(*rates, rho))
    return ordered, stats


def development(cur):
    db = history(cur)
    sheets = load(cur)[0]
    clubs = json.loads(Path("configs/titan007/english_tm_clubs.json").read_text())
    cur.execute("""select distinct s.player_id,t.to_id,t.moved_on from football_player_transfers t
    join football_player_sources s using(source_key)""")
    moves = defaultdict(list)
    for pid, club, day in cur:
        moves["player:" + str(pid), str(club)].append(day)
    cur.execute("select fixture_id,payload from football_match_details where section='stats'")
    stats = {}
    for fid, payload in cur:
        try:
            stats[fid] = [
                (float(payload["射门"][s]), float(payload["射正"][s])) for s in ("home", "away")
            ]
        except KeyError, TypeError, ValueError:
            continue
    games = []
    with (ROOT / "squad-01.jsonl").open() as stream:
        snapshot = {r["original"]["fixture_id"]: r for r in map(json.loads, stream)}
        for ref in json.loads((ROOT / "ad-01.json").read_text())["rows"]:
            fid = ref["fixture_id"]
            f = db[fid]
            row = snapshot.pop(fid)
            b = row["original"]
            if (
                fid != b["fixture_id"]
                or f["kickoff"].isoformat() != ref["kickoff"]
                or [f["hg"], f["ag"]] != ref["score"]
                or any(b[s] != f[s] for s in ("home", "away"))
                or lean(b, row["candidate"])["probabilities"] != ref["lean1"]["p"]
            ):
                raise ValueError(
                    (
                        fid,
                        b["fixture_id"],
                        ref["kickoff"],
                        f["kickoff"],
                        lean(b, row["candidate"])["probabilities"],
                        ref["lean1"]["p"],
                    )
                )
            arrivals = []
            for s in ("home", "away"):
                xi = sheets.get((fid, s), ({},))[0]
                club = clubs.get(f[s + "_name"])
                arrivals.append(
                    sum(
                        any(0 < (f["kickoff"].date() - d).days <= 90 for d in moves[p, club])
                        for p in xi
                    )
                )
            games.append(
                dict(
                    f,
                    league=ref["league"],
                    neutral=ref["neutral"],
                    score=ref["score"],
                    actual=ref["actual"],
                    arrivals=arrivals,
                    lineup=row["candidate"]["changes"].get("lineup"),
                    lean1=ref["lean1"]["p"],
                    ad1=ref["ad1"]["p"],
                    rates=ref["rates"],
                )
            )
    if snapshot:
        raise ValueError("unmatched snapshots")
    return games, stats


def signal(score, stats):
    if not stats or not all(0 <= on <= total <= 80 for total, on in stats):
        return score
    return [
        0.6 * g + 0.4 * (0.035 * total + 0.2 * on)
        for g, (total, on) in zip(score, stats, strict=True)
    ]


def simulate(games, stats, *, divisions_set=DIVISIONS, xg=None, draw=True):
    model = Attack()
    divisions = {}
    queue = []
    for g in sorted(games, key=lambda f: (f["kickoff"], f["fixture_id"])):
        t = g["kickoff"]
        while queue and queue[0][0] < t:
            when, key, f, pred, cross = heapq.heappop(queue)
            y = signal(f["score"], stats.get(key))
            if xg and key in xg:
                y = [0.6 * g + 0.4 * q for g, q in zip(f["score"], xg[key], strict=True)]
            dc = Attack()
            dc.observe(when, f["league"], f["score"], pred)
            model.observe(when, f["league"], y, pred)
            model.dc[f["league"]] = dc.dc[f["league"]]
            if f["league"] in divisions_set:
                for s in ("home", "away"):
                    divisions[f[s]] = (f["league"], when)
            if cross:
                residual = (y[0] - y[1]) - (pred[0][0] - pred[0][1])
                for div, sign in zip(cross, (1, -1), strict=True):
                    k = ("level", div)
                    model.ratings[k] = (
                        model.value(k, when) + sign * 0.01 * max(-3, min(3, residual)),
                        when,
                    )
        rates, rho, keys = model.predict(g)
        divs = [divisions.get(g[s]) for s in ("home", "away")]
        cross = None
        edge = 0
        if (
            g["league"] not in divisions_set
            and all(d and (t - d[1]).days < 120 for d in divs)
            and divs[0][0] != divs[1][0]
        ):
            cross = [d[0] for d in divs]
            edge = max(
                -0.25,
                min(
                    0.25, model.value(("level", cross[0]), t) - model.value(("level", cross[1]), t)
                ),
            )
        changes = g.get("arrivals", [0, 0])
        for i, sign in enumerate((1, -1)):
            # Shrink stale team estimates toward league average with new arrivals.
            stale = sum(
                model.value(k, t) * min(0.4, changes[i if k[0] == "attack" else 1 - i] / 11)
                for k in keys[i]
                if k[0] in ("attack", "concede")
            )
            rates[i] *= math.exp(sign * (edge + (g.get("lineup") or 0)) - stale)
            rates[i] = max(0.25, min(3.5, rates[i]))
        h, a = rates
        risk = max(-0.18, min(0.07, rho - 0.05 * math.exp(-abs(h - a))))
        p = derive_1x2(corrected(h, a, risk if draw else rho))
        yield dict(
            fixture_id=g["fixture_id"],
            date=t.isoformat(),
            league=g["league"],
            actual=g["actual"],
            lean1=g["lean1"],
            ad1=g["ad1"],
            dyn1=p,
            rates=rates,
            cross=edge if cross else None,
            arrivals=changes,
            lineup=g.get("lineup"),
        )
        heapq.heappush(
            queue,
            (
                max(g["start"], t) + timedelta(hours=3),
                g["fixture_id"],
                g,
                (rates, rho, keys),
                cross,
            ),
        )


def summary(rows):
    result = {}
    for name in MODELS:
        pairs = [(r[name], r["actual"]) for r in rows]
        top = sorted(pairs, key=lambda x: -x[0]["1"])[: math.ceil(len(rows) / 5)]
        result[name] = dict(
            **metrics(pairs),
            draw_top=mean(y == "1" for _, y in top),
            draw_brier=mean((p["1"] - (y == "1")) ** 2 for p, y in pairs),
        )
    return result


def diagnose(rows):
    groups = defaultdict(list)
    for r in rows:
        period = "2026" if r["date"][:4] == "2026" else "prior"
        for label in ("all", r["league"], r["actual"], r["date"][:7]):
            groups[period + "/" + label].append(r)
    return {
        k: dict(
            n=len(batch),
            gap=mean(loss(r["ad1"], r["actual"]) - loss(r["lean1"], r["actual"]) for r in batch),
            **{m: mean(loss(r[m], r["actual"]) for r in batch) for m in MODELS},
        )
        for k, batch in groups.items()
    }


if __name__ == "__main__":
    root = ROOT / "dyn01"
    with (
        closing(
            psycopg2.connect(
                "dbname=fqp",
                options="-c default_transaction_read_only=on -c statement_timeout=15000 -c lock_timeout=500",
            )
        ) as db,
        db.cursor() as cur,
    ):
        db.set_session(isolation_level="REPEATABLE READ", readonly=True)
        games, stats = development(cur)
    if any(f["league"] == "英乙" for f in games):
        raise ValueError("overlap")
    dev = list(simulate(games, stats))
    independent = list(simulate(*external(root / "E3.csv")))
    report = dict(
        diagnosis=diagnose(dev),
        development=summary(dev),
        holdout=summary(independent),
        rows=dev,
        external=independent,
    )
    with (root / "report.json").open("x") as out:
        json.dump(report, out, ensure_ascii=False, allow_nan=False)

"""AD1 frozen online attack/defence experiment. No production writes."""

import argparse
import heapq
import json
import math
from collections import defaultdict
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from statistics import mean

import psycopg2

from scripts.fixture_forecast import history
from scripts.fixture_metrics import metrics
from scripts.poisson_model import derive_1x2, score_matrix


def corrected(h, a, rho):
    matrix = score_matrix(h, a)
    # Dixon-Coles correction preserves total mass and both marginal distributions.
    shift = matrix["1:1"] * rho
    for key in ("0:0", "1:1"):
        matrix[key] -= shift
    for key in ("0:1", "1:0"):
        matrix[key] += shift
    return matrix


class Attack:
    def __init__(self):
        self.ratings = {}
        self.dc = defaultdict(float)

    def value(self, key, when):
        value, last = self.ratings.get(key, (0, when))
        return value * 2 ** (-(when - last).total_seconds() / (180 * 86400))

    def predict(self, f):
        league = f["league"]
        rates = []
        updates = []
        for side in (0, 1):
            team, opp = (f["away"], f["home"]) if side else (f["home"], f["away"])
            keys = {("attack", team): 0.035, ("concede", opp): 0.035, ("pace", league): 0.005}
            edge = 0
            if not f["neutral"]:
                keys.update(
                    {
                        ("attack", team, side): 0.012,
                        ("concede", opp, 1 - side): 0.012,
                        ("venue", league, side): 0.006,
                    }
                )
                edge = -0.1 if side else 0.1
            log_rate = edge + sum(self.value(k, f["kickoff"]) for k in keys)
            rates.append(max(0.25, min(3.5, 1.35 * math.exp(log_rate))))
            updates.append(keys)
        rho = max(-0.18, min(0.07, self.dc[league]))
        return rates, rho, updates

    def observe(self, when, league, score, pred):
        rates, rho, updates = pred
        for goals, expected, keys in zip(score, rates, updates, strict=True):
            error = max(-3, min(3, goals - expected))
            for k, step in keys.items():
                self.ratings[k] = (self.value(k, when) + error * step, when)
        h, a = rates
        slope = {(0, 0): -h * a, (0, 1): h, (1, 0): a, (1, 1): -1}.get(tuple(score), 0)
        # Regularized online log likelihood gradient for the four low scores.
        self.dc[league] = 0.995 * rho + 0.003 * slope / (1 + rho * slope)


def walk(fixtures):
    model = Attack()
    pending = []
    for f in sorted(fixtures, key=lambda f: (f["kickoff"], f["fixture_id"])):
        while pending and pending[0][0] < f["kickoff"]:
            when, _, league, score, pred = heapq.heappop(pending)
            model.observe(when, league, score, pred)
        pred = model.predict(f)
        yield f, pred
        heapq.heappush(
            pending,
            (
                max(f["start"], f["kickoff"]) + timedelta(hours=3),
                f["fixture_id"],
                f["league"],
                f["score"],
                pred,
            ),
        )


def baseline(b, delta):
    rates = []
    for side in ("home", "away"):
        games = b["samples"][side]
        rates.append([(2 + sum(g[i] for g in games)) / (2 + len(games)) for i in (1, 2)])
    h, a = rates
    return score_matrix((h[0] + a[1]) / 2 * math.exp(delta), (a[0] + h[1]) / 2 * math.exp(-delta))


def replay(source, frozen, dbrows, neutral):
    fixtures = []
    seen = set()
    for r, m in zip(source, frozen, strict=True):
        b = r["original"]
        fid = b["fixture_id"]
        f = dbrows[fid]
        if (
            fid in seen
            or fid != m["fixture_id"]
            or f["kickoff"].isoformat() != b["kickoff"]
            or m["kickoff"] != b["kickoff"]
            or any(f[k] != b[k] for k in ("home", "away"))
            or [f["hg"], f["ag"]] != r["review"]["score"]
            or m["actual"] != r["review"]["actual"]
        ):
            raise ValueError("snapshot drift")
        seen.add(fid)
        fixtures.append(
            dict(
                f,
                neutral=fid in neutral,
                score=r["review"]["score"],
                league=m["league"],
                base=b,
                refrow=m,
            )
        )
    for f, (rates, rho, _) in walk(fixtures):
        m = f["refrow"]
        delta = max(-0.35, min(0.35, sum(m["lean_changes"].values())))
        lean = baseline(f["base"], delta)
        if derive_1x2(lean) != m["predictions"]["lean1"]:
            raise ValueError("Lean1 drift")
        row = {k: m[k] for k in ("fixture_id", "kickoff", "league", "tier", "actual")}
        row.update(score=f["score"], rates=rates, rho=rho, neutral=f["neutral"])
        for name, matrix in [
            ("lean1", lean),
            ("ad1", corrected(*rates, rho)),
            ("uncorrected", score_matrix(*rates)),
        ]:
            row[name] = dict(
                p=derive_1x2(matrix), low=sum(matrix[k] for k in ("0:0", "0:1", "1:0", "1:1"))
            )
        yield row


def summarize(rows, name):
    result = metrics([(r[name]["p"], r["actual"]) for r in rows])
    for key in ("low", "draw"):
        pairs = [
            (r[name]["low"], int(max(r["score"]) <= 1))
            if key == "low"
            else (r[name]["p"]["1"], int(r["actual"] == "1"))
            for r in rows
        ]
        result[key] = dict(
            brier=mean((p - y) ** 2 for p, y in pairs),
            expected=mean(p for p, _ in pairs),
            observed=mean(y for _, y in pairs),
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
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
        fixtures = history(cur)
        cur.execute("select fixture_id from football_cross_results where neutral")
        neutral = {r[0] for r in cur}
    with (args.directory / "squad-01.jsonl").open() as stream:
        frozen = json.loads((args.directory / "metrics-01.json").read_text())["rows"]
        rows = list(replay(map(json.loads, stream), frozen, fixtures, neutral))
    groups = defaultdict(list)
    for r in rows:
        for k in ("all", r["kickoff"][:4], r["kickoff"][:7], r["league"], r["tier"]):
            groups[k].append(r)
    report = {
        k: {name: summarize(batch, name) for name in ("lean1", "ad1", "uncorrected")}
        for k, batch in groups.items()
    }
    with args.output.open("x") as out:
        json.dump(dict(metrics=report, rows=rows), out, ensure_ascii=False, allow_nan=False)

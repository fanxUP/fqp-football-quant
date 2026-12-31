"""Frozen paired forecast evaluation. No fitting or model selection."""

import argparse
import json
import math
import os
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from statistics import mean

import psycopg2

from scripts.fixture_context import adjust, loss
from scripts.fixture_forecast import history

CLASSES = ("3", "1", "0")
MODELS = ("v1", "v2", "v3", "lean1")
KEEP = frozenset(("home_edge", "venue", "form", "depth", "shots", "attempts", "absence", "cover"))


def lean(base, v3):
    changes = {k: v for k, v in v3["changes"].items() if k in KEEP}
    delta, p = adjust(base, changes)
    return dict(version="lean1", changes=changes, log_adjustment=delta, probabilities=p)


def tier(v3):
    sides = [v3["inputs"][s]["values"].get("depth") for s in ("home", "away")]
    if None in sides:
        return "unknown"
    gap = sides[0] - sides[1]
    return "balanced" if abs(gap) < 0.5 else "home_stronger" if gap > 0 else "away_stronger"


def metrics(pairs):
    n = len(pairs)
    matrix = Counter()
    bins = defaultdict(list)
    scores = []
    for p, y in pairs:
        if (
            set(p) != set(CLASSES)
            or y not in p
            or not math.isclose(sum(p.values()), 1, abs_tol=1e-8)
            or not all(0 <= v <= 1 for v in p.values())
        ):
            raise ValueError("invalid probabilities or outcome")
        winners = [k for k in p if p[k] == max(p.values())]
        matrix[y, winners[0] if len(winners) == 1 else "tie"] += 1
        scores.append(loss(p, y))
        for k in CLASSES:
            bins[k, min(9, int(p[k] * 10))].append((p[k], int(k == y)))
    detail = {}
    for k in CLASSES:
        hit = matrix[k, k]
        actual = sum(v for (a, _), v in matrix.items() if a == k)
        picked = sum(v for (_, b), v in matrix.items() if b == k)
        buckets = []
        for i in range(10):
            group = bins.get((k, i))
            if group:
                buckets.append(
                    dict(
                        lower=i / 10,
                        n=len(group),
                        forecast=mean(x for x, _ in group),
                        observed=mean(y for _, y in group),
                    )
                )
        detail[k] = dict(
            actual=actual,
            picked=picked,
            hits=hit,
            precision=hit / picked if picked else None,
            recall=hit / actual if actual else None,
            expected=mean(p[k] for p, _ in pairs),
            rate=actual / n,
            ece=sum(b["n"] * abs(b["forecast"] - b["observed"]) for b in buckets) / n,
            bins=buckets,
        )
    return dict(
        n=n,
        brier=mean(scores),
        accuracy=sum(matrix[k, k] for k in CLASSES) / n,
        ties=sum(matrix[k, "tie"] for k in CLASSES),
        classes=detail,
    )


def report(rows, models=MODELS):
    groups = defaultdict(list)
    seen = set()
    for r in rows:
        key = r["fixture_id"], r["stage"], r["kickoff"]
        if key in seen:
            raise ValueError("duplicate forecast")
        seen.add(key)
        for group in (
            "all",
            "league/" + r["league"],
            "strength/" + r["tier"],
            "period/" + r["kickoff"][:7],
        ):
            groups[r["stage"] + "/" + group].append(r)
    return {
        g: {m: metrics([(r["predictions"][m], r["actual"]) for r in batch]) for m in models}
        for g, batch in groups.items()
    }


def historical(rows, fixtures):
    for r in rows:
        b = r["original"]
        fid = b["fixture_id"]
        f = fixtures[fid]
        if f["kickoff"].isoformat() != b["kickoff"] or any(f[s] != b[s] for s in ("home", "away")):
            raise ValueError("fixture drift")
        v3 = r["candidate"]
        if (b["version"], r["enhanced"]["version"], v3["version"]) != (
            "form5-poisson-probe/v1",
            "context-poisson/v2",
            "squad-poisson/v3",
        ):
            raise ValueError("unknown baseline")
        slim = lean(b, v3)
        comp = str(f["source_competition_id"])
        yield dict(
            fixture_id=fid,
            kickoff=b["kickoff"],
            stage="simulation",
            league={"36": "英超", "37": "英冠"}.get(comp, comp),
            tier=tier(v3),
            actual=r["review"]["actual"],
            lean_changes=slim["changes"],
            predictions={
                m: p["probabilities"]
                for m, p in zip(MODELS, (b, r["enhanced"], v3, slim), strict=True)
            },
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with (
        closing(
            psycopg2.connect(
                os.getenv("DATABASE_URL") or "dbname=fqp",
                options="-c default_transaction_read_only=on -c statement_timeout=15000 -c lock_timeout=500",
            )
        ) as db,
        db.cursor() as cur,
    ):
        fixtures = history(cur)
    with args.snapshot.open() as stream:
        rows = list(historical(map(json.loads, stream), fixtures))
    summary = report(rows)
    with args.output.open("x") as out:
        json.dump(dict(metrics=summary, rows=rows), out, ensure_ascii=False, allow_nan=False)
    for group, models in summary.items():
        if "period/" not in group:
            print(group, models["lean1"]["n"], *[round(v["brier"], 6) for v in models.values()])

"""Paired historical simulations only. No scheduler, network or database writes."""

import argparse
import json
import math
import os
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean

import psycopg2

from scripts.detail_evidence import identity, unit
from scripts.fixture_forecast import ZONE, forecast, history, review
from scripts.poisson_model import derive_1x2, score_matrix

SIDES = ("home", "away")
# Trial log-rate coefficients, deliberately small and not fitted on this cohort.
WEIGHTS = dict(
    venue=0.055,
    opposition=0.045,
    shots=0.012,
    pressure=-0.035,
    rotation=-0.012,
    absence=-0.045,
    cover=0.035,
)


def player_links(cur):
    cur.execute("select source_key,player_id from football_player_sources")
    return {k: f"player:{v}" for k, v in cur}


def evidence(cur, *, links=None, stats=None):
    if links is None:
        links = player_links(cur)
    cur.execute("select fixture_id from football_cross_results where neutral")
    neutral = {r[0] for r in cur}
    sheets = {}
    shots = {}
    cur.execute("""select fixture_id,section,payload from football_match_details
                   where section in ('lineups','stats')""")
    for fid, section, data in cur:
        if stats is not None and section == "stats":
            stats[fid] = (
                {key: data[key] for key in ("射门", "射正") if key in data}
                if isinstance(data, dict)
                else {}
            )
        for side, other in zip(SIDES, reversed(SIDES), strict=True):
            key = fid, side
            if section == "stats":
                try:
                    a, b = (float(data["射正"][s]) for s in (side, other))
                    if 0 <= a <= 60 and 0 <= b <= 60:
                        shots[key] = a - b
                except KeyError, ValueError, TypeError:
                    pass
                continue
            players = [p for p in data if p["side"] == side and p.get("player_id")]
            listed = {identity(p["player_id"], links) for p in players}
            xi = {
                identity(p["player_id"], links): unit(p.get("position"))
                for p in players
                if p["starter"]
            }
            if len(xi) == 11 and len(listed) == len(players):
                sheets[key] = (xi, listed)
    absent = defaultdict(dict)
    cur.execute("""select fixture_id,side,pl_code,reason from football_absence_links
      left join football_absence_sheets using(fixture_id,tm_id)
      where (reason='injury' and listed is not true) or (reason='suspension' and listed is false)""")
    for fid, side, code, reason in cur:
        if code:
            absent[fid, side][identity("pl:" + str(code), links)] = reason
    performance = {}
    cur.execute("""select fixture_id,side,source_key,minutes,on_target,tackles+interceptions,saves
        from football_player_performance where minutes>0""")
    for fid, side, pid, minutes, attack, defence, saves in cur:
        performance[fid, side, identity(pid, links)] = (minutes, attack, defence, saves)
    return sheets, shots, absent, neutral, performance


def strength(pid, position, prior, performance, starts):
    # Shrink sparse per-90 figures. Compare only within the same position.
    index = {"门将": 3, "后卫": 2, "中场": 2, "前锋": 1}[position]
    games = [performance[f, s, pid] for f, s in prior if (f, s, pid) in performance]
    games = [g for g in games if g[index] is not None]
    if not games:
        return starts, None
    minutes = sum(g[0] for g in games)
    rate = 90 * sum(g[index] for g in games) / (minutes + 180)
    return (starts + minutes / 90) / 2 * (1 + min(rate, 4) * 0.1), minutes


def squad(target, side, prior, sheets, absent, performance):
    key = target["fixture_id"], side
    if key not in sheets or not prior or prior[0] not in sheets:
        return {}, {}
    xi, listed = sheets[key]
    last = sheets[prior[0]][0]
    features = {"rotation": len(last.keys() - xi.keys())}
    previous = [sheets[k][0] for k in prior if k in sheets]
    counts = Counter(p for game in previous for p in game)
    core = {p for p, n in counts.items() if n >= 3}
    reports = absent.get(key, {})
    missed = sorted(
        p
        for p in core - listed
        if p in reports
        and (
            reports[p] == "injury"
            or (reports[p] == "suspension" and str(target["source_competition_id"]) == "36")
        )
    )
    pairs = []
    available = set(xi) - core
    for p in missed:
        position = next((g[p] for g in previous if g.get(p)), None)
        options = [q for q in available if position and xi[q] == position and counts[q]]
        if options:
            q = max(options, key=lambda q: (counts[q], q))
            available.remove(q)
            original, m = strength(p, position, prior, performance, counts[p])
            substitute, n = strength(q, position, prior, performance, counts[q])
            ratio = counts[q] / counts[p] if not m or not n else min(1, substitute / original)
            pairs.append((p, q, ratio, m, n))
    if missed:
        features["absence"] = len(missed)
    if pairs:
        features["cover"] = sum(pair[2] for pair in pairs)
    return features, dict(
        conflicts=sorted(listed & reports.keys()), missing_core=missed, replacements=pairs
    )


def context(target, side, by_team, data):
    sheets, shots, absent, neutral, performance = data
    team = target[side]
    games = by_team.get(team, [])
    prior = [(fid, s) for fid, s, *_ in games[:5]]
    values, notes = squad(target, side, prior, sheets, absent, performance)
    venue = [gd for fid, s, gd, *_ in games if s == side and fid not in neutral][:5]
    if venue and target["fixture_id"] not in neutral:
        values["venue"] = sum(venue) / (2 + len(venue))
    rivals = []
    for _, _, _, opponent, _ in games[:5]:
        # Opponent form at target cutoff, excluding meetings with this team.
        form = [g[2] for g in by_team[opponent] if g[3] != team][:5]
        if form:
            rivals.append(sum(form) / (2 + len(form)))
    if rivals:
        values["opposition"] = mean(rivals)
    on_target = [shots[k] for k in prior if k in shots]
    if on_target:
        values["shots"] = sum(on_target) / (2 + len(on_target))
    if games:
        values["pressure"] = sum(
            max(0, 1 - (target["kickoff"] - g[4]).total_seconds() / 604800) for g in games
        )
    return dict(
        values=values,
        missing=sorted(WEIGHTS.keys() - values.keys()),
        notes=notes,
        counts=dict(venue=len(venue), opponents=len(rivals), shots=len(on_target)),
    )


def enhanced(target, base, by_team, data):
    inputs = {s: context(target, s, by_team, data) for s in SIDES}
    changes = {}
    for name, w in WEIGHTS.items():
        h, a = (inputs[s]["values"].get(name) for s in SIDES)
        # Only confirmed incidents contribute a penalty or a recovery credit.
        if name in ("absence", "cover") and (h or a):
            changes[name] = w * ((h or 0) - (a or 0))
        elif h is not None and a is not None:
            changes[name] = w * (h - a)
    delta, probabilities = adjust(base, changes)
    return dict(
        version="context-poisson/v2",
        mode="simulation",
        inputs=inputs,
        changes=changes,
        log_adjustment=delta,
        probabilities=probabilities,
    )


def adjust(base, changes):
    rates = []
    for side in SIDES:
        games = base["samples"][side]
        rates.append([(2 + sum(g[i] for g in games)) / (2 + len(games)) for i in (1, 2)])
    h, a = rates
    delta = max(-0.35, min(0.35, sum(changes.values())))
    probabilities = derive_1x2(
        score_matrix((h[0] + a[1]) / 2 * math.exp(delta), (a[0] + h[1]) / 2 * math.exp(-delta))
    )
    return delta, probabilities


def loss(pred, outcome):
    return sum((p - int(k == outcome)) ** 2 for k, p in pred.items())


def compare(rows):
    for row in rows:
        base = row["original"]
        changes = row["enhanced"]["changes"]
        outcome = row["review"]["actual"]
        for name in WEIGHTS:
            if changes.get(name):
                _, probs = adjust(base, {k: v for k, v in changes.items() if k != name})
                row.setdefault("without", {})[name] = loss(probs, outcome)
    for year in ["", *sorted({r["original"]["kickoff"][:4] for r in rows})]:
        group = [r for r in rows if r["original"]["kickoff"].startswith(year)]
        print(
            year or "all",
            len(group),
            *[round(mean(c), 6) for c in zip(*(r["brier"] for r in group), strict=True)],
            {
                name: round(
                    mean(
                        r.get("without", {}).get(name, r["brier"][1]) - r["brier"][1] for r in group
                    ),
                    6,
                )
                for name in WEIGHTS
            },
        )


def pairs(results, data, now):
    by_team = defaultdict(list)
    rows = sorted(results.values(), key=lambda r: (r["start"], -r["fixture_id"]))
    i = 0
    for t in sorted(rows, key=lambda r: r["kickoff"]):
        if t["start"] + timedelta(hours=3) >= now:
            continue
        while i < len(rows) and rows[i]["start"] + timedelta(hours=3) < t["kickoff"]:
            r = rows[i]
            for side, other, sign in [("home", "away", 1), ("away", "home", -1)]:
                by_team[r[side]].insert(
                    0, (r["fixture_id"], side, sign * (r["hg"] - r["ag"]), r[other], r["start"])
                )
            i += 1
        base = forecast(t, results, now)
        v2 = enhanced(t, base, by_team, data)
        actual = review(base, results, now)

        yield dict(
            original=base,
            enhanced=v2,
            jc=t["jc"],
            review=actual,
            brier=[
                loss(base["probabilities"], actual["actual"]),
                loss(v2["probabilities"], actual["actual"]),
            ],
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--compare", action="store_true", help="Read a saved replay and remove each factor in turn"
    )
    args = parser.parse_args()
    if args.compare:
        with args.output.open() as stream:
            compare(list(map(json.loads, stream)))
        raise SystemExit
    with closing(
        psycopg2.connect(
            os.getenv("DATABASE_URL") or "dbname=fqp",
            options="-c default_transaction_read_only=on -c statement_timeout=15000 -c lock_timeout=500",
        )
    ) as db:
        db.set_session(isolation_level="REPEATABLE READ", readonly=True)
        with db.cursor() as cur:
            results = history(cur)
            data = evidence(cur)
    with args.output.open("x") as out:
        for row in pairs(results, data, datetime.now(ZONE).replace(tzinfo=None)):
            print(json.dumps(row, ensure_ascii=False, allow_nan=False), file=out)

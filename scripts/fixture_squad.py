"""Fixed v3 historical experiment. Preserve frozen paired forecasts."""

import argparse
import json
import os
from collections import Counter, defaultdict
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from statistics import mean

import psycopg2

from scripts.fixture_context import SIDES, adjust, evidence, identity, loss, strength
from scripts.fixture_forecast import history

WEIGHTS = dict(
    venue=0.05,
    form=-0.10,
    depth=0.105,
    opposition=0.015,
    shots=0.014,
    attempts=0.005,
    lineup=0.015,
    fatigue=-0.01,
    absence=-0.025,
    cover=0.025,
)


def load(cur, *, links=None, stats=None):
    if links is None and stats is None:
        data = evidence(cur)
        cur.execute("select source_key,player_id from football_player_sources")
        links = {k: f"player:{v}" for k, v in cur}
    else:
        if links is None:
            from scripts.fixture_context import player_links

            links = player_links(cur)
        data = evidence(cur, links=links, stats=stats)
    cur.execute("select fixture_id,side,source_key,minutes from football_reported_minutes")
    overrides = {(f, s, k): m for f, s, k, m in cur}
    minutes = {}
    attempts = {}
    if stats is None:
        cur.execute("""select fixture_id,section,payload from football_match_details
                     where section in ('appearances','stats')""")
        rows = cur
    else:
        from itertools import chain

        cur.execute(
            "select fixture_id,section,payload from football_match_details where section='appearances'"
        )
        rows = chain(cur, ((fid, "stats", payload) for fid, payload in stats.items()))
    for f, section, d in rows:
        if section == "stats":
            try:
                h, a = (float(d["射门"][s]) for s in SIDES)
                if 0 <= h <= 80 and 0 <= a <= 80:
                    attempts[f, "home"] = h - a
                    attempts[f, "away"] = a - h
            except KeyError, ValueError, TypeError:
                pass
            continue
        for s in SIDES:
            team = {}
            for p in d["players"]:
                if p["side"] != s:
                    continue
                k = identity(p["player_id"], {})
                m = p["minutes"] if d["method"].endswith("_reported") else overrides.get((f, s, k))
                pid = identity(k, links)
                if m is None or pid in team or not 0 <= m <= 130:
                    break
                team[pid] = m
            else:
                if (
                    930 <= sum(team.values()) <= 1450
                    and (f, s) in data[0]
                    and data[0][f, s][0].keys() <= team.keys()
                ):
                    minutes[f, s] = team
    return (*data, minutes, attempts)


def workload(xi, games, cutoff, minutes):
    loads = Counter()
    for f, s, _, _, date in games:
        days = (cutoff - date).total_seconds() / 86400
        if days >= 7:
            break
        if (f, s) not in minutes:
            return None
        for p in xi:
            loads[p] += minutes[f, s].get(p, 0) * (1 - days / 7)
    return dict(loads)


def squad(t, side, games, data):
    sheets, _, reports, _, perf, minutes, _ = data
    key = t["fixture_id"], side
    values = {}
    notes = {}
    if key not in sheets or not games:
        return values, notes
    xi, listed = sheets[key]
    loads = workload(xi, games, t["kickoff"], minutes)
    if loads is not None:
        notes["weighted_minutes"] = loads
        values["fatigue"] = sum(loads.values()) / 990
    prior = [g[:2] for g in games[:8] if g[:2] in sheets]
    if len(prior) < 3:
        return values, notes
    past = [sheets[k][0] for k in prior]
    starts = Counter(p for game in past for p in game)

    def rating(p, pos):
        score, m = strength(p, pos, prior, perf, starts[p])
        return score / len(prior), m

    reasons = reports.get(key, {})
    notes["conflicts"] = sorted(listed & reasons.keys())
    recent = Counter(p for game in past[:5] for p in game)
    core = {p for p in recent if recent[p] >= 3}
    available = xi.keys() - core
    gaps = []
    for p in sorted(core - listed, key=lambda p: (-starts[p], p)):
        reason = reasons.get(p)
        if reason != "injury" and not (
            reason == "suspension" and str(t["source_competition_id"]) == "36"
        ):
            continue
        pos = next((g[p] for g in past if g.get(p)), None)
        if not pos:
            continue
        old, m = rating(p, pos)
        candidates = [q for q in available if xi[q] == pos and starts[q]]
        q = max(candidates, key=lambda q: (rating(q, pos)[0], q), default=None)
        new, n = rating(q, pos) if q else (None, None)
        available.discard(q)
        gaps.append((p, reason, pos, q, old, new, m, n))
    notes["gaps"] = gaps
    if gaps:
        values["absence"] = sum(g[4] for g in gaps)
        if any(g[3] for g in gaps):
            values["cover"] = sum(min(g[4], g[5]) for g in gaps if g[3])
    # Compare players within units, omit unknown newcomers and unmatched formation changes.
    last = past[0]
    reference = Counter(p for game in past[1:] for p in game)
    excluded = {g[0] for g in gaps}
    excluded.update(g[3] for g in gaps)
    swaps = []
    if prior[0] == games[0][:2]:
        for pos in sorted(set(last.values()) & set(xi.values()) - {None, ""}):

            def ranked(team, other, pos=pos):
                return sorted(
                    [
                        (strength(p, pos, prior[1:], perf, reference[p])[0] / (len(prior) - 1), p)
                        for p in team
                        if p not in other and team[p] == pos and reference[p] and p not in excluded
                    ],
                    reverse=True,
                )

            for (old, p), (new, q) in zip(ranked(last, xi), ranked(xi, last), strict=False):
                swaps.append((p, q, old, new))
        if swaps or last.keys() == xi.keys():
            values["lineup"] = sum(new - old for _, _, old, new in swaps)
    notes["changes"] = swaps
    return values, notes


def context(t, side, index, data):
    team = t[side]
    games = index[team]
    values, notes = squad(t, side, games, data)

    def shrink(name, x, n):
        if x:
            values[name] = sum(x) / (len(x) + n)

    if t["fixture_id"] not in data[3]:
        shrink("venue", [g[2] for g in games if g[1] == side and g[0] not in data[3]][:8], 3)
    shrink("form", [g[2] for g in games[:5]], 2)
    shrink("depth", [max(-3, min(3, g[2])) for g in games[:18]], 5)
    rivals = []
    for g in games[:8]:
        form = [max(-3, min(3, r[2])) for r in index[g[3]] if r[3] != team][:16]
        if form:
            rivals.append(sum(form) / (len(form) + 4))
    shrink("opposition", rivals, 2)
    for name, stats in [("shots", data[1]), ("attempts", data[6])]:
        shrink(name, [stats[g[:2]] for g in games[:10] if g[:2] in stats], 3)
    return dict(values=values, notes=notes, missing=sorted(WEIGHTS.keys() - values.keys()))


def predict(t, base, index, data):
    inputs = {s: context(t, s, index, data) for s in SIDES}
    changes = {} if t["fixture_id"] in data[3] else {"home_edge": 0.095}
    for name, w in WEIGHTS.items():
        h, a = (inputs[s]["values"].get(name) for s in SIDES)
        if (h is not None and a is not None) or (name in ("absence", "cover") and (h or a)):
            changes[name] = w * ((h or 0) - (a or 0))
    delta, probs = adjust(base, changes)
    return dict(
        version="squad-poisson/v3",
        mode="simulation",
        inputs=inputs,
        changes=changes,
        log_adjustment=delta,
        probabilities=probs,
    )


def replay(rows, results, data):
    index = defaultdict(list)
    targets = [results[r["original"]["fixture_id"]] for r in rows]
    ordered = sorted(targets, key=lambda t: (t["start"], -t["fixture_id"]))
    if len(set(t["fixture_id"] for t in targets)) != len(rows) or targets != sorted(
        targets, key=lambda t: t["kickoff"]
    ):
        raise ValueError("duplicate or unsorted cohort")
    i = 0
    for row, t in zip(rows, targets, strict=True):
        base = row["original"]
        while i < len(ordered) and ordered[i]["start"] + timedelta(hours=3) < t["kickoff"]:
            r = ordered[i]
            for s, o, sign in [("home", "away", 1), ("away", "home", -1)]:
                index[r[s]].insert(
                    0, (r["fixture_id"], s, sign * (r["hg"] - r["ag"]), r[o], r["start"])
                )
            i += 1
        for s in SIDES:
            if (
                base[s] != t[s]
                or [g[0] for g in base["samples"][s]] != [g[0] for g in index[t[s]][:5]]
                or base["kickoff"] != t["kickoff"].isoformat()
            ):
                raise ValueError(("history drift", t["fixture_id"]))
        v3 = predict(t, base, index, data)
        actual = "3" if t["hg"] > t["ag"] else "0" if t["hg"] < t["ag"] else "1"
        if actual != row["review"]["actual"]:
            raise ValueError("result drift")
        yield dict(**row, candidate=v3, candidate_brier=loss(v3["probabilities"], actual))


def report(rows):
    groups = defaultdict(list)
    for r in rows:
        date = r["original"]["kickoff"]
        groups[date[:4] + ("H1" if date[5:7] <= "06" else "H2")].append(r)
        groups["early" if date < "2026" else "2026"].append(r)
        groups["all"].append(r)
        if not r["jc"]:
            groups["unlinked"].append(r)
    for label, group in groups.items():
        print(
            label,
            len(group),
            *[
                round(mean(c), 6)
                for c in zip(*[(*r["brier"], r["candidate_brier"]) for r in group], strict=True)
            ],
            flush=True,
        )
    for label in ["early", "2026"]:
        for names in [
            ("lineup",),
            ("fatigue",),
            ("absence", "cover"),
            ("opposition",),
            ("shots", "attempts"),
            ("home_edge", "depth", "form"),
        ]:
            diffs = []
            for r in groups[label]:
                changes = r["candidate"]["changes"]
                if any(changes.get(k) for k in names):
                    _, p = adjust(
                        r["original"], {k: v for k, v in changes.items() if k not in names}
                    )
                    diffs.append(loss(p, r["review"]["actual"]) - r["candidate_brier"])
            print(label, names, len(diffs), round(sum(diffs) / len(groups[label]), 7))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = list(map(json.loads, args.baseline.read_text().splitlines()))
    with closing(
        psycopg2.connect(
            os.getenv("DATABASE_URL") or "dbname=fqp",
            options="-c default_transaction_read_only=on -c statement_timeout=15000 -c lock_timeout=500",
        )
    ) as db:
        db.set_session(isolation_level="REPEATABLE READ", readonly=True)
        with db.cursor() as cur:
            results = history(cur)
            data = load(cur)
    pairs = list(replay(rows, results, data))
    with args.output.open("x") as out:
        for pair in pairs:
            print(json.dumps(pair, ensure_ascii=False, allow_nan=False), file=out)
    report(pairs)

"""Shared as-of inputs for forward comparison. Never replay a finished target."""

import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from scripts.fixture_attack import corrected, walk
from scripts.fixture_challenger import dyn2
from scripts.fixture_dynamic import simulate
from scripts.fixture_squad import predict
from scripts.poisson_model import derive_1x2

LEAGUES = {
    "eng.1": "英超",
    "eng.2": "英冠",
    "eng.3": "英甲",
    "eng.4": "英乙",
    "36": "英超",
    "37": "英冠",
}


def recent(cur, results):
    """Include officially linked ESPN finals missing from the historical feed once."""
    cur.execute("""select l.fixture_id,l.evidence,r.actual_kickoff_at at time zone 'Asia/Shanghai',
    r.full_home_goals,r.full_away_goals,f.evidence->'source_reference',a.team_name_cn,b.team_name_cn
    from football_fixture_source_links l join football_fixture_model_result_facts r using(fixture_id)
    join football_fixture_result_facts f on f.id=r.id
    join teams a on a.id=(l.evidence->'team_ids'->>0)::int
    join teams b on b.id=(l.evidence->'team_ids'->>1)::int
    where l.source_name='espn' and r.source_name='espn' and l.source_match_id=r.source_match_id
    and r.actual_kickoff_at=(l.evidence->>'reference_kickoff')::timestamptz
    and not exists(select from football_fixture_model_result_facts x where x.fixture_id=r.fixture_id
    and (x.full_home_goals,x.full_away_goals,x.actual_kickoff_at) is distinct from
    (r.full_home_goals,r.full_away_goals,r.actual_kickoff_at))""")
    for fid, proof, t, h, a, ref, hn, an in cur:
        home, away = proof["team_ids"]
        if not ref or [ref.get("home"), ref.get("away")] != [home, away]:
            continue
        results.setdefault(
            fid,
            dict(
                fixture_id=fid,
                kickoff=t,
                start=t,
                home=home,
                away=away,
                home_name=hn,
                away_name=an,
                hg=h,
                ag=a,
                source_competition_id=proof["league_name"],
            ),
        )
    return dict(sorted(results.items(), key=lambda x: (x[1]["start"], -x[0]), reverse=True))


def read_inputs(cur):
    clubs = json.loads(Path("configs/titan007/english_tm_clubs.json").read_text())
    cur.execute("select id,team_name_cn from teams")
    teams = {i: clubs.get(name) for i, name in cur}
    moves = defaultdict(set)
    cur.execute("""select distinct s.player_id,t.to_id,t.moved_on from football_player_transfers t
    join football_player_sources s using(source_key) where t.moved_on is not null""")
    for pid, club, day in cur:
        moves["player:" + str(pid), str(club)].add(day)

    return teams, moves


def inputs(cur, results, data):
    raw = read_inputs(cur)
    cur.execute("select fixture_id,payload from football_match_details where section='stats'")
    return prepare(results, data, raw, cur)


def prepare(results, data, raw, rows):
    teams, moves = raw

    def arrivals(f, sheets):
        return [
            sum(
                any(0 < (f["kickoff"].date() - d).days <= 90 for d in moves[p, teams.get(f[s])])
                for p in sheets.get((f["fixture_id"], s), ({},))[0]
            )
            for s in ("home", "away")
        ]

    stats = {}
    for fid, p in rows:
        try:
            stats[fid] = [(float(p["射门"][s]), float(p["射正"][s])) for s in ("home", "away")]
        except TypeError, ValueError, KeyError:
            continue
    index = defaultdict(list)
    games = []
    ordered = sorted(results.values(), key=lambda f: (f["start"], -f["fixture_id"]))
    i = 0
    for f in sorted(ordered, key=lambda f: f["kickoff"]):
        while i < len(ordered) and ordered[i]["start"] + timedelta(hours=3) < f["kickoff"]:
            r = ordered[i]
            for s, o, sign in [("home", "away", 1), ("away", "home", -1)]:
                index[r[s]].insert(
                    0, (r["fixture_id"], s, sign * (r["hg"] - r["ag"]), r[o], r["start"])
                )
            i += 1
        comp = str(f["source_competition_id"])
        lineup = predict(f, dict(samples={"home": [], "away": []}), index, data)["changes"].get(
            "lineup"
        )
        games.append(
            dict(
                f,
                score=[f["hg"], f["ag"]],
                league=LEAGUES.get(comp, comp),
                neutral=f["fixture_id"] in data[3],
                arrivals=arrivals(f, data[0]),
                lineup=lineup,
                actual=None,
                lean1=None,
                ad1=None,
            )
        )
    return games, stats, arrivals, teams


def project(cache, base, v3, sheets):
    history, stats, arrivals, teams = cache
    cutoff = datetime.fromisoformat(base["cutoff"])
    games = [
        g
        for g in history
        if g["fixture_id"] != base["fixture_id"]
        and max(g["kickoff"], g["start"]) + timedelta(hours=3) < cutoff
    ]
    t = dict(
        base,
        kickoff=datetime.fromisoformat(base["kickoff"]),
        league=LEAGUES[base["league"]],
        neutral=False,
        actual=None,
        lean1=None,
        ad1=None,
        lineup=v3["changes"].get("lineup"),
    )
    t["arrivals"] = arrivals(t, sheets)
    games.append(t)
    rates, rho, _ = next(pred for f, pred in walk(games) if f is t)
    outputs = {"ad1": (rates, derive_1x2(corrected(*rates, rho)))}
    for key, fn in [("dyn1", simulate), ("dyn2", dyn2)]:
        r = next(x for x in fn(games, stats) if x["fixture_id"] == t["fixture_id"])
        outputs[key] = r["rates"], r["dyn1"]
    return [
        dict(
            probabilities=p,
            rates=rates,
            history_count=len(games) - 1,
            arrivals=t["arrivals"] if t["stage"] == "lineup" else None,
            transfer_clubs=[teams.get(t[s]) for s in ("home", "away")],
            lineup=t["lineup"],
            arrival_shrink=k == "dyn1",
        )
        for k, (rates, p) in outputs.items()
    ]

"""Read stored forecasts, never generate a backdated prediction. Shanghai local times."""

import argparse
import json
import math
import os
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import psycopg2

from scripts.english_analysis import analyze, fixtures, record, with_cross_results
from scripts.fixture_case import LABEL, assessment, consensus, grade
from scripts.fixture_decision import decide
from scripts.fixture_forecast import ZONE, history, review
from scripts.fixture_fundamentals import build, supplements
from scripts.fixture_late import inspect, movement, resolve, update
from scripts.fixture_market import compare_versions, diagnose, load_market, merge
from scripts.fixture_process import process
from scripts.fixture_shadow import recent


def prices(context):
    at = datetime.fromisoformat(context["cutoff"])
    out = {"europe": consensus(context.get("markets"), at)}
    for q in context.get("official", []):
        if q["market"] == "spf":
            for key in ("first", "last"):
                out[key] = consensus([dict(q, market="europe", last=q[key])], at)
    return out


def valid_pair(a, b):
    if any(a[k] != b[k] for k in ("fixture_id", "home", "away", "event", "kickoff")):
        return False
    end = datetime.fromisoformat(a["kickoff"])
    at = datetime.fromisoformat(b["cutoff"])
    if not (datetime.fromisoformat(a["cutoff"]) <= at < end and end - at <= timedelta(minutes=90)):
        return False
    seen = set()
    for side in ("home", "away"):
        row = b.get("evidence", {}).get(side, {})
        xi = set(row.get("xi", {}))
        if len(xi) != 11 or seen & xi or not row.get("observed_at"):
            return False
        stamp = datetime.fromisoformat(row["observed_at"])
        if stamp.tzinfo is None:
            return False
        observed = stamp.astimezone(ZONE).replace(tzinfo=None)
        if observed > at or observed < end - timedelta(minutes=90):
            return False
        seen.update(xi)
    return True


def run(cur, fid, note, now, evidence=None, post=None, *, replay=None, shared=None):
    from scripts.fixture_official import official_context, reconcile, selling

    cur.execute(
        "select version,prediction from football_fixture_forecasts where fixture_id=%s", (fid,)
    )
    store = dict(cur)
    if replay is not None:
        if (
            store
            or replay.get("mode") != "simulation"
            or datetime.fromisoformat(replay["kickoff"]) >= now
        ):
            raise ValueError("invalid replay")
        store["form5-poisson/v1"] = replay
    for group, model in [("paired-02", "dyn2"), ("paired-01", "lean1"), ("paired-01", "v1")]:
        a = store.get(f"{group}/early/{model}")
        if a:
            break
    else:
        a = store.get("form5-poisson/v1")
        if not a:
            return dict(fixture_id=fid, status="no_stored_prediction")
        group, model = "unpaired", "form5"
    b = store.get(f"{group}/lineup/{model}")
    end = datetime.fromisoformat(a["kickoff"])
    if (
        a["fixture_id"] != fid
        or datetime.fromisoformat(a["cutoff"]) > now
        or (replay is None and datetime.fromisoformat(a["cutoff"]) >= end)
    ):
        raise ValueError("invalid early time")
    if shared is None:
        shared = {}
    if "targets" not in shared:
        shared["targets"] = fixtures(cur)
    targets = shared["targets"]
    t = next((x for x in targets if x["fixture_id"] == fid), None)
    official_ref = a
    if t is None and not a.get("official_id"):
        cur.execute(
            """select m.id,m.league_name from official_matches m
        join football_fixture_source_links l on l.source_match_id=m.source_match_id
        where l.source_name='sporttery' and l.id_system='jc.matchId' and l.fixture_id=%s and m.kickoff_time=%s""",
            (fid, end),
        )
        linked = cur.fetchone()
        if linked:
            official_ref = dict(a, official_id=linked[0])
    if t and "rows" not in shared:
        shared["rows"] = with_cross_results(cur, targets)
    rows = shared.get("rows", [])
    if t and (t["kickoff"] != end or any(t[s] != a[s] for s in ("home", "away"))):
        raise ValueError("fixture conflict")
    out = dict(
        fixture_id=fid, model=model, early=a, lineup_status="pending" if now < end else "missing"
    )
    stages = {"early": a}
    if b and datetime.fromisoformat(b["cutoff"]) <= now:
        if valid_pair(a, b):
            stages["lineup"] = b
            out.update(
                lineup_status="confirmed",
                lineup=b,
                delta_pp={
                    k: round(100 * (b["probabilities"][k] - a["probabilities"][k]), 3)
                    for k in LABEL
                },
            )
        else:
            out["lineup_status"] = "conflict"
    if note:
        probs = note["probabilities"]
        if (
            set(probs) != set(LABEL)
            or not all(0 <= v <= 1 for v in probs.values())
            or not math.isclose(sum(probs.values()), 1)
        ):
            raise ValueError("invalid judgment")
        if (
            note["fixture_id"] != fid
            or note["kickoff"] != a["kickoff"]
            or not datetime.fromisoformat(a["cutoff"])
            <= datetime.fromisoformat(note["cutoff"])
            < min(end, now)
        ):
            raise ValueError("invalid assessment")
        out["judgment"] = note
        stages["judgment"] = note
    if now < end:
        stages["latest"] = dict(cutoff=now.isoformat())
    sources = supplements(evidence, a)
    quotes = load_market(evidence, t)
    if "results" not in shared:
        shared["results"] = recent(cur, history(cur))
    results = shared["results"]
    if "lineup" in stages:
        teams = inspect(cur, b, results, sources[1])
        stamps = [
            datetime.fromisoformat(b["evidence"][side]["observed_at"])
            .astimezone(ZONE)
            .replace(tzinfo=None)
            for side in ("home", "away")
        ]
        before = analyze(rows, t, min(stamps)) if t else dict(cutoff=min(stamps).isoformat())
        merge(before, quotes)
    comparisons = {}
    for name, p in stages.items():
        at = datetime.fromisoformat(p["cutoff"])
        ctx = analyze(rows, t, at) if t else dict(cutoff=p["cutoff"])
        if t and ctx.get("verified"):
            for side in ("home", "away"):
                games = [
                    x
                    for x in targets
                    if x["timing_verified"]
                    and x["end"] < at
                    and x["hg"] is not None
                    and x["ag"] is not None
                    and min(x["hg"], x["ag"]) >= 0
                    and x["source_competition_id"] == t["source_competition_id"]
                    and t[side] in (x["home"], x["away"])
                ]
                season = t["source_season"]
                first = int(season.split("-")[0])
                for label, year in [("season", season), ("prior", f"{first - 1}-{first}")]:
                    selected = [x for x in games if x["source_season"] == year]
                    ctx[side][label] = dict(record(selected, t[side]), season=year)
            ctx["fundamentals"] = build(cur, rows, t, ctx, sources)
        if not t and official_ref.get("official_id"):
            ctx = official_context(cur, official_ref, at)
        merge(ctx, quotes)
        use_xi = "lineup" in stages and name in ("lineup", "latest")
        ref = b if use_xi else a
        q = prices(ctx)
        comparisons[name] = dict(
            context=ctx,
            prices=q,
            market_analysis=diagnose(ctx, q, ref["probabilities"]),
        )
        compare_versions(
            comparisons[name]["market_analysis"],
            ref,
            store,
            "lineup" if use_xi else "early",
        )
        if ctx.get("official_id"):
            cur.execute(
                """
                SELECT CASE WHEN count(DISTINCT option_code)=3 AND count(*)=3
                    AND bool_and(is_open IS TRUE) AND count(is_single_allowed)=3
                    THEN bool_and(is_single_allowed) END
                FROM official_odds_snapshots WHERE match_id=%s AND play_type='spf'
                AND snapshot_time=(SELECT max(snapshot_time) FROM official_odds_snapshots
                    WHERE match_id=%s AND play_type='spf' AND snapshot_time<%s)
                GROUP BY snapshot_time
            """,
                (ctx["official_id"], ctx["official_id"], at),
            )
            snapshot = cur.fetchone()
            ctx["single_spf"] = snapshot[0] if snapshot else None
            ctx["selling_spf"] = name == "latest" and selling(
                cur, ctx["official_id"], at, single=False
            )
            ctx["actionable"] = bool(ctx["selling_spf"] and ctx["single_spf"])
            ctx["short_history"] = ref.get("short_history", [])
        report = comparisons[name]["market_analysis"]
        comparisons[name]["decision"] = decide(
            ctx,
            resolve(report, teams) if use_xi else report,
            ref["probabilities"],
            note if note and datetime.fromisoformat(note["cutoff"]) <= at else None,
        )
        if use_xi:
            update(
                comparisons[name]["decision"],
                teams,
                movement(before, ctx, max(stamps).isoformat()),
                comparisons["early"]["decision"],
                out["delta_pp"],
            )
        if name == "latest":
            p = ref
        if "probabilities" in p:
            comparisons[name].update(assessment(p["probabilities"], q.get("last") or q["europe"]))
            if name == "judgment":
                comparisons[name]["assessment"] = "人工综合意见，独立模型见 early"
            comparisons[name]["market_source"] = (
                "体彩" if q.get("last") else ("欧赔" if q["europe"] else None)
            )
            if q.get("last"):
                comparisons[name]["gap_pp"] = {
                    k: round(100 * (p["probabilities"][k] - q["last"][k]), 2) for k in LABEL
                }
    out["comparison"] = comparisons
    result = review(a, results, now)
    if comparisons["early"]["context"].get("official_id"):
        result = reconcile(cur, a, result, now)
    out["review"] = result
    if result["status"] == "matched":
        for name, c in comparisons.items():
            result[name] = grade(c, result["actual"])
            result[name]["decision_hit"] = c["decision"]["pick"] == result["actual"]
            if c["prices"]["europe"]:
                result[name]["europe"] = grade(
                    dict(football=c["prices"]["europe"], market=None), result["actual"]
                )["football"]
        cur.execute(
            "select payload from football_match_details where fixture_id=%s and section='stats'",
            (fid,),
        )
        stats = cur.fetchone()
        result["stats"] = {k: stats[0].get(k) for k in ("射门", "射正", "角球")} if stats else None
        if t and [t["hg"], t["ag"]] == result["score"] and None not in (t["hh"], t["ah"]):
            result["half"] = [t["hh"], t["ah"]]
        if note:
            result["score_hit"] = result["score"] in note.get("scores", [])
            result["goals"] = sum(result["score"])
            result["checks"] = note.get("checks", [])
            if "half" in result:
                result["draw_then_home"] = (
                    result["half"][0] == result["half"][1] and result["actual"] == "3"
                )
            result["conversion"] = {}
            for side, g in zip(("home", "away"), result["score"], strict=True):
                shots = ((result["stats"] or {}).get("射正") or {}).get(side)
                if str(shots).isdigit() and int(shots) > 0:
                    result["conversion"][side] = g / int(shots)
        result["process"] = process(out, post)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("fixture", type=int)
    parser.add_argument("--note", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--post", type=Path)
    parser.add_argument("--markdown", action="store_true", help="Print a single-match report")
    args = parser.parse_args()
    with closing(
        psycopg2.connect(
            os.getenv("DATABASE_URL") or "dbname=fqp", options="-c default_transaction_read_only=on"
        )
    ) as db:
        with db.cursor() as cur:
            data = run(
                cur,
                args.fixture,
                json.loads(args.note.read_text()) if args.note else None,
                datetime.now(ZONE).replace(tzinfo=None),
                args.evidence,
                args.post,
            )
            if args.markdown:
                from scripts.fixture_report import header, render

                print(
                    render(data, *header(cur, data)) if data.get("early") else render(data), end=""
                )
            else:
                print(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2))

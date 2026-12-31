"""Optional shadow cycle. Uses local snapshots and existing result facts only."""

import argparse
import json
import os
import sys
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean

import psycopg2
from psycopg2.extras import Json

from scripts import fixture_shadow
from scripts.detail_evidence import identity, unit
from scripts.fixture_challenger import VERSIONS
from scripts.fixture_context import enhanced
from scripts.fixture_daily import VERSION, lookup
from scripts.fixture_forecast import ZONE, forecast, history
from scripts.fixture_metrics import MODELS, lean, report, tier
from scripts.fixture_squad import load, predict
from scripts.season_update import SEASON

PREFIX = "paired-01/"
SHADOW = "paired-02/"
STAGES = ("early", "lineup")


def index_before(results, cutoff, fid):
    index = defaultdict(list)
    for r in results.values():
        if r["fixture_id"] == fid or r["start"] + timedelta(hours=3) >= cutoff:
            continue
        for s, o, sign in [("home", "away", 1), ("away", "home", -1)]:
            index[r[s]].append((r["fixture_id"], s, sign * (r["hg"] - r["ag"]), r[o], r["start"]))
    return index


def live_inputs(t, stage, records, links, data):
    sheets, shots, absent, neutral, perf, minutes, attempts = data
    fid = t["fixture_id"]
    sheets = {k: v for k, v in sheets.items() if k[0] != fid}
    absent = {k: v for k, v in absent.items() if k[0] != fid}
    evidence = {}
    if stage == "lineup":
        for team, provider, payload, at in records:
            side = "home" if team == t["home"] else "away"
            if team != t[side]:
                continue
            key = fid, side
            if provider == "espn":
                if (
                    payload.get("side") != side
                    or payload.get("competition") != t["league"]
                    or payload.get("opponent") != t["away" if side == "home" else "home"]
                ):
                    continue
                xi = {
                    identity(p["source_key"], links): unit(p.get("position"))
                    for p in payload["starters"]
                }
                if len(xi) != 11 or len(payload["starters"]) != 11:
                    continue
                sheets[key] = (xi, set(xi))
                evidence[side] = dict(observed_at=at.isoformat(), xi=xi)
            else:
                absent[key] = {
                    identity(p["source_key"], links): "injury"
                    for p in payload
                    if p.get("status") == "i"
                }
                evidence[side + "_injury"] = dict(
                    observed_at=at.isoformat(), provider=provider, players=sorted(absent[key])
                )
        if (
            len({"home", "away"} & evidence.keys()) != 2
            or sheets[fid, "home"][1] & sheets[fid, "away"][1]
        ):
            return None
    return (sheets, shots, absent, neutral, perf, minutes, attempts), evidence


def bundle(t, stage, now, results, inputs):
    if now >= t["kickoff"] or stage not in STAGES:
        raise ValueError("invalid forecast window")
    data, evidence = inputs
    cutoff = now.astimezone(ZONE).replace(tzinfo=None)
    target = dict(
        t,
        kickoff=t["kickoff"].astimezone(ZONE).replace(tzinfo=None),
        source_competition_id="36" if t["league"] == "eng.1" else t["league"],
    )
    base = forecast(target, results, cutoff)
    index = index_before(results, cutoff, t["fixture_id"])
    v2 = enhanced(target, base, index, data[:5])
    v3 = predict(target, base, index, data)
    return [
        dict(
            base,
            **dict(
                p,
                version=PREFIX + stage + "/" + model,
                mode="prematch",
                stage=stage,
                league=t["league"],
                event=t["event"],
                tier=tier(v3),
                evidence=evidence,
                calibrated=False,
            ),
        )
        for model, p in zip(MODELS, (base, v2, v3, lean(base, v3)), strict=True)
    ]


def save_group(cur, t, preds):
    for p in preds:
        cur.execute(
            """insert into football_fixture_forecasts(fixture_id,kickoff,version,prediction)
        values(%s,%s,%s,%s)""",
            (t["fixture_id"], t["kickoff"], p["version"], Json(p)),
        )


def snapshots(cur, t, now):
    cur.execute(
        """select distinct on(team_id,provider) team_id,provider,payload,observed_at
       from football_live_squads where team_id=any(%s) and observed_at<=%s and
       ((provider='espn' and ref=%s and kickoff=%s and observed_at>=%s-interval '90 minutes')
       or (provider='tm' and ref=%s and observed_at>=%s-interval '7 hours')
       or (provider='fpl' and ref=%s and %s='eng.1' and observed_at>=%s-interval '24 hours'))
       order by team_id,provider,observed_at desc""",
        (
            [t["home"], t["away"]],
            now,
            t["event"],
            t["kickoff"],
            t["kickoff"],
            t["league"],
            now,
            SEASON,
            t["league"],
            now,
        ),
    )
    return cur.fetchall()


def collect(db, *, shadow=False):
    prefix = SHADOW if shadow else PREFIX
    with db, db.cursor() as cur:
        cur.execute(
            """select p.fixture_id,p.kickoff,p.prediction,l.source_match_id,l.evidence,
        array(select version from football_fixture_forecasts q where q.fixture_id=p.fixture_id and q.kickoff=p.kickoff)
        from football_fixture_forecasts p join football_fixture_source_links l on l.fixture_id=p.fixture_id
        where p.version=%s and l.source_name='espn' and l.id_system='event'
        and (l.evidence->>'reference_kickoff')::timestamptz=p.kickoff
        and p.kickoff between now() and now()+interval '24 hours'
        and not exists(select from football_fixture_model_result_facts r where r.fixture_id=p.fixture_id)""",
            (VERSION,),
        )
        jobs = []
        for fid, start, b, event, proof, versions in cur:
            if proof["team_ids"] != [b["home"], b["away"]]:
                continue
            t = dict(
                fixture_id=fid,
                kickoff=start,
                home=b["home"],
                away=b["away"],
                league=proof["league_name"],
                event=event,
            )
            for stage in STAGES:
                if prefix + stage + "/lean1" not in versions:
                    jobs.append((t, stage))
    cache = None
    errors = []
    for t, stage in jobs:
        try:
            with db, db.cursor() as cur:
                cur.execute("select clock_timestamp()")
                now = cur.fetchone()[0]
                if now >= t["kickoff"]:
                    continue
                records = []
                if stage == "lineup":
                    if t["kickoff"] - now > timedelta(minutes=90):
                        continue
                    records = snapshots(cur, t, now)
                    if sum(p == "espn" for _, p, _, _ in records) != 2:
                        continue
                if cache is None:
                    results = history(cur)
                    data = load(cur)
                    if shadow:
                        results = fixture_shadow.recent(cur, results)
                        model_data = fixture_shadow.inputs(cur, results, data)
                    cur.execute("select source_key,player_id from football_player_sources")
                    cache = results, data, {k: f"player:{v}" for k, v in cur}
                    cur.execute("select clock_timestamp()")
                    now = cur.fetchone()[0]
                results, data, links = cache
                inputs = live_inputs(t, stage, records, links, data)
                if inputs:
                    preds = bundle(t, stage, now, results, inputs)
                    if shadow:
                        base, _, v3, slim = preds
                        others = fixture_shadow.project(model_data, base, v3, inputs[0][0])
                        preds = [dict(base, **x) for x in [slim, *others]]
                        for pred, key in zip(preds, VERSIONS, strict=True):
                            pred["version"] = SHADOW + stage + "/" + key
                    save_group(cur, t, preds)
        except Exception as exc:
            errors.append([t["fixture_id"], stage, type(exc).__name__])
    return errors


def differences(rows):
    """Paired Brier deltas. Positive values favour the comparator."""
    groups = defaultdict(list)
    for r in rows:
        if "dyn2" in r["reviews"]:
            groups[r["stage"]].append(r)
    return {
        stage: {
            key: dict(
                n=len(batch),
                changed=sum(r["predictions"]["dyn2"] != r["predictions"][key] for r in batch),
                brier_delta=mean(
                    r["reviews"]["dyn2"]["brier"] - r["reviews"][key]["brier"] for r in batch
                ),
            )
            for key in VERSIONS
            if key != "dyn2"
        }
        for stage, batch in groups.items()
    }


def evaluate(entries, prefix=PREFIX, models=MODELS):
    groups = defaultdict(dict)
    for r in entries:
        if not (r["version"] or "").startswith(prefix):
            continue
        p = r["prediction"]
        groups[r["fixture_id"], p["kickoff"], p["stage"]][r["version"].split("/")[-1]] = r
    rows = []
    pending = []
    for (fid, start, stage), group in groups.items():
        states = {r["review"]["status"] for r in group.values()}
        if (
            set(group) != set(models)
            or len({r["prediction"]["cutoff"] for r in group.values()}) != 1
        ):
            states = {"incomplete"}
        if states != {"matched"}:
            pending.append(dict(fixture_id=fid, kickoff=start, stage=stage, status=sorted(states)))
            continue
        p = group["lean1"]["prediction"]
        rows.append(
            dict(
                fixture_id=fid,
                kickoff=start,
                stage=stage,
                league=p["league"],
                cutoff=p["cutoff"],
                tier=p["tier"],
                actual=group["lean1"]["review"]["actual"],
                predictions={k: r["prediction"]["probabilities"] for k, r in group.items()},
                reviews={k: r["review"] for k, r in group.items()},
            )
        )
    stages = defaultdict(set)
    for r in rows:
        stages[r["fixture_id"], r["kickoff"]].add(r["stage"])
    paired = [r for r in rows if len(stages[r["fixture_id"], r["kickoff"]]) == 2]
    timely = {
        (r["fixture_id"], r["kickoff"])
        for r in paired
        if r["stage"] == "early"
        and datetime.fromisoformat(r["kickoff"]) - datetime.fromisoformat(r["cutoff"])
        > timedelta(minutes=90)
    }
    strict = [r for r in paired if (r["fixture_id"], r["kickoff"]) in timely]
    return dict(
        dyn2_vs=differences(rows),
        timely_pairs=report(strict, models),
        late_pairs=len(paired) // 2 - len(timely),
        metrics=report(rows, models),
        paired=report(paired, models),
        rows=rows,
        pending=pending,
        early_only=[k for k, v in stages.items() if v == {"early"}],
    )


def review_all(db, prefix=PREFIX, models=MODELS):
    with db, db.cursor() as cur:
        cur.execute(
            "select distinct fixture_id from football_fixture_forecasts where version like %s order by 1",
            (prefix + "%",),
        )
        return evaluate((r for (fid,) in cur.fetchall() for r in lookup(cur, fid)), prefix, models)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", action="store_true")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    args.directory.mkdir(exist_ok=True, parents=True)
    with closing(
        psycopg2.connect(
            os.getenv("DATABASE_URL") or "dbname=fqp",
            options="-c statement_timeout=15000 -c lock_timeout=500",
        )
    ) as db:
        db.set_session(isolation_level="REPEATABLE READ", readonly=not args.save)
        errors = collect(db) if args.save else []
        summary = review_all(db)
        if args.save:
            errors.extend(collect(db, shadow=True))
        summary["challenger"] = review_all(db, SHADOW, VERSIONS)
    path = args.directory / "latest.json"
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    with tmp.open("x") as out:
        json.dump(dict(summary, errors=errors), out, ensure_ascii=False, allow_nan=False)
    tmp.replace(path)
    print(
        "challenger",
        len(summary["challenger"]["rows"]),
        "pending",
        len(summary["challenger"]["pending"]),
    )
    print("matched", len(summary["rows"]), "pending", len(summary["pending"]), "errors", errors)
    if args.save:
        # Reports run after both original summaries are safely published.
        try:
            from scripts import fixture_archive

            # Only the installed live archive may publish official predictions.
            archive_root = fixture_archive.ROOT
            daily_ids = set()
            if (args.directory / "reports").resolve() == archive_root.resolve():
                try:
                    from scripts.fixture_official import day_cycle

                    with closing(
                        psycopg2.connect(
                            os.getenv("DATABASE_URL") or "dbname=fqp",
                            options="-c statement_timeout=15000 -c lock_timeout=500",
                        )
                    ) as official_db:
                        daily_ids, states = day_cycle(
                            official_db, archive_root, datetime.now(ZONE).date()
                        )
                        print("official day", states)
                except Exception as exc:
                    print("official day error", type(exc).__name__, file=sys.stderr)

            with closing(
                psycopg2.connect(
                    os.getenv("DATABASE_URL") or "dbname=fqp",
                    options="-c statement_timeout=15000 -c lock_timeout=500",
                )
            ) as archive_db:
                archive_db.set_session(isolation_level="REPEATABLE READ", readonly=True)
                pending = {
                    r["fixture_id"] for r in summary["pending"] + summary["challenger"]["pending"]
                }
                pending.update(daily_ids)
                failures = fixture_archive.cycle(
                    archive_db, args.directory / "reports", pending, fetch=True
                )
                print("fixture reports", len(pending), "pending, errors", failures)
        except Exception as exc:
            print("fixture report error", type(exc).__name__, file=sys.stderr)
    sys.exit(int(bool(errors)))

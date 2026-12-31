"""Publish the stored football SPF vector to existing consumers, without recalculation."""

from datetime import datetime
from math import isclose

from scripts.fixture_forecast import ZONE
from scripts.fixture_single import valid_pair
from scripts.model_storage import safe_fair_odds, store_model_prediction
from scripts.prediction_input_fence import capture_prediction_input_fence

NAME = "fixture_independent"


def publish(db, mid):
    token = capture_prediction_input_fence(db, mid)
    with db.cursor() as c:
        c.execute("select pg_try_advisory_xact_lock(582,%s)", (mid,))
        if not c.fetchone()[0]:
            return "busy"
        c.execute(
            """select l.fixture_id,m.kickoff_time,l.evidence->'team_ids',f.id,f.home_team_id,f.away_team_id
        from official_matches m join football_fixture_source_links l on l.source_match_id=m.source_match_id and l.source_name='sporttery' and l.id_system='jc.matchId'
        join match_feature_snapshots f on f.match_id=m.id and f.snapshot_time<=timezone('Asia/Shanghai',now())
        where m.id=%s and m.kickoff_time>timezone('Asia/Shanghai',now())
        and lower(m.match_status) in ('scheduled','selling','not_started')
        order by f.snapshot_time desc,f.id desc limit 1""",
            (mid,),
        )
        row = c.fetchone()
        if not row:
            return "no_context"
        fid, end, teams, feature, h, a = row
        if teams != [h, a]:
            raise ValueError("identity")
        c.execute(
            """select version,prediction from football_fixture_forecasts where fixture_id=%s and kickoff=%s and saved_at<=clock_timestamp()""",
            (fid, end.replace(tzinfo=ZONE)),
        )
        store = dict(c)
        for version in (
            "paired-02/early/dyn2",
            "paired-01/early/lean1",
            "paired-01/early/v1",
            "form5-poisson/v1",
        ):
            if version in store:
                break
        else:
            return "no_forecast"
        p = store[version]
        late = store.get(version.replace("/early/", "/lineup/")) if "/early/" in version else None
        if late and valid_pair(p, late):
            p = late
        at = datetime.now(ZONE).replace(tzinfo=None)
        if p.get("prior_only"):
            return "prior_only"
        if (
            [p["home"], p["away"]] != teams
            or p["kickoff"] != end.isoformat()
            or not datetime.fromisoformat(p["cutoff"]) <= at < end
        ):
            raise ValueError("forecast")
        probs = p["probabilities"]
        if set(probs) != set("310") or not isclose(sum(probs.values()), 1, abs_tol=1e-5):
            raise ValueError("vector")
        c.execute(
            """select uncertainty_reason from model_predictions mp join model_versions mv on mv.id=mp.model_version_id where mp.match_id=%s and mv.model_name=%s order by mp.id desc limit 1""",
            (mid, NAME),
        )
        old = c.fetchone()
        if (
            old
            and old[0].get("fixture_version") == p["version"]
            and old[0].get("input_fence") == token.payload()
        ):
            return "unchanged"
        c.execute(
            """select distinct on(option_code) option_code,o.id,sp_value,snapshot_time,is_open,o.raw_json->>'_scheduled_kickoff',o.raw_json->>'_sporttery_match_id'=m.source_match_id
        from official_odds_snapshots o join official_matches m on m.id=o.match_id where match_id=%s and play_type='spf' and snapshot_time<=%s order by option_code,snapshot_time desc,o.id desc""",
            (mid, at),
        )
        quotes = c.fetchall()
        if (
            {r[0] for r in quotes} != set("hda")
            or len({r[3] for r in quotes}) != 1
            or not all(r[4] and r[2] > 1 and r[5] == end.isoformat() and r[6] for r in quotes)
        ):
            return "no_quote"
        c.execute(
            """insert into model_versions(model_name,model_type,version,description,is_active)
         values(%s,'fixture_projection','1','Stored football forecast, source version in uncertainty_reason',true) on conflict do nothing""",
            (NAME,),
        )
        c.execute(
            "select id from model_versions where model_name=%s and version='1' and is_active",
            (NAME,),
        )
        mv = c.fetchone()[0]
        for opt, oid, price, *_ in quotes:
            key = dict(h="3", d="1", a="0")[opt]
            prob = probs[key]
            threshold = 1 / float(price)
            market = threshold / sum(1 / float(r[2]) for r in quotes)
            store_model_prediction(
                db,
                dict(
                    input_fence=token,
                    match_id=mid,
                    model_version_id=mv,
                    feature_snapshot_id=feature,
                    odds_snapshot_id=oid,
                    predict_time=at,
                    play_type="spf",
                    option_code=key,
                    model_probability=prob,
                    market_probability=market,
                    adjusted_probability=prob,
                    fair_odds=safe_fair_odds(prob),
                    ev=prob * float(price) - 1,
                    break_even_probability=threshold,
                    market_edge=prob - market,
                    breakeven_edge=prob - threshold,
                    validation_status="valid",
                    calculation_version="market_metrics_v2",
                    uncertainty_reason=dict(
                        signal_kind="independent_signal",
                        model_independent=True,
                        fixture_id=fid,
                        fixture_version=p["version"],
                        original_cutoff=p["cutoff"],
                        confidence_status="uncalibrated",
                        short_history=p.get("short_history"),
                    ),
                ),
                commit=False,
            )
        if datetime.now(ZONE).replace(tzinfo=None) >= end:
            raise ValueError("kickoff")
        return "published"


def refresh_sales(db, now):
    """Rebind saved vectors to current inputs, with no HTTP or model runs."""
    from scripts.sporttery_sales import get_sporttery_sales_window

    if not get_sporttery_sales_window(now).is_open:
        return {}
    with db, db.cursor() as cur:
        cur.execute(
            """select id from official_matches m
            where (business_date=%s or (
                business_date=%s::date+1 and sale_status='selling'
                and exists (select 1 from official_odds_snapshots o
                            where o.match_id=m.id and o.play_type='spf' and o.is_open)
            ))
            and kickoff_time>timezone('Asia/Shanghai',clock_timestamp())
            and (sale_stop_time is null or sale_stop_time>timezone('Asia/Shanghai',clock_timestamp()))
            order by least(kickoff_time,sale_stop_time),id""",
            (now.date(), now.date()),
        )
        ids = [mid for (mid,) in cur]
    states = {}
    for mid in ids:
        try:
            with db, db.cursor() as cur:
                cur.execute("set local lock_timeout='300ms'; set local statement_timeout='3s'")
                states[mid] = publish(db, mid)
        except Exception as exc:
            states[mid] = type(exc).__name__
    return states

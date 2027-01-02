"""Publish the stored football SPF vector to existing consumers, without recalculation."""

from datetime import datetime
from math import isclose

from scripts.fixture_forecast import ZONE
from scripts.fixture_single import valid_pair
from scripts.model_storage import safe_fair_odds, store_model_prediction
from scripts.prediction_input_fence import capture_prediction_input_fence
from scripts.team_registry import JC_LINK_CONFLICT, JC_TEAM_JOINS

NAME = "fixture_independent"
VERSIONS = (
    "paired-02/early/dyn2",
    "paired-01/early/lean1",
    "paired-01/early/v1",
    "form5-poisson/v1",
)


def publish(db, mid):
    token = capture_prediction_input_fence(db, mid)
    with db.cursor() as c:
        c.execute("select pg_try_advisory_xact_lock(582,%s)", (mid,))
        if not c.fetchone()[0]:
            return "busy"
        c.execute(
            f"""select l.fixture_id,m.kickoff_time,l.evidence->'team_ids',f.id,f.home_team_id,f.away_team_id,{JC_LINK_CONFLICT}
        from official_matches m join football_fixture_source_links l on l.source_match_id=m.source_match_id and l.source_name='sporttery' and l.id_system='jc.matchId'
        {JC_TEAM_JOINS}
        join match_feature_snapshots f on f.match_id=m.id and f.snapshot_time<=timezone('Asia/Shanghai',now())
        where m.id=%s and m.kickoff_time>timezone('Asia/Shanghai',now())
        and lower(m.match_status) in ('scheduled','selling','not_started')
        order by f.snapshot_time desc,f.id desc limit 1""",
            (mid,),
        )
        row = c.fetchone()
        if not row:
            return "no_context"
        fid, end, teams, feature, h, a, conflict = row
        if conflict or teams != [h, a]:
            raise ValueError("identity")
        c.execute(
            """select version,prediction from football_fixture_forecasts where fixture_id=%s and kickoff=%s and saved_at<=clock_timestamp()""",
            (fid, end.replace(tzinfo=ZONE)),
        )
        store = dict(c)
        for version in VERSIONS:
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
            """select uncertainty_reason,feature_snapshot_id from model_predictions mp join model_versions mv on mv.id=mp.model_version_id where mp.match_id=%s and mv.model_name=%s order by mp.id desc limit 1""",
            (mid, NAME),
        )
        old = c.fetchone()
        if (
            old
            and old[1] == feature
            and old[0].get("fixture_id") == fid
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
        cur.execute("set local lock_timeout='300ms'; set local statement_timeout='3s'")
        cur.execute(
            f"""select m.id, case
             when l.fixture_id is null then 'waiting_identity'
             when {JC_LINK_CONFLICT} then 'identity_conflict'
             when f.id is null then 'waiting_features'
             when l.evidence->'team_ids' is distinct from jsonb_build_array(f.home_team_id,f.away_team_id) then 'identity_conflict'
             when p.version is null then 'waiting_forecast'
             when old.feature_snapshot_id=f.id and old.reason->>'fixture_version'=coalesce(late.version,p.version)
              and old.reason->>'fixture_id'=l.fixture_id::text
              and old.reason->'input_fence'=jsonb_build_object('schema_version','prediction-input-fence/v1',
                  'match_id',m.id,'input_version',d.input_version)
             then 'unchanged' end
            from official_matches m
            left join football_fixture_source_links l on l.source_match_id=m.source_match_id
               and l.source_name='sporttery' and l.id_system='jc.matchId'
            {JC_TEAM_JOINS}
            left join prediction_input_dirty_matches d on d.match_id=m.id
            left join lateral (select id,home_team_id,away_team_id from match_feature_snapshots
               where match_id=m.id and snapshot_time<=timezone('Asia/Shanghai',now())
               order by snapshot_time desc,id desc limit 1) f on true
            left join lateral (select version,kickoff from football_fixture_forecasts
               where fixture_id=l.fixture_id and kickoff=m.kickoff_time at time zone 'Asia/Shanghai'
               and saved_at<=now() and version=any(%s)
               order by array_position(%s::text[],version::text) limit 1) p on true
            left join football_fixture_forecasts late on late.fixture_id=l.fixture_id
                 and late.kickoff=p.kickoff and late.version=replace(p.version,'/early/','/lineup/')
                 and late.version<>p.version and late.saved_at<=now()
            left join lateral (select mp.feature_snapshot_id,mp.uncertainty_reason::jsonb reason
               from model_predictions mp join model_versions mv on mv.id=mp.model_version_id
               where mp.match_id=m.id and mv.model_name=%s order by mp.id desc limit 1) old on true
            where m.business_date in (%s,%s::date+1) and m.sale_status='selling'
            and lower(m.match_status) in ('scheduled','selling','not_started')
            and exists (select 1 from official_odds_snapshots o
                            where o.match_id=m.id and o.play_type='spf' and o.is_open)
            and m.kickoff_time>timezone('Asia/Shanghai',clock_timestamp())
            and (m.sale_stop_time is null or m.sale_stop_time>timezone('Asia/Shanghai',clock_timestamp()))
            order by least(m.kickoff_time,m.sale_stop_time),m.id""",
            (list(VERSIONS), list(VERSIONS), NAME, now.date(), now.date()),
        )
        states = dict(cur.fetchall())
    for mid, state in states.items():
        if state:
            continue
        try:
            with db, db.cursor() as cur:
                cur.execute("set local lock_timeout='300ms'; set local statement_timeout='3s'")
                states[mid] = publish(db, mid)
        except Exception as exc:
            states[mid] = type(exc).__name__
    return states

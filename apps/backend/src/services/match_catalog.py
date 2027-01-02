"""One bounded current/history contract for match-center reads."""

from datetime import date, timedelta
from typing import Any, Literal

from scripts.business_time import business_now
from scripts.result_status import VOID_STATUSES

RECENT_MATCH_HOURS = 48
FINAL_MATCH_STATUSES = ("finished", "settled", "completed", "cancelled", "canceled", "stopped")
CONFIRMED_RESULT_STATUSES = ("confirmed", "final")
TERMINAL_RESULT_STATUSES = (*CONFIRMED_RESULT_STATUSES, *sorted(VOID_STATUSES))

# Catalog and detail queries use the same official match (m) and result (r) aliases.
MATCH_STATUS_SQL = "COALESCE(NULLIF(BTRIM(m.match_status),''),'unknown')"
SALE_STATUS_SQL = "COALESCE(NULLIF(BTRIM(m.sale_status),''),'unknown')"
RESULT_STATUS_SQL = "COALESCE(NULLIF(BTRIM(r.result_status),''),'missing')"
_FINAL_MATCH_SQL = f"LOWER({MATCH_STATUS_SQL}) IN %(final_matches)s"
_TERMINAL_RESULT_SQL = f"LOWER({RESULT_STATUS_SQL}) IN %(terminal_results)s"
MATCH_STATUS_NOTE_SQL = f"""CASE
    WHEN ({_TERMINAL_RESULT_SQL}) AND NOT ({_FINAL_MATCH_SQL}) THEN
        CASE WHEN LOWER({RESULT_STATUS_SQL}) IN %(confirmed_results)s
             THEN '已收录确认赛果，来源比赛状态待同步'
             ELSE '已收录取消或退款结果，来源比赛状态待同步'
        END
    WHEN m.kickoff_time <= %(now)s
         AND LOWER({MATCH_STATUS_SQL}) IN ('unknown','scheduled','selling','not_started')
        THEN '开球时间已过，实际状态待核实'
    ELSE NULL
END"""


def match_state_params() -> dict[str, Any]:
    return {
        "now": business_now().replace(tzinfo=None),
        "final_matches": FINAL_MATCH_STATUSES,
        "terminal_results": TERMINAL_RESULT_STATUSES,
        "confirmed_results": CONFIRMED_RESULT_STATUSES,
    }


def read_match_catalog(
    conn: Any,
    *,
    scope: Literal["current", "history", "day"],
    date_from: date | None,
    date_to: date | None,
    q: str,
    league: str,
    status: str,
    sort: Literal["asc", "desc"],
    limit: int,
    offset: int,
    selected_id: int | None,
    upcoming_only: bool,
    revision: str | None = None,
) -> dict:
    state_params = match_state_params()
    now = state_params["now"]
    since = now - timedelta(hours=RECENT_MATCH_HOURS)
    current = f"""m.kickoff_time >= %(since)s
        AND NOT ({_FINAL_MATCH_SQL})
        AND NOT ({_TERMINAL_RESULT_SQL})"""
    scope_filter = (
        f"({current})"
        if scope == "current"
        else f"NOT ({current}) AND m.business_date BETWEEN %(date_from)s AND %(date_to)s"
    )
    if scope == "day":
        scope_filter = "m.business_date = %(date_from)s"
    direction = "DESC" if sort == "desc" else "ASC"
    search = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    # An EXISTS predicate avoids multiplying rows when a club has multiple aliases.
    alias_filter = ""
    if scope == "history" and search:
        alias_filter = """OR EXISTS (
            SELECT 1 FROM team_aliases a JOIN team_aliases b ON b.team_id=a.team_id
            WHERE a.source_name='sporttery' AND a.is_verified
              AND a.alias_name IN (BTRIM(scoped.home_team_name),BTRIM(scoped.away_team_name))
              AND b.source_name='titan007' AND b.is_verified AND b.alias_name ILIKE %(q)s
        )"""
    score_fields = ""
    if scope in ("history", "day"):
        score_fields = f""", CASE WHEN LOWER({RESULT_STATUS_SQL}) IN %(confirmed_results)s
                                  THEN r.full_home_goals END AS ft_home,
                             CASE WHEN LOWER({RESULT_STATUS_SQL}) IN %(confirmed_results)s
                                  THEN r.full_away_goals END AS ft_away"""
    params = {
        **state_params,
        "since": since,
        "revision": revision,
        "date_from": date_from,
        "date_to": date_to,
        "q": f"%{search}%",
        "league": league,
        "status": status,
        "limit": limit,
        "offset": offset,
        "selected_id": selected_id,
        "upcoming_only": upcoming_only,
    }
    # Hash only the ordered page. Counts and filter choices always travel separately.
    page_sql = """SELECT JSONB_AGG(TO_JSONB(p)-'ordinal' ORDER BY ordinal) FROM page_rows p"""
    if revision is not None:
        page_sql = """SELECT jsonb_build_object('revision', stamp, 'matches',
            CASE WHEN stamp <> %(revision)s THEN COALESCE((
                SELECT JSONB_AGG(TO_JSONB(p)-'ordinal' ORDER BY ordinal) FROM page_rows p
            ),'[]'::jsonb) END)
            FROM (SELECT md5(coalesce(array_agg(p::text ORDER BY ordinal)::text,''))
                  AS stamp FROM page_rows p) version"""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            WITH scoped AS MATERIALIZED (
                SELECT m.id AS match_id, m.league_name, m.home_team_name,
                       m.away_team_name, m.kickoff_time, m.business_date,
                       {MATCH_STATUS_SQL} AS match_status,
                       {SALE_STATUS_SQL} AS sale_status,
                       COALESCE(m.raw_json->>'matchNumStr',m.official_match_code) AS match_num_str,
                       {RESULT_STATUS_SQL} AS result_status,
                       {MATCH_STATUS_NOTE_SQL} AS status_note{score_fields}
                FROM official_matches m
                LEFT JOIN official_results r ON r.match_id=m.id
                WHERE m.sport_type='football'
                  AND m.official_match_code ~ '^周[一二三四五六日][0-9]{{3}}$'
                  AND m.raw_json->>'source' IS DISTINCT FROM '500.com'
                  AND {scope_filter}
            ), filtered AS MATERIALIZED (
                SELECT *, ROW_NUMBER() OVER (ORDER BY kickoff_time {direction},match_id) AS ordinal
                FROM scoped
                WHERE (%(league)s='' OR league_name=%(league)s)
                  AND (%(status)s='' OR match_status=%(status)s)
                  AND (CONCAT_WS(' ',match_id,match_num_str,league_name,
                                home_team_name,away_team_name) ILIKE %(q)s {alias_filter})
                  AND (NOT %(upcoming_only)s OR kickoff_time > %(now)s)
            ), page_info AS (
                SELECT COUNT(*) AS total,
                    COALESCE(
                        (SELECT ((ordinal-1)/%(limit)s)*%(limit)s FROM filtered
                         WHERE match_id=%(selected_id)s),
                        LEAST(%(offset)s,GREATEST((COUNT(*)-1)/%(limit)s,0)*%(limit)s)
                    ) AS page_offset
                FROM filtered
            )
            , page_rows AS MATERIALIZED (
                SELECT f.* FROM filtered f CROSS JOIN page_info
                WHERE ordinal > page_offset AND ordinal <= page_offset+%(limit)s
            )
            SELECT COALESCE(({page_sql}),'[]'::jsonb), total, page_offset,
                   ARRAY(SELECT DISTINCT league_name FROM scoped ORDER BY league_name),
                   ARRAY(SELECT DISTINCT match_status FROM scoped ORDER BY match_status),
                   EXISTS(SELECT 1 FROM scoped WHERE match_id=%(selected_id)s),
                   EXISTS(SELECT 1 FROM filtered WHERE match_id=%(selected_id)s),
                   (SELECT COUNT(*) FROM scoped WHERE kickoff_time <= %(now)s)
            FROM page_info
            """,
            params,
        )
        rows, total, effective_offset, leagues, statuses, in_scope, in_filter, started = (
            cur.fetchone()
        )
    payload = {"matches": rows} if revision is None else rows
    if payload["matches"] is None:
        payload = {"unchanged": True, "revision": payload["revision"]}
    return {
        **payload,
        "total": total,
        "offset": effective_offset,
        "limit": limit,
        "scope": scope,
        "leagues": leagues,
        "statuses": statuses,
        "selected_in_scope": in_scope,
        "selected_in_filter": in_filter,
        "started_total": started,
        "as_of": now.isoformat(),
        "current_since": since.isoformat(),
    }

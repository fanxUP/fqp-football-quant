"""Append screening snapshots in the same transaction as the official simulation."""

from datetime import date, datetime
from typing import Any

from psycopg2.extras import Json

from scripts.jobs.settle_tickets import _load_results, _resolve_ticket_items
from scripts.result_codes import EXACT_SCORE_OPTIONS

_OPTIONS = {
    "spf": {"0", "1", "3"},
    "rqspf": {"0", "1", "3"},
    "bqc": {a + b for a in "013" for b in "013"},
    "zjq": set("01234567"),
    "bf": EXACT_SCORE_OPTIONS | {"other_h", "other_d", "other_a"},
}


def _review(match_id: int, pick: dict, results: dict) -> dict:
    result = results.get(match_id)
    if result and result["is_void"]:
        return {"status": "void"}
    play = pick.get("play_type")
    if (
        play not in _OPTIONS
        or not pick.get("option_code")
        or (play == "rqspf" and pick.get("handicap") is None)
    ):
        return {"status": "incomplete"}
    if not result:
        return {"status": "pending"}
    detail = _resolve_ticket_items([{**pick, "match_id": match_id}], results)
    if not detail or any(
        detail[0][key] not in _OPTIONS[play] for key in ("option_code", "actual_result")
    ):
        return {"status": "incomplete"}
    item = detail[0]
    return {"status": "hit" if item["is_won"] else "miss", "actual": item["actual_result"]}


def checks_available(conn: Any) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('recommendation_checks') IS NOT NULL")
        return bool(cur.fetchone()[0])


def save_check(conn: Any, checked_at: datetime, result: dict, rows: list[dict]) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO recommendation_checks
               (decision_date, checked_at, note, tickets, matches)
               VALUES (%s, %s, %s, %s, %s)""",
            (checked_at.date(), checked_at, result["note"], result["tickets"], Json(rows)),
        )


def read_checks(conn: Any, day: date, check_id: int | None) -> dict:
    if not checks_available(conn):
        return {"available": False, "runs": [], "check": None}
    with conn.cursor() as cur:
        cur.execute(
            """SELECT id, to_char(checked_at AT TIME ZONE 'Asia/Shanghai','HH24:MI:SS'), tickets
               FROM recommendation_checks WHERE decision_date = %s ORDER BY id DESC""",
            (day,),
        )
        runs = [{"id": i, "time": t, "tickets": n} for i, t, n in cur.fetchall()]
        check = None
        if runs:
            cur.execute(
                """SELECT id, note, matches FROM recommendation_checks
                   WHERE decision_date = %s AND id = %s""",
                (day, check_id or runs[0]["id"]),
            )
            row = cur.fetchone()
            if row:
                for match in row[2]:
                    if not match.get("pick") and match.get("valuePick"):
                        match["pick"] = match["valuePick"]
                picks = [m for m in row[2] if m.get("pick")]
                results = _load_results(conn, [m["matchId"] for m in picks])
                for match in picks:
                    match["review"] = _review(match["matchId"], match["pick"], results)
                check = {"id": row[0], "note": row[1], "matches": row[2]}
    return {"available": True, "runs": runs, "check": check}


_REASONS = {
    "closed": "对应玩法未开放",
    "odds": "官方赔率未通过检查",
    "quality": "资料评分缺失或太低",
    "single": "玩法不支持单关",
    "ev": "首选没有正期望",
    "priority": "优先选了能单独选择的比赛",
    "permission": "没有允许的投注方式",
    "partner": "没有其他比赛可以组合",
    "quota": "排名超出名额",
}


def _reason_label(row: dict) -> str:
    # Only recognize unambiguous legacy wording. Never reconstruct earlier rankings.
    code = row.get("reasonCode")
    if not code:
        text = row.get("reason", "")
        if isinstance(text, str) and text.endswith("本场排在名额之外。"):
            code = "quota"
        elif isinstance(text, str) and text.endswith("目前只有这一场符合条件，还差一场。"):
            code = "partner"
    return _REASONS.get(code, "其他或未分类") if isinstance(code, str) else "其他或未分类"


def read_screening_summary(conn: Any, end: date, days: int) -> dict:
    start = date.fromordinal(max(1, end.toordinal() - days + 1))
    summary = {
        "available": checks_available(conn),
        "start": start,
        "end": end,
        "daysRecorded": 0,
        "selected": 0,
        "groups": [],
    }
    if not summary["available"]:
        return summary
    with conn.cursor() as cur:
        cur.execute(
            """SELECT count(DISTINCT decision_date) FROM recommendation_checks
               WHERE decision_date BETWEEN %s AND %s""",
            (start, end),
        )
        summary["daysRecorded"] = cur.fetchone()[0]
        cur.execute(
            """SELECT DISTINCT ON (item->>'matchId') item
               FROM recommendation_checks c CROSS JOIN LATERAL jsonb_array_elements(c.matches) item
               WHERE decision_date BETWEEN %s AND %s
               ORDER BY item->>'matchId', (item->>'selected')::boolean DESC NULLS LAST,
                        checked_at DESC, c.id DESC""",
            (start, end),
        )
        rows = [r[0] for r in cur.fetchall()]
    rejected = [r for r in rows if not r["selected"]]
    summary["selected"] = len(rows) - len(rejected)
    match_ids = {r["matchId"] for r in rejected if r.get("pick") or r.get("valuePick")}
    results = _load_results(conn, list(match_ids))
    groups: dict[str, dict] = {}
    for row in rejected:
        label = _reason_label(row)
        group = groups.setdefault(
            label,
            {
                "reason": label,
                "hit": 0,
                "miss": 0,
                "void": 0,
                "incomplete": 0,
                "pending": 0,
                "noPick": 0,
            },
        )
        pick = row.get("pick") or row.get("valuePick")
        status = _review(row["matchId"], pick, results)["status"] if pick else "noPick"
        group[status] += 1
    summary["groups"] = sorted(groups.values(), key=lambda g: (-g["hit"], -g["miss"], g["reason"]))
    return summary


def match_archive_context(conn, match_id, now):
    """Prefer actual screening days, falling back to the official business day."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT business_date, home_team_name, away_team_name,
                      kickoff_time <= %s OR lower(match_status) IN ('settled','finished'), kickoff_time
               FROM official_matches WHERE id=%s""",
            (now.replace(tzinfo=None), match_id),
        )
        match = cur.fetchone()
        if not match:
            return None
        business, home, away, started, kickoff = match
        days = {}
        if checks_available(conn):
            cur.execute(
                """SELECT decision_date, max(id) FROM recommendation_checks
                   WHERE matches @> %s::jsonb GROUP BY decision_date ORDER BY decision_date DESC""",
                (Json([{"matchId": match_id}]),),
            )
            days.update(cur.fetchall())
        from scripts.betting_ledger import recommendation_ticket_days

        for d in recommendation_ticket_days(conn, match_id):
            days.setdefault(d, None)
        days.setdefault(business, None)
        day = next(iter(days))
        return day, {
            "home": home,
            "away": away,
            "historical": bool(started or day < now.date()),
            "business": business.isoformat(),
            "kickoff": kickoff.isoformat() if kickoff else None,
            "archives": [{"day": d.isoformat(), "run": run} for d, run in days.items()],
        }

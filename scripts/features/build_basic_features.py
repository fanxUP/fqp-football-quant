"""Football form and rest from completed fixtures, in Beijing business time."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from scripts.english_fixture_history import TEAM_FORM_FIXTURES


def _alias_join(side, alias):
    key = f"NULLIF(btrim(m.raw_json->>'{side}TeamId'), '')"
    return f"""JOIN team_aliases {alias}
        ON {alias}.source_name=CASE WHEN {key} IS NULL THEN 'sporttery' ELSE 'sporttery_id' END
        AND {alias}.alias_name=CASE WHEN {key} IS NULL THEN btrim(m.{side}_team_name)
            WHEN {key} ~ '^[1-9][0-9]*$' THEN {key} END"""


# Materialize one team-sized subset. A scheduled reference never replaces a
# later confirmed score. Shared source links prevent counting a result twice.
HISTORY = f"""
WITH league AS (
 SELECT * FROM ({TEAM_FORM_FIXTURES}) fixtures WHERE %(team_id)s IN (home,away)
), completed AS (
 SELECT home,away,hg,ag,start,ref,fixture_id
 FROM league WHERE timing_verified AND hg>=0 AND ag>=0
 UNION ALL
 SELECT t1.team_id,t2.team_id,r.full_home_goals,r.full_away_goals,m.kickoff_time,
        'sporttery:' || m.source_match_id,j.fixture_id
 FROM official_matches m JOIN official_results r ON r.match_id=m.id
 {_alias_join("home", "t1")}
 {_alias_join("away", "t2")}
 LEFT JOIN football_fixture_source_links j ON j.source_name='sporttery'
    AND j.id_system='jc.matchId' AND j.source_match_id=m.source_match_id
 WHERE %(team_id)s IN (t1.team_id,t2.team_id) AND t1.team_id<>t2.team_id
   AND m.sport_type='football'
   AND r.result_status IN ('final', 'confirmed')
   AND r.full_home_goals >= 0 AND r.full_away_goals >= 0
   AND NOT EXISTS (SELECT 1 FROM league WHERE jc=m.source_match_id)
)
SELECT home=%(team_id)s,hg,ag,start,ref,fixture_id FROM completed
WHERE start + interval '3 hours' < %(cutoff)s
ORDER BY start DESC,ref LIMIT %(limit)s
"""


def _local(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if dt.tzinfo:
        return dt.astimezone(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    return dt


def _params(team_id, kickoff, as_of, limit):
    cutoff = _local(kickoff)
    if as_of is not None:
        cutoff = min(cutoff, _local(as_of))
    return {"team_id": team_id, "cutoff": cutoff, "limit": limit}


def compute_rest_days(
    team_name: str,
    match_kickoff: str,
    conn: Any,
    team_id: int | None = None,
    *,
    as_of: str | None = None,
) -> int | None:
    """Whole days between kickoffs, only using games completed by the snapshot."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT start FROM (" + HISTORY + ") recent", _params(team_id, match_kickoff, as_of, 1)
        )
        row = cur.fetchone()
    if not row or not row[0]:
        return None
    return (_local(match_kickoff) - _local(row[0])).days


def compute_team_form(
    team_name: str,
    before_kickoff: str,
    last_n: int,
    conn: Any,
    team_id: int | None = None,
    *,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Use the same completed matches as rest, newest first."""
    with conn.cursor() as cur:
        cur.execute(HISTORY, _params(team_id, before_kickoff, as_of, last_n))
        rows = cur.fetchall()

    wins, draws, losses = 0, 0, 0
    goals_for, goals_against = 0, 0
    form_chars: list[str] = []

    for is_home, fh, fa, *_ in rows:
        gf = fh if is_home else fa
        ga = fa if is_home else fh
        goals_for += gf or 0
        goals_against += ga or 0

        if gf is not None and ga is not None:
            if gf > ga:
                wins += 1
                form_chars.append("W")
            elif gf == ga:
                draws += 1
                form_chars.append("D")
            else:
                losses += 1
                form_chars.append("L")
        else:
            form_chars.append("?")

    played = wins + draws + losses
    return {
        "matches_played": played,
        "matches": [
            {"source": r[4], "fixture_id": r[5], "kickoff": r[3].isoformat()}
            for r in rows
            if len(r) == 6
        ],
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "goals_for": goals_for,
        "goals_against": goals_against,
        "goal_diff": goals_for - goals_against,
        "points": wins * 3 + draws,
        "recent_form_5": "".join(form_chars[:5]),
    }

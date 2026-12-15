"""Basic match feature computation from available Stage 2 data.

Computes features that don't require external data sources:
  - Rest days between matches
  - Team form from historical results

All features are computed from data already in PostgreSQL (Stage 2).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any


def compute_rest_days(
    team_name: str,
    match_kickoff: str,
    conn: Any,
    team_id: int | None = None,
) -> int | None:
    """Compute rest days since the team's previous match.

    Queries official_matches for the given team's most recent kickoff
    before `match_kickoff`.

    Args:
        team_name: official team name (home_team_name or away_team_name)
        match_kickoff: ISO-format kickoff time of the current match
        conn: database connection

    Returns:
        Number of rest days, or None if no previous match found.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH target_names AS (
                SELECT %(team)s::varchar AS name
                UNION
                SELECT alias_name
                FROM team_aliases
                WHERE team_id = %(team_id)s
                  AND source_name = 'sporttery'
                  AND confidence = 1.0
            )
            SELECT kickoff_time FROM official_matches
            WHERE (
                    home_team_name IN (SELECT name FROM target_names)
                 OR away_team_name IN (SELECT name FROM target_names)
            )
              AND kickoff_time < %(kickoff)s
            ORDER BY kickoff_time DESC LIMIT 1
            """,
            {"team": team_name, "team_id": team_id, "kickoff": match_kickoff},
        )
        row = cur.fetchone()
    if not row or not row[0]:
        return None

    try:
        prev_kickoff = row[0]
        if isinstance(prev_kickoff, str):
            prev_kickoff = datetime.fromisoformat(prev_kickoff.replace("Z", "+00:00"))
        current = datetime.fromisoformat(match_kickoff.replace("Z", "+00:00"))
        delta = (current - prev_kickoff).days
        return delta
    except ValueError, TypeError:
        return None


def compute_team_form(
    team_name: str,
    before_kickoff: str,
    last_n: int,
    conn: Any,
    team_id: int | None = None,
) -> dict[str, Any]:
    """Compute recent form for a team from historical results.

    Queries official_matches + official_results to find the team's
    last N completed matches before `before_kickoff`.

    Returns:
        dict with wins, draws, losses, goals_for, goals_against, form_string
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH target_names AS (
                SELECT %(team)s::varchar AS name
                UNION
                SELECT alias_name
                FROM team_aliases
                WHERE team_id = %(team_id)s
                  AND source_name = 'sporttery'
                  AND confidence = 1.0
            )
            SELECT
                m.home_team_name IN (SELECT name FROM target_names) AS is_home,
                r.full_home_goals, r.full_away_goals,
                m.kickoff_time
            FROM official_matches m
            JOIN official_results r ON r.match_id = m.id
            WHERE (
                    m.home_team_name IN (SELECT name FROM target_names)
                 OR m.away_team_name IN (SELECT name FROM target_names)
            )
              AND m.kickoff_time < %(kickoff)s
              AND r.result_status IN ('final', 'confirmed')
              AND r.full_home_goals >= 0
              AND r.full_away_goals >= 0
            ORDER BY m.kickoff_time DESC
            LIMIT %(limit)s
            """,
            {
                "team": team_name,
                "team_id": team_id,
                "kickoff": before_kickoff,
                "limit": last_n,
            },
        )
        rows = cur.fetchall()

    wins, draws, losses = 0, 0, 0
    goals_for, goals_against = 0, 0
    form_chars: list[str] = []

    for is_home, fh, fa, _ in rows:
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
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "goals_for": goals_for,
        "goals_against": goals_against,
        "goal_diff": goals_for - goals_against,
        "points": wins * 3 + draws,
        "recent_form_5": "".join(form_chars[:5]),
    }

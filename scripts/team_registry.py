"""Canonical Sporttery team registry helpers.

Official match names are the identity boundary. Team codes use a stable hash
instead of a visible-name prefix so senior/youth teams cannot collide.
"""

from __future__ import annotations

import hashlib
from typing import Any

from scripts.data_catalog import get_data_source
from scripts.data_contracts import EntityKind, IdentityResolution


def resolve_team_alias(conn: Any, alias_name: str, *, source_name: str) -> IdentityResolution:
    """Read exact source-scoped aliases; preserve missing/ambiguous identity.

    Never mutate mappings, fuzzy-match a display name, or claim an as-of mapping
    revision. Existing aliases lack temporal revision history (P104).
    """
    namespace = get_data_source(source_name)["alias_namespace"]
    if namespace is None:
        raise ValueError(f"source {source_name} has no registered team-alias namespace")
    name = alias_name.strip()
    if not name:
        return IdentityResolution(EntityKind.TEAM, source_name, name, ())
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT t.id FROM teams t
            JOIN team_aliases ta ON ta.team_id = t.id
            WHERE ta.alias_name = %(alias_name)s AND ta.source_name = %(source_name)s
            ORDER BY t.id
            LIMIT 2
            """,
            {"alias_name": name, "source_name": namespace},
        )
        candidates = tuple(row[0] for row in cur.fetchall())
    return IdentityResolution(EntityKind.TEAM, source_name, name, candidates)


def official_team_code(team_name: str) -> str:
    """Return a stable collision-resistant code for one official team name."""
    normalized = team_name.strip()
    digest = hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:20]
    return f"sporttery-team:{digest}"


def store_verified_alias(cur: Any, team_id: int, source: str, name: str) -> tuple[int, int]:
    """Keep a prior identity binding. Repeat imports need no write."""
    cur.execute(
        """
        INSERT INTO team_aliases (team_id, source_name, alias_name, language, confidence, is_verified)
        VALUES (%s, %s, %s, %s, 1.0, true)
        ON CONFLICT (source_name, alias_name) DO UPDATE SET
            confidence = 1.0, is_verified = true, language = EXCLUDED.language
        WHERE team_aliases.team_id = EXCLUDED.team_id
          AND (team_aliases.is_verified IS NOT TRUE OR team_aliases.confidence IS DISTINCT FROM 1.0
               OR team_aliases.language IS DISTINCT FROM EXCLUDED.language)
        RETURNING id, (xmax = 0)
    """,
        (team_id, source, name, "zh" if source == "sporttery" else "en"),
    )
    row = cur.fetchone()
    return (1, 0) if row and row[1] else (0, int(bool(row)))


def official_alias_condition(side: str, alias: str) -> str:
    """SQL for official_matches m. Invalid or unknown supplied IDs never fall back."""
    if side not in ("home", "away") or alias not in ("t1", "t2", "a"):
        raise ValueError("invalid team join")
    key = f"NULLIF(BTRIM(m.raw_json->>'{side}TeamId'), '')"
    return f"""(({key} IS NOT NULL AND {key} ~ '^[1-9][0-9]*$'
                 AND {alias}.source_name='sporttery_id' AND {alias}.alias_name={key})
              OR ({key} IS NULL AND {alias}.source_name='sporttery'
                 AND {alias}.alias_name=BTRIM(m.{side}_team_name)))"""


OFFICIAL_TEAM_JOINS = f"""
LEFT JOIN team_aliases t1 ON {official_alias_condition("home", "t1")}
LEFT JOIN team_aliases t2 ON {official_alias_condition("away", "t2")}
"""


# Consumers use m for the current official match and l for its JC link.
JC_TEAM_JOINS = """
    LEFT JOIN team_aliases jh ON jh.source_name='sporttery_id' AND jh.alias_name=m.raw_json->>'homeTeamId'
    LEFT JOIN team_aliases ja ON ja.source_name='sporttery_id' AND ja.alias_name=m.raw_json->>'awayTeamId'
"""
JC_LINK_CONFLICT = """(
    jh.team_id IS NULL OR ja.team_id IS NULL OR jh.team_id=ja.team_id
    OR l.evidence->'team_ids' IS DISTINCT FROM jsonb_build_array(jh.team_id,ja.team_id)
    OR l.evidence->>'home_team_name'<>m.home_team_name
    OR l.evidence->>'away_team_name'<>m.away_team_name
    OR l.evidence->>'league_name'<>m.league_name
    OR (l.evidence->>'reference_kickoff')::timestamptz<>m.kickoff_time AT TIME ZONE 'Asia/Shanghai'
)"""

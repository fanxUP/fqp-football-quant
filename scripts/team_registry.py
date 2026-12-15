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

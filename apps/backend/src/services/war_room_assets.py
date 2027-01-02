"""Read only access to verified local Titan007 player photos."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
ASSET_DB = PROJECT_ROOT / "data/sources/titan007/titan007.db"


def player_asset_paths(
    player_ids: set[int] | list[int] | tuple[int, ...],
    *,
    db_path: Path | None = None,
    project_root: Path | None = None,
) -> dict[int, Path]:
    """Return verified image paths under data/images/players, if available."""
    ids = sorted({int(player_id) for player_id in player_ids if int(player_id) > 0})
    if not ids:
        return {}
    root = (project_root or PROJECT_ROOT).resolve()
    database = db_path or Path(os.getenv("FQP_TITAN_DB", str(ASSET_DB)))
    if not database.is_absolute():
        database = root / database
    database = database.resolve()
    if not database.is_file():
        return {}
    try:
        uri = database.as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=0.25) as conn:
            marks = ",".join("?" for _ in ids)
            rows = conn.execute(
                f"""select entity_id,path,bytes from assets
                where asset_type='player_photo' and entity_id in ({marks}) and status='ok'""",
                ids,
            ).fetchall()
    except sqlite3.Error, OSError:
        return {}
    allowed = (root / "data/images/players").resolve()
    result = {}
    for player_id, raw_path, size in rows:
        if not raw_path or type(size) is not int or size < 64:
            continue
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            candidate = root / candidate
        candidate = candidate.resolve()
        if not candidate.is_relative_to(allowed):
            continue
        try:
            if candidate.is_file() and candidate.stat().st_size == size:
                result[int(player_id)] = candidate
        except OSError:
            continue
    return result


def player_asset_path(
    player_id: int,
    *,
    db_path: Path | None = None,
    project_root: Path | None = None,
) -> Path | None:
    """Return one verified local player photo, if available."""
    return player_asset_paths({player_id}, db_path=db_path, project_root=project_root).get(
        player_id
    )

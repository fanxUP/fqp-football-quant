"""Populate official identities without guessing ambiguous teams or season dates."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from datetime import date, datetime
from typing import Any

from apps.backend.src.db import get_db
from scripts.team_registry import official_team_code


def _competition_code(league_name: str) -> str:
    """Build a stable code for official competitions without provider IDs."""
    digest = hashlib.sha1(league_name.strip().encode("utf-8")).hexdigest()[:12]
    return f"sporttery:{digest}"


def official_season_key(league: str, start: date, end: date) -> tuple[str, str]:
    """Keep the start date distinct and satisfy the canonical importer label contract."""
    label = str(start.year) if start.year == end.year else f"{start.year}-{end.year}"
    return f"jc:{_competition_code(league)[-12:]}:{start:%m%d}:{label}", label


def _upsert_competition_season(
    cur: Any,
    *,
    league_name: str,
    kickoff_time: datetime,
    window: tuple[date, date] | None = None,
) -> dict[str, int]:
    """Ensure an official league and its confirmed season are resolvable."""
    created = {"competitions_created": 0, "competition_seasons_created": 0}
    cur.execute(
        """
        SELECT id
        FROM competitions
        WHERE competition_name_cn = %s
        ORDER BY CASE WHEN LEFT(competition_code, 12) = 'apifootball:' THEN 0 ELSE 1 END, id
        LIMIT 1
        """,
        (league_name,),
    )
    row = cur.fetchone()
    if row:
        competition_id = row[0]
    else:
        is_cup = league_name not in LEAGUES and any(
            marker in league_name for marker in ("杯", "冠军联赛", "欧罗巴", "解放者")
        )
        cur.execute(
            """
            INSERT INTO competitions (
                competition_code, competition_name_cn, country,
                competition_type, is_cup, is_league
            )
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (competition_code) DO UPDATE SET
                competition_name_cn = EXCLUDED.competition_name_cn,
                updated_at = now()
            RETURNING id
            """,
            (
                _competition_code(league_name),
                league_name,
                _infer_country("", league_name),
                "cup" if is_cup else "league",
                is_cup,
                not is_cup,
            ),
        )
        row = cur.fetchone()
        if not row:
            return created
        competition_id = row[0]
        created["competitions_created"] = 1

    if window is None or not window[0] <= kickoff_time.date() <= window[1]:
        return created
    start, end = window
    season_code, title = official_season_key(league_name, start, end)
    cur.execute("SELECT id FROM seasons WHERE season_code = %s LIMIT 1", (season_code,))
    row = cur.fetchone()
    if row:
        season_id = row[0]
    else:
        cur.execute(
            """
            INSERT INTO seasons (
                season_code, season_name, start_date, end_date, is_current
            )
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (season_code) DO UPDATE SET updated_at = now()
            RETURNING id
            """,
            (
                season_code,
                title,
                start,
                end,
                start <= date.today() <= end,
            ),
        )
        row = cur.fetchone()
        if not row:
            return created
        season_id = row[0]

    cur.execute(
        """
        INSERT INTO competition_seasons (competition_id, season_id)
        VALUES (%s, %s)
        ON CONFLICT (competition_id, season_id) DO NOTHING
        RETURNING id
        """,
        (competition_id, season_id),
    )
    if cur.fetchone():
        created["competition_seasons_created"] = 1
    return created


# JC leagueId, country, verified season bounds from the 2026-12-19 league responses.
LEAGUES = {
    "英格兰冠军联赛": ("20", "England", ("2026-08-14", "2027-05-30")),
    "英格兰超级联赛": ("25", "England", ("2026-08-21", "2027-05-31")),
    "澳大利亚超级联赛": ("2", "Australia", None),
    "葡萄牙超级联赛": ("55", "Portugal", None),
}


def _windows(cur: Any, league: str) -> list[tuple[date, date]]:
    cur.execute(
        """SELECT DISTINCT season_start_date, season_end_date
                   FROM official_event_season_retention WHERE league_name=%s""",
        (league,),
    )
    return list(cur.fetchall())


def season_window(
    rows: list[tuple[date, date]], league: str, day: date
) -> tuple[date, date] | None:
    if rows:
        hits = [(start, end) for start, end in rows if start and end and start <= day <= end]
        return hits[0] if len(hits) == 1 else None
    if league in LEAGUES:
        bounds = LEAGUES[league][2]
        if bounds:
            start, end = map(date.fromisoformat, bounds)
            if start <= day <= end:
                return start, end
    return None


def populate_cursor(
    cur: Any,
    *,
    upcoming: bool = False,
    source_ids: list[str] | None = None,
    match_id: int | None = None,
) -> dict[str, Any]:
    result = dict.fromkeys(
        [
            "teams_created",
            "aliases_created",
            "leagues_created",
            "competitions_created",
            "competition_seasons_created",
            "ambiguous_teams",
            "invalid_sides",
        ],
        0,
    )
    scope = (
        "WHERE sale_status='selling' AND kickoff_time > (now() AT TIME ZONE 'Asia/Shanghai')"
        if upcoming
        else ""
    )
    if match_id is not None:
        if upcoming or source_ids is not None:
            raise ValueError("Choose a single match scope")
        scope = "WHERE id = %s AND kickoff_time > (now() AT TIME ZONE 'Asia/Shanghai')"
    if source_ids is not None:
        if upcoming:
            raise ValueError("Choose a single match scope")
        scope = "WHERE source_match_id = ANY(%s)"
    cur.execute(
        f"""SELECT home_team_name,away_team_name,league_name,kickoff_time,
                    raw_json->>'homeTeamId',raw_json->>'awayTeamId',raw_json->>'leagueId'
                    FROM official_matches {scope} ORDER BY id""",
        (match_id,) if match_id is not None else (source_ids,) if source_ids is not None else None,
    )
    names: dict[str, set[str]] = defaultdict(set)
    ids: dict[str, set[str]] = defaultdict(set)
    countries: dict[str, set[str]] = defaultdict(set)
    fixtures = set()
    legacy = set()
    for home, away, league, kt, hid, aid, lid in cur.fetchall():
        if league in LEAGUES and lid and lid != LEAGUES[league][0]:
            result["invalid_sides"] += 2
            continue
        if league and kt:
            fixtures.add((league, kt))
        if hid and hid == aid:
            result["invalid_sides"] += 2
            continue
        for label, key in ((home, hid), (away, aid)):
            name = (label or "").strip()
            key = (key or "").strip()
            if not name or (key and not re.fullmatch("[1-9][0-9]{0,63}", key)):
                result["invalid_sides"] += 1
                continue
            countries[name].add(_infer_country(name, league or ""))
            if key:
                ids[name].add(key)
                names[key].add(name)
            else:
                legacy.add(name)

    cur.execute(
        "SELECT source_name,alias_name,team_id FROM team_aliases WHERE source_name IN ('sporttery','sporttery_id')"
    )
    aliases = {(src, key): tid for src, key, tid in cur.fetchall()}
    cur.execute("SELECT BTRIM(team_name_cn),id FROM teams")
    known: dict[str, set[int]] = defaultdict(set)
    for label, tid in cur.fetchall():
        known[label].add(tid)
    for key, labels in sorted(names.items()) + [
        ("", {name}) for name in sorted(legacy - ids.keys())
    ]:
        name = min(labels)
        if len(labels) > 1 or len(ids[name]) > 1:
            result["ambiguous_teams"] += 1
            continue
        tid = aliases.get(("sporttery_id", key)) if key else aliases.get(("sporttery", name))
        if tid is None and key and (known[name] or ("sporttery", name) in aliases):
            # A pre-existing name alone is insufficient evidence for an ID binding.
            result["ambiguous_teams"] += 1
            continue
        if tid is None and known[name]:
            if len(known[name]) != 1:
                result["ambiguous_teams"] += 1
                continue
            tid = next(iter(known[name]))
        if tid is None:
            country = next(iter(countries[name])) if len(countries[name]) == 1 else "Unknown"
            cur.execute(
                """INSERT INTO teams(team_code,team_name_cn,short_name,country)
                VALUES (%s,%s,%s,%s) ON CONFLICT (team_code) DO NOTHING RETURNING id""",
                (official_team_code("jc:" + key if key else name), name, name[:8], country),
            )
            row = cur.fetchone()
            if not row:
                result["ambiguous_teams"] += 1
                continue
            tid = row[0]
            result["teams_created"] += 1
        for src, value in (("sporttery_id", key), ("sporttery", name)):
            if not value or (src, value) in aliases:
                continue
            if src == "sporttery" and known[name] - {tid}:
                continue
            cur.execute(
                """INSERT INTO team_aliases(team_id,source_name,alias_name,language,confidence)
                VALUES (%s,%s,%s,%s,1.0) ON CONFLICT (source_name,alias_name) DO NOTHING RETURNING id""",
                (tid, src, value, "zh" if src == "sporttery" else None),
            )
            if cur.fetchone():
                result["aliases_created"] += 1
    seen: set[str | tuple[str, tuple[date, date] | None]] = set()
    windows: list[tuple[date, date]] = []
    for league, kt in sorted(fixtures):
        if league not in seen:
            cur.execute(
                """INSERT INTO leagues(canonical_name,country) VALUES (%s,%s)
                ON CONFLICT (canonical_name) DO NOTHING RETURNING id""",
                (league, _infer_country("", league)),
            )
            result["leagues_created"] += int(bool(cur.fetchone()))
            seen.add(league)
            windows = _windows(cur, league)
        window = season_window(windows, league, kt.date())
        if (league, window) in seen:
            continue
        seen.add((league, window))
        for metric, count in _upsert_competition_season(
            cur, league_name=league, kickoff_time=kt, window=window
        ).items():
            result[metric] += count
    return result


def populate_all(*, upcoming: bool = False, match_id: int | None = None) -> dict[str, Any]:
    with get_db() as conn:
        with conn.cursor() as cur:
            result = populate_cursor(cur, upcoming=upcoming, match_id=match_id)
        conn.commit()
    return result


def _infer_country(team_name: str, league_name: str) -> str:
    """Infer country from known team/league mappings.

    This is a best-effort mapping for World Cup national teams.
    For club teams, the league_name helps infer the country.
    """
    # Known national team → country mapping (World Cup 2026)
    national_teams: dict[str, str] = {
        "比利时": "Belgium",
        "塞内加尔": "Senegal",
        "美国": "United States",
        "波黑": "Bosnia and Herzegovina",
        "西班牙": "Spain",
        "奥地利": "Austria",
        "葡萄牙": "Portugal",
        "克罗地亚": "Croatia",
        "瑞士": "Switzerland",
        "阿尔及利亚": "Algeria",
        "澳大利亚": "Australia",
        "埃及": "Egypt",
        "阿根廷": "Argentina",
        "佛得角": "Cape Verde",
        "哥伦比亚": "Colombia",
        "加纳": "Ghana",
    }
    if team_name in national_teams:
        return national_teams[team_name]

    if league_name in LEAGUES:
        return LEAGUES[league_name][1]
    # For club teams, use league country mapping
    league_country: dict[str, str] = {
        "英超": "England",
        "英冠": "England",
        "西甲": "Spain",
        "德甲": "Germany",
        "意甲": "Italy",
        "法甲": "France",
        "荷甲": "Netherlands",
        "葡超": "Portugal",
        "日职": "Japan",
        "韩职": "South Korea",
        "韩国职业联赛": "South Korea",
        "瑞典超级联赛": "Sweden",
        "挪威超级联赛": "Norway",
        "芬兰超级联赛": "Finland",
        "澳超": "Australia",
        "世界杯": "International",
        "欧洲杯": "Europe",
    }
    if league_name in league_country:
        return league_country[league_name]

    return "Unknown"


if __name__ == "__main__":
    result = populate_all()
    print(f"Teams created:       {result['teams_created']}")
    print(f"Aliases created:     {result['aliases_created']}")
    print(f"Leagues created:     {result['leagues_created']}")
    print(f"Competitions:        {result['competitions_created']}")
    print(f"Competition seasons: {result['competition_seasons_created']}")

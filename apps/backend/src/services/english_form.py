"""Read published English league results in Beijing time for match overview."""

from __future__ import annotations

from datetime import datetime, timedelta

from scripts.english_fixture_history import TEAM_FORM_FIXTURES


def room_history(cur, match_id, home, away, before):
    from scripts.english_analysis import analyze, fixtures, with_cross_results

    teams = (home, away)
    base = fixtures(cur, include_odds=False, room={"match": match_id, "teams": teams})
    target = next((x for x in base if x["official_id"] == match_id), None)
    if not target or (target["home"], target["away"]) != teams or not target["timing_verified"]:
        return None
    history = with_cross_results(cur, base, teams=teams)
    labels = {"36": "英格兰超级联赛", "37": "英格兰冠军联赛"}
    # Form uses start + 3h. Analysis independently respects reviewed kickoff ranges.
    shared = [
        (
            x["kickoff"],
            x["home_name"],
            x["away_name"],
            x["hg"],
            x["ag"],
            labels.get(x["source_competition_id"], x["source_competition_id"]),
            x["home"],
            x["away"],
            x["official_id"],
            x["titan"],
            x["start"] + timedelta(hours=3),
        )
        for x in history
        if "official_id" in x
        and x["timing_verified"]
        and (x["home"] in teams or x["away"] in teams)
    ]
    return split_history(shared, match_id, home, away, before), analyze(
        history, target, before, form_only=True
    )


def english_form(cur, match_id, home, away, before, *, room_analysis=None):
    """Return None for installations without published league history."""
    cur.execute("""
        SELECT to_regclass('football_history_matches') IS NOT NULL
           AND to_regclass('football_history_batches') IS NOT NULL
           AND to_regclass('football_team_source_links') IS NOT NULL
           AND to_regclass('football_fixture_source_links') IS NOT NULL
           AND to_regclass('league_reference_batches') IS NOT NULL
           AND to_regclass('league_reference_fixtures') IS NOT NULL
    """)
    if not cur.fetchone()[0]:
        return None
    if room_analysis is not None:
        combined = room_history(cur, match_id, home, away, before)
        if combined:
            room_analysis.update(combined[1])
            return combined[0]
    # When the target has a shared identity, use the same league history as
    # the feature job. Older installations may still lack these bindings.
    cur.execute(
        f"""SELECT kickoff,home_name,away_name,hg,ag,
               CASE source_competition_id WHEN '36' THEN '英格兰超级联赛' WHEN '37' THEN '英格兰冠军联赛' ELSE source_competition_id END,
               home,away,official_id,titan,start + interval '3 hours'
            FROM ({TEAM_FORM_FIXTURES}) history
            WHERE timing_verified AND (home IN %(teams)s OR away IN %(teams)s)
            ORDER BY start DESC, titan DESC""",
        {"teams": (home, away)},
    )
    shared = cur.fetchall()
    if any(row[8] == match_id for row in shared):
        return split_history(shared, match_id, home, away, before)
    # Select revisions before filtering by status or time. Otherwise a postponed
    # match could reappear from an older publication as a finished match.
    cur.execute(
        """
        WITH teams AS (
            SELECT source_team_id, team_id FROM football_team_source_links
            WHERE source_name='titan007' AND id_system='league_team'
        ), revisions AS (
            SELECT DISTINCT ON (h.source_match_id) h.*
            FROM football_history_matches h
            JOIN football_history_batches b ON b.id=h.batch_id
            WHERE b.state='published' AND b.source_name='titan007'
              AND h.source_competition_id IN (36,37)
            ORDER BY h.source_match_id, b.imported_at DESC, b.id DESC
        ), publications AS (
            SELECT DISTINCT ON (competition_season_id) imported_at, quality, raw_payload
            FROM league_reference_batches
            WHERE source_name='titan007' AND state='published'
            ORDER BY competition_season_id,source_as_of DESC NULLS LAST,imported_at DESC,id DESC
        ), supplements AS (
            SELECT item.key AS mid, p.imported_at AT TIME ZONE 'Asia/Shanghai' AS published,
                   item.value->'officialMatch'->>'id' AS official_id,
                   p.raw_payload->>'history_batch' AS history_batch
            FROM publications p CROSS JOIN LATERAL jsonb_each(p.quality->'details') item
            WHERE item.value->>'officialResult'='true'
              AND item.value->'officialMatch'->>'verification'='verified'
        ), links AS (
            SELECT t.source_match_id, m.id
            FROM football_fixture_source_links t
            JOIN football_fixture_source_links j USING (fixture_id)
            JOIN official_matches m ON m.source_match_id=j.source_match_id
            WHERE t.source_name='titan007' AND t.id_system='matchId'
              AND j.source_name='sporttery' AND j.id_system='jc.matchId'
              AND m.sport_type='football' AND m.raw_json->>'source' IS DISTINCT FROM '500.com'
        )
        SELECT h.kickoff_at AT TIME ZONE 'Asia/Shanghai', h.home_name, h.away_name,
               CASE WHEN h.match_status='finished' THEN h.home_goals ELSE r.full_home_goals END,
               CASE WHEN h.match_status='finished' THEN h.away_goals ELSE r.full_away_goals END,
               CASE h.source_competition_id WHEN 36 THEN '英格兰超级联赛' WHEN '37' THEN '英格兰冠军联赛' ELSE source_competition_id END,
               a.team_id, b.team_id, COALESCE(h.official_match_id,l.id), h.source_match_id,
               GREATEST(h.kickoff_at AT TIME ZONE 'Asia/Shanghai', m.kickoff_time) + interval '3 hours',
               CASE WHEN h.match_status <> 'finished' THEN GREATEST(r.updated_at,s.published) END
        FROM revisions h
        JOIN teams a ON a.source_team_id=h.source_home_team_id::text
        JOIN teams b ON b.source_team_id=h.source_away_team_id::text
        LEFT JOIN links l ON l.source_match_id=h.source_match_id::text
        LEFT JOIN official_matches m ON m.id=COALESCE(h.official_match_id,l.id)
        LEFT JOIN supplements s ON s.mid=h.source_match_id::text
            AND s.official_id=m.id::text AND s.history_batch=h.batch_id::text
        LEFT JOIN official_results r ON r.match_id=m.id AND r.result_status='confirmed'
            AND m.kickoff_time < %(before)s AND r.updated_at IS NOT NULL
            AND r.updated_at <= %(before)s
        WHERE a.team_id IN %(teams)s OR b.team_id IN %(teams)s
        ORDER BY h.kickoff_at DESC, h.source_match_id DESC
    """,
        {"teams": (home, away), "before": before},
    )
    rows = cur.fetchall()
    espn = [row for row in shared if len(row) > 9 and str(row[9]).startswith("espn:")]
    if not rows:
        rows = espn
    else:
        rows.extend(espn)
    if not rows or not {home, away}.issubset({team for r in rows for team in r[6:8]}):
        return None
    return split_history(
        sorted(rows, key=lambda row: row[0], reverse=True), match_id, home, away, before
    )


def split_history(rows, match_id, home, away, before):
    """Rows arrive newest first. A linked fixture can have two kickoff times."""
    meetings = []
    form = {home: [], away: []}
    for row in rows:
        if row[8] == match_id:
            before = min(before, row[0])
    seen = set()
    for row in rows:
        kickoff, _, _, x, y, _, a, b, official, source = row[:10]
        # Apply the earlier target cutoff after resolving both kickoff times.
        if len(row) > 10 and row[10] is not None and row[10] >= before:
            continue
        if any(bound is not None and bound > before for bound in row[11:]):
            continue
        if kickoff >= before or official == match_id or a == b:
            continue
        if str(source) == "2798225" and (
            kickoff != datetime(2026, 2, 18, 3, 45)
            or tuple(row[1:5]) != ("查尔顿", "朴茨茅斯", 1, 3)
            or official is not None
        ):
            continue
        if x is None or y is None or min(x, y) < 0:
            continue
        key = ("official", official) if official is not None else ("titan007", source)
        if key in seen:
            continue
        seen.add(key)
        if {a, b} == {home, away}:
            meetings.append((*row[:6], a == home))
        for team in (a, b):
            if team in form and len(form[team]) < 5:
                form[team].append((*row[:6], a == team))
    return meetings, form

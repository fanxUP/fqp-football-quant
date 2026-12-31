"""Published English league history shared by strict audit and score-only simulation."""

import csv
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from psycopg2.extras import RealDictCursor

from scripts.training_manifest import OFFICIAL_TIMEZONE

EPL = {13: 380, 14: 380, 15: 380}
CHAMPIONSHIP = {16: 557, 17: 557, 18: 552}

# Both uses require the same verified identity, published reference and score.
# Unlinked league fixtures retain their own identifiers and are never JC rows.
HISTORY_CTE = """WITH fixtures AS (
            SELECT f.source_match_id AS fixture, f.batch_id, b.source_season AS season,
                b.source_competition_id AS competition, f.round_id, h.home_name,h.away_name,
                f.home_goals, f.away_goals, h.official_match_id AS original_official,
                h.source_metadata->>'score_scope' AS score_scope, h.source_updated_at, h.source_metadata->>'source_acquired_at' AS source_acquired_at,
                h.source_metadata->>'published_at' AS source_published_at,
                f.kickoff, f.home_team_id AS home, f.away_team_id AS away,
                b.imported_at AS reference_imported_at,
                greatest(b.imported_at, th.created_at, ta.created_at) AS mapped_at,
                f.status='finished' AND f.home_goals IS NOT NULL
                AND f.away_goals IS NOT NULL AS confirmed,
                h.match_status='finished' AND h.home_goals IS NOT NULL AND h.away_goals IS NOT NULL AS original_score,
                CASE WHEN detail->'officialMatch'->>'verification'='verified'
                     THEN (detail->'officialMatch'->>'id')::bigint END AS official
            FROM league_reference_fixtures f
            JOIN league_reference_batches b ON b.id=f.batch_id
            CROSS JOIN LATERAL (SELECT b.quality->'details'->f.source_match_id AS detail) d
            JOIN football_history_matches h ON h.source_match_id::text=f.source_match_id
                AND h.batch_id=3 AND h.source_competition_id::text=b.source_competition_id
                AND h.source_season=b.source_season AND h.kickoff_at=f.kickoff
            JOIN football_history_batches hb ON hb.id=h.batch_id AND hb.state='published'
                AND hb.source_name=b.source_name
            JOIN football_team_source_links th ON th.source_name=b.source_name AND th.id_system='league_team'
                AND th.source_team_id=h.source_home_team_id::text AND th.team_id=f.home_team_id
            JOIN football_team_source_links ta ON ta.source_name=b.source_name AND ta.id_system='league_team'
                AND ta.source_team_id=h.source_away_team_id::text AND ta.team_id=f.away_team_id
            WHERE b.state='published' AND b.source_name='titan007'
                AND b.source_competition_id=CASE WHEN b.id<=15 THEN '36' ELSE '37' END
                AND b.raw_payload->>'history_batch'='3' AND b.id=ANY(%s)
                AND ((f.status=h.match_status AND f.home_goals IS NOT DISTINCT FROM h.home_goals
                      AND f.away_goals IS NOT DISTINCT FROM h.away_goals)
                  OR (f.status='finished' AND h.match_status<>'finished'
                      AND detail->>'officialResult'='true'
                      AND detail->'officialMatch'->>'verification'='verified'))
        ), verified AS (
        SELECT f.*, facts.model_eligible AS fact_eligible,
          m.kickoff_time AT TIME ZONE 'Asia/Shanghai' AS official_kickoff
        FROM fixtures f LEFT JOIN official_matches m ON m.id=f.official
        LEFT JOIN official_results r ON r.match_id=m.id
        LEFT JOIN football_fixture_result_facts facts ON facts.source_name='sporttery'
            AND facts.id_system='jc.matchId' AND facts.source_match_id=m.source_match_id
        LEFT JOIN team_aliases ah ON ah.source_name='sporttery_id' AND ah.is_verified
            AND ah.alias_name=m.raw_json->>'homeTeamId'
        LEFT JOIN team_aliases aa ON aa.source_name='sporttery_id' AND aa.is_verified
            AND aa.alias_name=m.raw_json->>'awayTeamId'
        WHERE (f.original_official IS NULL OR f.original_official=f.official)
          AND (f.official IS NULL OR (m.match_status='Settled' AND r.result_status='confirmed'
            AND ah.team_id=f.home AND aa.team_id=f.away
            AND r.full_home_goals=f.home_goals AND r.full_away_goals=f.away_goals))
)"""


def validate_batches(rows, expected):
    official_ids = [r["official"] for r in rows if r["official"] is not None]
    if (
        Counter(r["batch_id"] for r in rows) != expected
        or len({r["fixture"] for r in rows}) != len(rows)
        or len(set(official_ids)) != len(official_ids)
    ):
        raise ValueError("英超或英冠批次、身份或比分已变，请重新核查 A")
    return official_ids


@dataclass(frozen=True)
class Game:
    mid: int  # Titan matchId, never an official_matches primary key.
    league: int
    season: str
    home: int
    away: int
    kickoff: datetime
    goals: tuple[int, int] | None
    batch: int
    alternate: datetime | None = None
    finished_at: datetime | None = None
    exclusion: str | None = None
    supplement: bool = False

    def __post_init__(self):
        if (
            self.league not in (36, 37)
            or self.home == self.away
            or any(
                type(value) is not int or value <= 0
                for value in (self.mid, self.home, self.away, self.batch)
            )
        ):
            raise ValueError("Invalid match or team identity")
        if any(
            t.utcoffset() is None
            for t in (self.kickoff, self.alternate, self.finished_at)
            if t is not None
        ):
            raise ValueError("Timezone required")
        if self.finished_at and self.finished_at <= max(
            self.kickoff, self.alternate or self.kickoff
        ):
            raise ValueError("Finish must follow kickoff")
        if self.goals is not None and (
            len(self.goals) != 2 or any(type(g) is not int or g < 0 for g in self.goals)
        ):
            raise ValueError("Invalid full-time score")

    @property
    def decision(self):
        return min(self.kickoff, self.alternate or self.kickoff) - timedelta(hours=2)

    @property
    def release(self):
        # Mirrors the standings estimate for regular fixtures. Never write it as an observation.
        return self.finished_at or max(self.kickoff, self.alternate or self.kickoff) + timedelta(
            hours=3
        )


def timing_reviews():
    path = Path(__file__).resolve().parents[1] / "configs/titan007/english_history_timing.csv"
    reviews = {}
    with path.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            mid = row["match_id"]
            if mid in reviews or row["review"] not in {"kickoff_range", "unverified_replay"}:
                raise ValueError("Invalid historical timing review")
            times = [
                datetime.strptime(row[key], "%Y-%m-%d %H:%M").replace(tzinfo=OFFICIAL_TIMEZONE)
                for key in ("titan_beijing", "sporttery_beijing")
            ]
            reviews[mid] = (*times, row["review"])
    if Counter(r[2] for r in reviews.values()) != {"kickoff_range": 20, "unverified_replay": 1}:
        raise ValueError("Incomplete timing review for reference batches 13–18")
    return reviews


def to_game(row, reviews):
    key = row["fixture"]
    start = row["kickoff"]
    reason = alternate = None
    official = row["official_kickoff"]
    if key in reviews:
        expected, other, kind = reviews[key]
        if expected != start or (official and official != other):
            raise ValueError(f"Timing evidence changed for {key}")
        if kind == "unverified_replay":
            reason = kind
        else:
            alternate = other
    elif official and official != start:
        reason = "unreviewed_kickoff"
    if row["round_id"] == "playoff":
        reason = "playoff"
    elif row["fact_eligible"] is False:
        reason = "ineligible_fact"
    elif row["score_scope"] != "source_reported_full_match":
        reason = "unknown_scope"
    return Game(
        mid=int(key),
        league=int(row["competition"]),
        season=row["season"],
        home=row["home"],
        away=row["away"],
        kickoff=start,
        alternate=alternate,
        goals=(row["home_goals"], row["away_goals"]) if row["confirmed"] else None,
        batch=row["batch_id"],
        exclusion=reason,
        supplement=bool(row["confirmed"] and not row["original_score"]),
    )


def load_games(conn):
    expected = EPL | CHAMPIONSHIP
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""{HISTORY_CTE}
            SELECT fixture,batch_id,competition,season,round_id,home,away,kickoff,
                   confirmed,original_score,home_goals,away_goals,score_scope,
                   official,official_kickoff,fact_eligible
            FROM verified ORDER BY kickoff,fixture""",
            (list(expected),),
        )
        rows = cur.fetchall()
    validate_batches(rows, expected)
    reviews = timing_reviews()
    if not reviews.keys() <= {row["fixture"] for row in rows}:
        raise ValueError("Missing reviewed fixture")
    regular = [
        (r["competition"], r["season"], r["home"], r["away"])
        for r in rows
        if r["round_id"] != "playoff"
    ]
    if len(set(regular)) != len(regular):
        raise ValueError("Duplicate regular fixture")
    return [to_game(row, reviews) for row in rows]

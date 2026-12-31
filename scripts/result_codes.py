"""Normalization for official and legacy ticket result codes."""

from __future__ import annotations

from typing import Any

from scripts.closing_market import live_quote_sql

EXACT_SCORE_OPTIONS = frozenset(
    {
        "1:0",
        "2:0",
        "2:1",
        "3:0",
        "3:1",
        "3:2",
        "4:0",
        "4:1",
        "4:2",
        "5:0",
        "5:1",
        "5:2",
        "0:0",
        "1:1",
        "2:2",
        "3:3",
        "0:1",
        "0:2",
        "1:2",
        "0:3",
        "1:3",
        "2:3",
        "0:4",
        "1:4",
        "2:4",
        "0:5",
        "1:5",
        "2:5",
    }
)
_OTHER_SCORE_OPTIONS = {"other_h", "other_d", "other_a"}


def normalize_result(play_type: str, value: Any) -> str | None:
    """Normalize official H/D/A-style values to canonical ticket codes."""
    if value is None:
        return None
    raw = str(value).strip()
    result_codes = {"H": "3", "h": "3", "D": "1", "d": "1", "A": "0", "a": "0"}
    if play_type in {"spf", "rqspf"}:
        return result_codes.get(raw, raw)
    if play_type == "bqc" and len(raw) == 2:
        return "".join(result_codes.get(ch, ch) for ch in raw)
    if play_type == "bqc":
        compact = raw.replace("/", "").replace("-", "").replace(" ", "")
        if len(compact) == 2:
            return "".join(result_codes.get(ch, ch) for ch in compact)
    if play_type == "bf":
        return raw.replace("-", ":").replace(" ", "")
    if play_type == "zjq" and raw in {"7+", "7plus", "7以上"}:
        return "7"
    return raw


def official_result_option(play_type: str, value: Any) -> str | None:
    """Map a published outcome to the official winning option."""
    result = normalize_result(play_type, value)
    if not result:
        return None
    if play_type == "zjq":
        return str(min(int(result), 7)) if result.isascii() and result.isdigit() else None
    if play_type == "bf" and result not in EXACT_SCORE_OPTIONS | _OTHER_SCORE_OPTIONS:
        scores = result.split(":")
        if len(scores) != 2 or any(not score.isascii() or not score.isdigit() for score in scores):
            return None
        home, away = map(int, scores)
        exact = f"{home}:{away}"
        if exact in EXACT_SCORE_OPTIONS:
            return exact
        return "other_h" if home > away else "other_a" if home < away else "other_d"
    return result


def odds_option_sql(play: str, option: str) -> str:
    """Translate model result codes to the official odds feed's H/D/A keys."""
    return f"""CASE WHEN {play} IN ('spf', 'rqspf') THEN CASE {option}
        WHEN '3' THEN 'h' WHEN '1' THEN 'd' WHEN '0' THEN 'a' ELSE {option} END
        ELSE {option} END"""


def rqspf_result_sql(home: str, away: str, handicap: str) -> str:
    return f"""CASE
        WHEN {home} IS NULL OR {away} IS NULL OR {handicap} IS NULL THEN NULL
        WHEN {home} + {handicap} > {away} THEN '3'
        WHEN {home} + {handicap} = {away} THEN '1'
        ELSE '0' END"""


def score_result_sql(score: str) -> str:
    """Bucket published scores while retaining legacy compact option codes."""
    exact_options = ", ".join(f"'{option}'" for option in sorted(EXACT_SCORE_OPTIONS))
    normalized = f"REPLACE(REPLACE({score}, '-', ':'), ' ', '')"
    return f"""CASE
        WHEN {normalized} IN ({exact_options}) THEN {normalized}
        WHEN {normalized} ~ '^[0-9]+:[0-9]+$' THEN CASE
            WHEN split_part({normalized}, ':', 1)::numeric >
                 split_part({normalized}, ':', 2)::numeric THEN 'other_h'
            WHEN split_part({normalized}, ':', 1)::numeric <
                 split_part({normalized}, ':', 2)::numeric THEN 'other_a'
            ELSE 'other_d' END
        ELSE {normalized} END"""


def total_goals_result_sql(goals: str) -> str:
    return f"""CASE
        WHEN {goals}::text IN ('7+', '7plus', '7以上') THEN '7'
        WHEN {goals}::text ~ '^[0-9]+$' THEN LEAST({goals}::numeric, 7)::text
        ELSE NULL END"""


def recorded_handicap_matches_sql(prediction: str, quote: str) -> str:
    """Reject a quote that contradicts the line recorded by the model."""
    metadata = f"{prediction}.uncertainty_reason->'handicap'"
    return f"""CASE WHEN jsonb_typeof({metadata}) = 'number'
        THEN ({metadata})::numeric = {quote}.handicap ELSE true END"""


def prediction_handicap_quote_join_sql(prediction: str, *, strict: bool = False) -> str:
    """Use the bound quote, or a point-in-time quote for legacy unbound RQSPF predictions."""
    return f"""
        LEFT JOIN official_odds_snapshots bound_rq
          ON {prediction}.play_type = 'rqspf'
         AND bound_rq.id = {prediction}.odds_snapshot_id
         AND bound_rq.match_id = {prediction}.match_id
         AND bound_rq.play_type = {prediction}.play_type
         AND {odds_option_sql("bound_rq.play_type", "bound_rq.option_code")} =
             {odds_option_sql(f"{prediction}.play_type", f"{prediction}.option_code")}
         AND bound_rq.snapshot_time <= {prediction}.predict_time
              {"AND " + live_quote_sql("bound_rq", prediction) if strict else ""}
         AND ({recorded_handicap_matches_sql(prediction, "bound_rq")})
        LEFT JOIN LATERAL (
            SELECT odds.handicap, odds.sp_value
            FROM official_odds_snapshots odds
            WHERE {prediction}.play_type = 'rqspf'
              AND {prediction}.odds_snapshot_id IS NULL
              AND odds.match_id = {prediction}.match_id
              AND odds.play_type = 'rqspf'
              AND odds.option_code IN (
                  {prediction}.option_code,
                  {odds_option_sql(f"{prediction}.play_type", f"{prediction}.option_code")}
              )
              AND odds.snapshot_time <= {prediction}.predict_time
              {"AND " + live_quote_sql("odds", prediction) if strict else ""}
            ORDER BY odds.snapshot_time DESC, odds.id DESC
            LIMIT 1
        ) legacy_rq ON ({recorded_handicap_matches_sql(prediction, "legacy_rq")})
    """

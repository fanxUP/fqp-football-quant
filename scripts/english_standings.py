"""Regular-season results and reviewed Championship sanctions (docs/league-center.md)."""

from datetime import timedelta
from zoneinfo import ZoneInfo

# Titan league_team ID, UK effective date (None = season opening), points, reason.
# Source totals have no timeline. Never backfill them into historical tables.
SANCTIONS = {
    "2024-2025": [(51, None, 2, "转会款逾期")],
    "2025-2026": [
        (336, "2025-10-24", 12, "进入破产管理"),
        (336, "2025-12-01", 6, "违反付款义务"),
        (59, "2026-02-05", 6, "违反盈利与可持续性规则"),
        (18, "2026-04-24", 2, "亏损超限"),
    ],
    "2026-2027": [(30, None, 4, "违规观察对手训练")],
}


def reviewed_deductions(batch, fixtures, before):
    if batch["source_competition_id"] != "37":
        return {}
    events = SANCTIONS.get(batch["source_season"])
    if not events:
        return {}
    # Resolve the original source IDs through this immutable batch.
    local = {str(r["source_match_id"]): r["home_team_id"] for r in fixtures}
    mapping = {}
    for r in batch["raw_payload"]["fixtures"]:
        source = int(r["home_source_id"])
        team = local.get(str(r["source_id"]))
        if team is None or mapping.setdefault(source, team) != team:
            raise LookupError("扣分球队映射不一致")
    if len(set(mapping.values())) != len(mapping):
        raise LookupError("扣分球队映射重复")
    opening = min(r["kickoff"] for r in fixtures if r["round_id"] != "playoff" and r["kickoff"])
    day = before.astimezone(ZoneInfo("Europe/London")).date().isoformat() if before else None
    applied = {}
    for source, date, points, reason in events:
        if before and (day <= date if date else before < opening):
            continue
        if source not in mapping:
            raise LookupError("缺少扣分球队")
        applied.setdefault(mapping[source], []).append(
            (points, f"{date or '赛季开始'} {reason}扣{points}分")
        )
    return applied


def _row(team, games):
    outcomes = ["W" if x > y else "L" if x < y else "D" for x, y in games]
    gf = sum(x for x, _ in games)
    ga = sum(y for _, y in games)
    won, drawn = outcomes.count("W"), outcomes.count("D")
    return dict(
        team=team,
        played=len(games),
        won=won,
        drawn=drawn,
        lost=outcomes.count("L"),
        goalsFor=gf,
        goalsAgainst=ga,
        goalDifference=gf - ga,
        points=3 * won + drawn,
        form=outcomes[-5:] or None,
        note=None,
    )


def _rank(rows):
    def key(row):
        return row["points"], row["goalDifference"], row["goalsFor"]

    rows.sort(key=lambda row: row["team"]["id"])
    rows.sort(key=key, reverse=True)
    for i, row in enumerate(rows):
        row["rank"] = rows[i - 1]["rank"] if i and key(row) == key(rows[i - 1]) else i + 1
    return rows


def historical_fixtures(batch, fixtures, before):
    """Keep the schedule intact but withhold official supplements until publication."""
    if before is None or before >= batch["imported_at"]:
        return fixtures
    details = batch["quality"]["details"]
    return [
        dict(row, status="scheduled", home_goals=None, away_goals=None)
        if details[str(row["source_match_id"])]["officialResult"]
        else row
        for row in fixtures
    ]


def calculate(teams, fixtures, before=None, *, deductions=None):
    regular = [r for r in fixtures if r["round_id"] != "playoff"]
    pairs = {(r["home_team_id"], r["away_team_id"]) for r in regular}
    if len(regular) != len(pairs) or pairs != {(h, a) for h in teams for a in teams if h != a}:
        raise LookupError("常规赛对阵缺失或重复，无法生成积分榜")
    games = {scope: {tid: [] for tid in teams} for scope in ("all", "home", "away")}
    played = []
    for r in regular:
        if r["status"] != "finished":
            continue
        x, y = r["home_goals"], r["away_goals"]
        if None in (r["kickoff"], x, y):
            raise LookupError("已完赛比赛缺少时间或比分")
        if before and r.get("eligibility_kickoff", r["kickoff"]) + timedelta(hours=3) > before:
            continue
        played.append(r)
    for r in sorted(played, key=lambda r: (r["kickoff"], r["source_match_id"])):
        x, y = r["home_goals"], r["away_goals"]
        for side, score in (("home", (x, y)), ("away", (y, x))):
            tid = r[side + "_team_id"]
            games["all"][tid].append(score)
            games[side][tid].append(score)
    games["form"] = {tid: results[-5:] for tid, results in games["all"].items()}
    tables = {}
    for scope, records in games.items():
        rows = [_row(teams[tid], results) for tid, results in records.items()]
        if scope == "all" and deductions:
            for row in rows:
                events = deductions.get(row["team"]["id"])
                if events:
                    row["points"] -= sum(points for points, _ in events)
                    row["note"] = "；".join(note for _, note in events)
        tables[scope] = _rank(rows)
    return played, tables

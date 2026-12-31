"""英超、英冠的竞彩赛果身份校验。缓存中的候选不能替代官方开球时间。"""

from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import NamedTuple
from zoneinfo import ZoneInfo

from scripts.result_status import is_void_official_result

# 下标是竞彩的 leagueId，不是联赛资料库的 uniformLeagueId。
LEAGUES = {25: 36, 20: 37}
NAMES = {36: ("英超", "英格兰超级联赛"), 37: ("英冠", "英格兰冠军联赛")}
BEIJING = ZoneInfo("Asia/Shanghai")


class Club(NamedTuple):
    lottery_name: str
    titan_id: int
    titan_names: tuple[str, ...]


@cache
def clubs() -> dict[int, Club]:
    """Reviewed pairs of team IDs, never fixture IDs or scores."""
    path = Path(__file__).resolve().parents[3] / "configs/titan007/english_teams.csv"
    teams = {}
    seen = set()
    with path.open(encoding="utf-8-sig") as file:
        for row in csv.DictReader(file):
            jc, titan = int(row["lottery_team_id"]), int(row["titan_team_id"])
            if jc <= 0 or titan <= 0 or jc in teams or titan in seen:
                raise ValueError("英超英冠球队编号重复或无效")
            teams[jc] = Club(row["lottery_name"], titan, tuple(row["titan_names"].split("|")))
            seen.add(titan)
    return teams


def league_for_name(name):
    return next((lid for lid, names in NAMES.items() if name in names), None)


def _cancelled(status):
    return is_void_official_result(status) or str(status).strip().lower() in {"取消", "cancel"}


def official_identity_ok(
    links,
    *,
    competition,
    team_ids,
    team_names,
    league,
    code,
    kickoff,
    official_names,
    official_status=None,
    official_half=(None, None),
    titan_half=(None, None),
):
    """Recheck actual Titan sides at both history entry points, including old packages."""
    lid = league_for_name(league)
    if (
        not lid
        and str(competition) not in ("36", "37")
        and not any(link.get("league_id") in LEAGUES for link in links)
    ):
        return True
    if not lid or str(competition) != str(lid) or len(links) != 1:
        return False
    if _cancelled(official_status) or any(
        official is not None and official != titan
        for official, titan in zip(official_half, titan_half, strict=True)
    ):
        return False
    link = links[0]
    if (
        LEAGUES.get(link.get("league_id")) != lid
        or not code
        or link.get("match_num") != code
        or link.get("pool_status") not in ("Payout", "", None)
        or link.get("home_team_id") == link.get("away_team_id")
    ):
        return False
    try:
        if link.get("match_date") != _local_time(kickoff).date().isoformat():
            return False
    except ValueError:
        return False
    for i, side in enumerate(("home", "away")):
        club = clubs().get(link.get(side + "_team_id"))
        if (
            not club
            or str(club.titan_id) != str(team_ids[i])
            or team_names[i] not in club.titan_names
            or official_names[i] != club.lottery_name
            or (link.get(side + "_full_name") or link.get(side + "_team")) != club.lottery_name
        ):
            return False
    return True


def _local_time(value):
    if ":" not in str(value):
        raise ValueError("missing_time")
    at = datetime.fromisoformat(str(value))
    return at.astimezone(BEIJING).replace(tzinfo=None) if at.tzinfo else at


def _season(day):
    year = day.year - (day.month < 7)
    return f"{year}-{year + 1}"


def reconcile(detail, season):
    """Only fill gaps in memory. A different known side, time or result is a conflict."""
    if detail["league_id"] != season["league_id"]:
        raise ValueError("competition_conflict")
    if _local_time(detail["kickoff"]) != _local_time(season["match_time"]):
        raise ValueError("kickoff_conflict")
    if detail["status_code"] != season["status"]:
        raise ValueError("status_conflict")
    merged = detail.copy()
    for side in ("home", "away"):
        key = side + "_id"
        if detail[key] is None:
            if not any(
                c.titan_id == season[key] and detail[side + "_name"] in c.titan_names
                for c in clubs().values()
            ):
                raise ValueError("team_conflict")
            merged[key] = season[key]
        elif detail[key] != season[key]:
            raise ValueError("team_conflict")
        for suffix in ("_half", "_score"):
            score = side + suffix
            if (
                detail[score] is not None
                and season[score] is not None
                and detail[score] != season[score]
            ):
                raise ValueError("score_conflict")
            if suffix == "_half" and detail[score] is None:
                merged[score] = season[score]
    return merged


def _pair(row, mappings):
    league = LEAGUES.get(row["league_id"])
    if not league or (row["league_name"] and row["league_name"] not in NAMES[league]):
        return None
    pair = []
    for side in ("home", "away"):
        key = row[side + "_team_id"]
        club = clubs().get(key)
        name = row[side + "_full_name"] or row[side + "_team"]
        if not club or name != club.lottery_name or mappings.get(key) != club.titan_id:
            return None
        pair.append(club.titan_id)
    return (league, *pair) if pair[0] != pair[1] else None


def _catalog(conn):
    """Read both rows of the same ID even when one has an inconsistent league."""
    for table in ("league_results", "matches"):
        yield {
            r["match_id"]: dict(r)
            for r in conn.execute(f"""
            SELECT * FROM {table} WHERE match_id IN (
                SELECT match_id FROM league_results WHERE league_id IN (36,37)
                UNION SELECT match_id FROM matches WHERE league_id IN (36,37)
            )""")
        }


def resolve(conn, *, catalogs=None):
    """Require uniqueness on both sides across date batches, before checking scores."""
    rows = conn.execute(
        """SELECT * FROM lottery_matches WHERE league_id IN (20,25)
           OR league_name IN ('英超','英冠','英格兰超级联赛','英格兰冠军联赛')"""
    ).fetchall()
    if not rows:
        return {}
    mappings = dict(
        conn.execute(
            """SELECT lottery_team_id,titan_team_id FROM team_mapping
           WHERE status='mapped' AND method IN ('exact','manual','alias')"""
        )
    )
    season, detail = catalogs if catalogs is not None else _catalog(conn)
    index = defaultdict(set)
    for table, field in ((season, "match_time"), (detail, "kickoff")):
        for mid, item in table.items():
            lid = item["league_id"]
            if lid not in NAMES or mid <= 0:
                continue
            try:
                day = _local_time(item[field]).date()
            except ValueError:
                continue
            index[lid, item["home_id"], item["away_id"], day].add(mid)

    result = {}
    unique = {}
    for row in rows:
        jid = row["lottery_match_id"]
        if (
            _cancelled(row["status"])
            or is_void_official_result(row["half_score"])
            or row["pool_status"] not in ("Payout", "", None)
            or row["home_score"] is None
            or row["away_score"] is None
        ):
            result[jid] = None, "invalid_or_pending"
            continue
        pair = _pair(row, mappings)
        if not pair or jid <= 0:
            result[jid] = None, "identity_conflict"
            continue
        try:
            day = date.fromisoformat(str(row["match_date"]))
        except ValueError:
            result[jid] = None, "invalid_date"
            continue
        candidates = set()
        for delta in (-1, 0, 1):
            candidates.update(index.get((*pair, day + timedelta(days=delta)), ()))
        if len(candidates) != 1:
            result[jid] = None, "ambiguous" if candidates else "no_fixture"
            continue
        unique[jid] = candidates.pop(), row, day

    uses = Counter(mid for mid, _, _ in unique.values())
    names = {
        (r[0], r[1]): r[2]
        for r in conn.execute(
            "SELECT league_id,team_id,name FROM league_teams WHERE league_id IN (36,37)"
        )
    }
    for jid, (mid, row, day) in unique.items():
        if uses[mid] != 1:
            result[jid] = None, "ambiguous"
            continue
        a, b = detail.get(mid), season.get(mid)
        try:
            if a and b:
                a = reconcile(a, b)
            item = a or b
            at = _local_time(a["kickoff"] if a else b["match_time"])
            if b and (b["season"] != _season(day) or b["season"] != _season(at.date())):
                raise ValueError("season_conflict")
            if a and a["lottery_jc"] and a["lottery_jc"] != row["match_num"]:
                raise ValueError("code_conflict")
            if (a["status_code"] if a else b["status"]) != -1:
                raise ValueError("status_conflict")
            half = re.fullmatch(r"(\d+)\s*:\s*(\d+)", str(row["half_score"] or "").strip())
            for i, side in enumerate(("home", "away"), 1):
                club = clubs()[row[side + "_team_id"]]
                if (
                    item[side + "_id"] != club.titan_id
                    or (a and a[side + "_name"] not in club.titan_names)
                    or (b and names.get((b["league_id"], club.titan_id)) not in club.titan_names)
                ):
                    raise ValueError("team_conflict")
                full = item[side + "_score"]
                if full is None and b:
                    full = b[side + "_score"]
                if (
                    not half
                    or full != row[side + "_score"]
                    or int(half[i]) != item[side + "_half"]
                    or int(half[i]) > full
                ):
                    raise ValueError("score_conflict")
        except ValueError as exc:
            result[jid] = None, str(exc)
        else:
            result[jid] = mid, "ids" if day == at.date() else "date_shift"
    return result


def kickoff_ok(competition, titan, official, *, finished, scores, result):
    """Only tolerate a clock difference after directed identity checks and score proof."""
    try:
        left, right = _local_time(titan), _local_time(official)
    except ValueError:
        return False
    if str(competition) not in ("36", "37"):
        return left == right
    if not result or result.get("result_status") is None:
        return left == right
    fields = ("half_home_goals", "half_away_goals", "full_home_goals", "full_away_goals")
    proof = tuple(result.get(field) for field in fields)
    return (
        finished
        and result["result_status"] == "confirmed"
        and None not in proof
        and tuple(map(str, proof)) == tuple(map(str, scores))
        and _season(left.date()) == _season(right.date())
        and abs(left - right) <= timedelta(minutes=95)
    )

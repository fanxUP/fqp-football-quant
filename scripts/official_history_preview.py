"""Compare frozen Sporttery results and kickoff evidence with a read-only DB snapshot.

Only source_files in the supplied manifest are inputs. There is no fetch, apply,
or training mode. A time candidate is a review item, never a write instruction.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Any

import psycopg2
from psycopg2.extras import RealDictCursor

from scripts.backfill_uniform_official_history import UNIFORM_RESULT_URL
from scripts.football_season_identity import _document
from scripts.jobs.reconcile_event_seasons import OFFICIAL_LEAGUE_REFS, flatten_leagues
from scripts.official_history_importer import (
    normalize_official_match_code,
    parse_local_official_history_text,
)
from scripts.official_season_retention import allows_business_date, load_retained_season_windows
from scripts.result_status import is_void_official_result

STATUSES = (
    "bindable",
    "time_candidate",
    "not_sampled",
    "outside_retention",
    "conflict",
    "rejected",
)
UNIFORM_KEYS = (
    "uniform_match_id",
    "uniform_league_id",
    "season_id",
    "uniform_home_id",
    "uniform_away_id",
)


def _id(value) -> str:
    return str(value) if re.fullmatch(r"[1-9][0-9]{0,15}", str(value)) else ""


def _kickoff(value: str) -> str | None:
    # fromisoformat alone accepts a date and silently adds midnight.
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?", value):
        return None
    try:
        return datetime.fromisoformat(value).isoformat(
            sep=" ", timespec="minutes" if len(value) == 16 else "seconds"
        )
    except ValueError:
        return None


def _result(raw: dict, name: str, index: int, leagues: dict) -> dict:
    # Isolate rows before the importer's per-file ticket-key deduplication.
    # Only the original file digest in source_files identifies the artifact.
    parsed = parse_local_official_history_text(
        json.dumps({"value": {"matchResult": [raw]}}, ensure_ascii=False), source_path=name
    )
    row: dict[str, Any] = dict(
        result_file=name,
        row_number=index,
        jc_match_id=_id(raw.get("matchId")),
        match_date=str(raw.get("matchDate") or ""),
        official_code=raw.get("matchNumStr"),
        league=raw.get("leagueAllName") or raw.get("leagueName"),
        league_abbr=raw.get("leagueNameAbbr"),
        jc_league_id=_id(raw.get("leagueId")),
        jc_home_id=_id(raw.get("homeTeamId")),
        jc_away_id=_id(raw.get("awayTeamId")),
        home=raw.get("allHomeTeam") or raw.get("homeTeam"),
        away=raw.get("allAwayTeam") or raw.get("awayTeam"),
        home_short=raw.get("homeTeam"),
        away_short=raw.get("awayTeam"),
        links=[],
        stored_matches=[],
        reasons=[],
        status="rejected",
        kickoff=None,
        kickoff_precision=None,
    )
    if not parsed["results"]:
        row["reasons"].append(
            parsed["rejected"][0]["reason"] if parsed["rejected"] else "invalid_row"
        )
        return row

    result = parsed["results"][0]
    row.update(
        business_date=result["_business_date"],
        official_code=result["_match_code"],
        business_date_derived="_business_date_derivation" in result["raw_json"],
        result_status=result["result_status"],
        score=result["score_result"],
        half_score=f"{result['half_home_goals']}:{result['half_away_goals']}",
        official_publish_time=result["official_publish_time"],
        result_kickoff=None,
    )
    reasons = row["reasons"]
    identity = ("jc_match_id", "jc_league_id", "jc_home_id", "jc_away_id", "league", "home", "away")
    if not all(isinstance(row[k], str) and row[k].strip() for k in identity) or (
        row["jc_home_id"] == row["jc_away_id"]
    ):
        reasons.append("invalid_result_identity")
    if leagues and leagues.get(row["jc_league_id"]) != (row["league"], row["league_abbr"]):
        reasons.append("result_league_directory_mismatch")
    if result["result_status"] != "confirmed":
        reasons.append("result_not_confirmed")
    if not all(re.fullmatch(r"[0-9]+:[0-9]+", row[k] or "") for k in ("score", "half_score")):
        reasons.append("invalid_score")
    try:
        if date.fromisoformat(row["match_date"]).isoformat() != row["match_date"]:
            reasons.append("invalid_match_date")
    except ValueError:
        reasons.append("invalid_match_date")
    if raw.get("matchTime"):
        clock = str(raw["matchTime"])
        row["result_kickoff"] = _kickoff(clock if "T" in clock else f"{row['match_date']} {clock}")
        if not row["result_kickoff"] or row["result_kickoff"][:10] != row["match_date"]:
            reasons.append("invalid_result_kickoff")
    return row


def _link(name: str, value: dict, item: dict, *, head: bool) -> dict:
    source_id = item.get("sportteryMatchId" if head else "gmMatchId")
    return dict(
        file=name,
        method="head.sportteryMatchId" if head else "league.gmMatchId",
        raw_jc_id=source_id,
        jc_match_id=_id(source_id),
        uniform_match_id=_id(item.get("uniformMatchId")),
        uniform_league_id=_id(value.get("uniformLeagueId")),
        season_id=_id(value.get("seasonId")),
        uniform_home_id=_id(item.get("uniformHomeTeamId")),
        uniform_away_id=_id(item.get("uniformAwayTeamId")),
        home=item.get("homeTeamShortName" if head else "homeAbbCnName"),
        away=item.get("awayTeamShortName" if head else "awayAbbCnName"),
        kickoff=_kickoff(
            str(item.get("matchDateTime"))
            if head
            else f"{item.get('matchDate')} {item.get('matchTime')}"
        ),
        score=item.get("fullCourtGoal" if head else "sectionsNo999"),
        **(
            dict(
                jc_league_id=_id(item.get("sportteryTournamentId")),
                jc_home_id=_id(item.get("sportteryHomeTeamId")),
                jc_away_id=_id(item.get("sportteryAwayTeamId")),
                official_code=normalize_official_match_code(str(item.get("matchNum") or "")),
            )
            if head
            else dict(half_score=item.get("sectionsNo1"), state=item.get("wbsjMatchSc"))
        ),
    )


def _sources(manifest: Path) -> tuple[dict, list, list, dict]:
    sources = json.loads(manifest.read_bytes())["source_files"]
    rows: list[dict] = []
    links: list[dict] = []
    catalog: dict[int, dict] = {}
    for name, meta in sorted(sources.items()):
        path = manifest.parent / name
        if Path(name).name != name or path.is_symlink() or path.suffix != ".json":
            raise ValueError("Expected a local JSON file name")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != meta["sha256_file"]:
            raise ValueError(f"File digest mismatch: {name}")
        doc = json.loads(data)
        captured = doc.get("captured_at") if "body" in doc else doc.get("retrieved_at")
        if captured != meta["captured_at"] or not datetime.fromisoformat(captured).tzinfo:
            raise ValueError(f"Invalid capture time: {name}")
        if "body" in doc:
            if meta["form"] != "body_with_digest":
                raise ValueError(f"Unexpected evidence format: {name}")
            value, proof, _ = _document(doc, member=True)
            if proof["binding_basis"] == "explicit_match_head":
                links.append(_link(name, value, value, head=True))
                continue
        else:
            payload = doc["response"]
            if (
                doc["source_name"] != "sporttery"
                or meta["form"] != "parsed_response"
                or payload["success"] is not True
                or str(payload["errorCode"]) != "0"
            ):
                raise ValueError(f"Invalid Sporttery response: {name}")
            value = payload["value"]
            if "matchResult" in value and doc.get("source_url") == UNIFORM_RESULT_URL:
                if not isinstance(value["matchResult"], list):
                    raise ValueError(f"Invalid result list: {name}")
                leagues = {
                    _id(ref["leagueId"]): (ref["leagueAllName"], ref["leagueAbbName"])
                    for ref in value.get("leagueList", [])
                }
                for index, raw in enumerate(value["matchResult"], 1):
                    rows.append(_result(raw if isinstance(raw, dict) else {}, name, index, leagues))
                continue
            if "normal" in value:
                if catalog:
                    raise ValueError("More than one league catalog")
                catalog = flatten_leagues(payload)
                continue
            if "oddsHistory" in value:
                continue  # The bonus response is not a result page.
        for group in value["matchList"]:
            for item in group["subMatchList"]:
                link = _link(name, value, item, head=False)
                if group["matchDate"] != item.get("matchDate"):
                    link["date_conflict"] = True
                links.append(link)
    if not rows:
        raise ValueError("No Uniform results found")
    return sources, rows, links, catalog


def _snapshot(rows: list[dict]) -> tuple[dict, dict, list]:
    # Dedicated connection: the read-only mode applies from the very first query.
    with closing(psycopg2.connect(os.environ["DATABASE_URL"], connect_timeout=5)) as conn:
        conn.set_session(readonly=True, isolation_level="REPEATABLE READ")
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SET LOCAL statement_timeout = '10s'")
            cur.execute(
                """SELECT current_setting('transaction_read_only') AS read_only,
                          current_setting('transaction_isolation') AS isolation,
                          now()::text AS captured_at"""
            )
            snapshot = dict(cur.fetchone())
            if snapshot["read_only"] != "on" or snapshot["isolation"] != "repeatable read":
                raise RuntimeError("Read-only snapshot unavailable")
            windows = load_retained_season_windows(conn)
            snapshot["retained_windows"] = sum(map(len, windows.values()))
            snapshot["retention_mode"] = "configured" if windows else "empty_bootstrap"
            valid = [r for r in rows if "business_date" in r]
            cur.execute(
                """SELECT m.id, m.source_match_id AS jc_match_id, m.business_date::text,
                          m.official_match_code AS official_code, m.league_name AS league,
                          m.home_team_name AS home, m.away_team_name AS away,
                          m.raw_json->>'matchId' AS raw_match_id,
                          m.raw_json->>'leagueId' AS jc_league_id,
                          m.raw_json->>'homeTeamId' AS jc_home_id,
                          m.raw_json->>'awayTeamId' AS jc_away_id,
                          m.kickoff_time::text AS kickoff, m.match_status, m.sale_status,
                          r.result_status, r.full_home_goals || ':' || r.full_away_goals AS score,
                          r.half_home_goals || ':' || r.half_away_goals AS half_score
                   FROM official_matches m LEFT JOIN official_results r ON r.match_id=m.id
                   WHERE m.source_match_id=ANY(%s::text[])
                      OR (m.business_date, m.official_match_code) IN
                         (SELECT * FROM unnest(%s::date[], %s::text[]))
                   ORDER BY m.id""",
                (
                    [r["jc_match_id"] for r in valid],
                    [r["business_date"] for r in valid],
                    [r["official_code"] for r in valid],
                ),
            )
            matches = [dict(item) for item in cur.fetchall()]
        conn.rollback()
    return snapshot, windows, matches


def _link_issues(row: dict, link: dict, catalog: dict) -> list[str]:
    issues = []
    league_id = link["uniform_league_id"]
    refs = OFFICIAL_LEAGUE_REFS.get(row["league"], ())
    if not any(
        str(ref.uniform_league_id) == league_id and ref.official_name == row["league_abbr"]
        for ref in refs
    ):
        issues.append("unverified_league_mapping")
    if (
        catalog
        and catalog.get(int(league_id or 0), {}).get("leagueAbbCnName") != row["league_abbr"]
    ):
        issues.append("catalog_league_mismatch")
    if not all(link[k] for k in UNIFORM_KEYS) or link["uniform_home_id"] == link["uniform_away_id"]:
        issues.append("invalid_uniform_identity")
    if link.get("date_conflict") or (link["kickoff"] or "")[:10] != row["match_date"]:
        issues.append("invalid_kickoff_or_date")
    if "state" in link and link["state"] != "Played":
        issues.append("league_match_not_played")
    for key in ("jc_league_id", "jc_home_id", "jc_away_id", "official_code", "score", "half_score"):
        if key in link and link[key] != row[key]:
            issues.append(f"{key}_mismatch")
    for side in ("home", "away"):
        if not link[side] or link[side] not in (row[side], row[side + "_short"]):
            issues.append(f"{side}_name_mismatch")
    return issues


def _stored_issues(row: dict, match: dict) -> list[str]:
    issues = []
    for key in ("jc_match_id", "business_date", "official_code", "league"):
        if match[key] != row[key]:
            issues.append(f"stored_{key}_mismatch")
    if match["raw_match_id"] and match["raw_match_id"] != row["jc_match_id"]:
        issues.append("stored_raw_match_id_mismatch")
    for key in ("jc_league_id", "jc_home_id", "jc_away_id", "score", "half_score"):
        if match[key] is not None and match[key] != row[key]:
            issues.append(f"stored_{key}_mismatch")
    for side in ("home", "away"):
        if match[side] not in (row[side], row[side + "_short"]):
            issues.append(f"stored_{side}_name_mismatch")
    if not match["kickoff"] or match["kickoff"][:10] != row["match_date"]:
        issues.append("stored_kickoff_date_mismatch")
    if is_void_official_result(
        [match["match_status"], match["sale_status"]], match["result_status"]
    ):
        issues.append("stored_void")
    return issues


def _ticket(row: dict) -> tuple:
    return row.get("business_date"), row["official_code"]


def _classify(rows: list, links: list, catalog: dict, windows: dict, matches: list) -> list:
    by_source = Counter(r["jc_match_id"] for r in rows)
    eligible = {r["jc_match_id"] for r in rows if not r["reasons"]}
    tickets = Counter(_ticket(r) for r in rows if "business_date" in r)
    evidence = defaultdict(list)
    uniform_sources = defaultdict(set)
    excluded = []
    for link in links:
        mid = link["jc_match_id"]
        if mid and link["uniform_match_id"]:
            uniform_sources[link["uniform_match_id"]].add(mid)
        if not mid or mid not in eligible:
            reason = "result_rejected" if mid in by_source else "no_result_in_batch"
            if not mid:
                reason = "no_positive_jc_id"
            excluded.append({**link, "reason": reason})
            continue
        evidence[mid].append(link)

    by_id: defaultdict[str, dict[int, dict]] = defaultdict(dict)
    by_ticket: defaultdict[tuple, dict[int, dict]] = defaultdict(dict)
    for match in matches:
        by_id[match["jc_match_id"]][match["id"]] = match
        by_ticket[_ticket(match)][match["id"]] = match
    for row in rows:
        if row["reasons"]:
            continue
        mid, ticket = row["jc_match_id"], _ticket(row)
        stored = list((by_id[mid] | by_ticket[ticket]).values())
        row["stored_matches"] = stored
        issues = []
        if by_source[mid] != 1:
            issues.append("duplicate_jc_id")
        if tickets[ticket] != 1:
            issues.append("duplicate_business_date_and_code")
        if len(stored) > 1:
            issues.append("multiple_stored_matches")
        for match in stored:
            issues.extend(_stored_issues(row, match))

        for link in evidence[mid]:
            problems = _link_issues(row, link, catalog)
            if len(uniform_sources[link["uniform_match_id"]]) > 1:
                problems.append("multiple_jc_ids_for_uniform_match")
            row["links"].append({**link, "issues": problems})
            issues.extend(problems)
        for key in UNIFORM_KEYS:
            if len({link[key] for link in row["links"]}) > 1:
                issues.append(f"conflicting_{key}")

        clocks = [
            row["result_kickoff"],
            *(link["kickoff"] for link in row["links"]),
            *(match["kickoff"] for match in stored),
        ]
        times = [t for t in clocks if t]
        if len({datetime.fromisoformat(t) for t in times}) > 1:
            issues.append("conflicting_kickoff")
        allowed = allows_business_date(
            windows, row["league"], date.fromisoformat(row["business_date"])
        )
        row["within_retention"] = allowed
        row["kickoff"] = min(times, key=len) if times and not issues else None
        if row["kickoff"]:
            row["kickoff_precision"] = "minute" if len(row["kickoff"]) == 16 else "second"
        if issues:
            row.update(status="conflict", reasons=sorted(set(issues)))
        elif not allowed:
            row.update(status="outside_retention", reasons=["outside_retained_seasons"])
        elif stored:
            row.update(status="bindable", reasons=["both_keys_agree"])
        elif times:
            row.update(status="time_candidate", reasons=["requires_identity_and_season_review"])
        else:
            row.update(status="not_sampled", reasons=["no_kickoff_evidence_in_batch"])
    return excluded


def preview(manifest: Path) -> dict:
    sources, rows, links, catalog = _sources(manifest)
    snapshot, windows, matches = _snapshot(rows)
    excluded = _classify(rows, links, catalog, windows, matches)
    counts = Counter(r["status"] for r in rows)
    return dict(
        report="sporttery-history-preview/v1",
        historical_prematch_eligible=False,
        business_db_written=False,
        source_timezone="Asia/Shanghai",
        database=snapshot,
        summary=dict(
            result_rows=len(rows),
            parsed_results=sum("result_status" in r for r in rows),
            stored_matches_found=len(matches),
            status_counts={key: counts[key] for key in STATUSES},
            schedule_rows=len(links),
            linked_schedule_rows=len(links) - len(excluded),
            excluded_schedule_rows=dict(Counter(x["reason"] for x in excluded)),
        ),
        source_files=sources,
        rows=rows,
        excluded_schedule_rows=excluded,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="Local JSON with a source_files digest map")
    parser.add_argument("--output", type=Path, help="Create a new report, never overwrite a file")
    args = parser.parse_args()
    if not os.environ.get("DATABASE_URL"):
        parser.error("Load the local database environment first")
    try:
        report = preview(args.manifest)
        if args.output:
            with args.output.open("x", encoding="utf-8") as handle:
                json.dump(report, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        else:
            print(json.dumps(report, ensure_ascii=False, indent=2))
    except psycopg2.Error as exc:
        parser.error(f"Cannot read database snapshot ({exc.pgcode or 'connection error'})")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.error(f"Cannot process preview: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

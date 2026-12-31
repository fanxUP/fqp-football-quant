"""Offline proposal only. No scheduler, database or network entry point."""

import json
from copy import deepcopy

from scripts.official_crawler import POOL_CODE_MAP, parse_matches_from_response
from scripts.official_storage import _hash_raw


def _parse(raw, day):
    rows = parse_matches_from_response({"matchInfoList": [{"subMatchList": [raw]}]}, day)
    if not rows:
        return None
    row = rows[0]
    ids = tuple(str(raw.get(k, "")) for k in ("matchId", "homeTeamId", "awayTeamId"))
    if not all(s.isascii() and s.isdecimal() and int(s) > 0 for s in ids) or ids[1] == ids[2]:
        return None
    plays = frozenset(m["play_type"] for m in row["_markets"])
    if not plays or not plays.issubset(POOL_CODE_MAP.values()):
        return None
    identity = (
        ids,
        day,
        row["official_match_code"],
        row["kickoff_time"],
        row["home_team_name"],
        row["away_team_name"],
        plays,
    )
    return identity, row


def next_evidence(previous, raw, day):
    """Return a separate active evidence record for a parsed schedule refresh."""
    current = _parse(raw, day)
    if not current:
        return None
    identity, row = current
    if row["_sale_stop_time_present"]:
        if not row["sale_stop_time"]:
            return None
        return dict(
            raw_json=deepcopy(raw),
            raw_hash=_hash_raw(raw),
            business_date=day,
            source_url=row["source_url"],
            sale_stop_time=row["sale_stop_time"],
        )
    if not previous or previous.get("business_date") != day:
        return None
    old = previous.get("raw_json")
    if not isinstance(old, dict) or previous.get("raw_hash") != _hash_raw(old):
        return None
    prior = _parse(old, day)
    if not prior or prior[0] != identity:
        return None
    verified = prior[1]
    if not verified["sale_stop_time"] or any(
        previous.get(k) != verified[k] for k in ("source_url", "sale_stop_time")
    ):
        return None
    return deepcopy(previous)


def replay_observations(events, day):
    """Replay a single fixture's full journal. Times are synthetic UTC microseconds."""
    unique = {}
    for event in events:
        key = event["request_id"]
        if not isinstance(key, str) or not key.strip() or unique.setdefault(key, event) != event:
            raise ValueError("ambiguous request identity")
        if "failure" in event and (
            event["failure"] not in ("timeout", "conflict") or "raw" in event
        ):
            raise ValueError("invalid failure event")
        if any(type(event[k]) is not int for k in ("start", "received")):
            raise ValueError("invalid request clock")
        if event["start"] > event["received"] or event["endpoint"] not in {
            "getMatchCalculatorV1.qry",
            "getMatchListV1.qry",
        }:
            raise ValueError("invalid request metadata")

    active = None
    end = None
    for event in sorted(unique.values(), key=lambda e: e["start"]):
        if end is not None and event["start"] <= end:
            # No upstream ordering proof. Quarantine the entire connected overlap.
            active = None
            end = max(end, event["received"])
            continue
        end = event["received"]
        if "failure" in event:
            active = None
            continue
        previous = active["proof"] if active else None
        proof = next_evidence(previous, event["raw"], day)
        if proof is None:
            active = None
        elif _parse(event["raw"], day)[1]["_sale_stop_time_present"]:
            active = {
                "proof": proof,
                "request": {k: event[k] for k in ("request_id", "endpoint", "start", "received")},
            }
    return active


def group_response(blocks):
    """Group a complete response before selecting any evidence. None means conflict."""
    grouped = {}
    for block in blocks:
        day = block.get("businessDate")
        for raw in block["subMatchList"]:
            key = str(raw.get("matchId", ""))
            if not key.isascii() or not key.isdecimal() or int(key) <= 0:
                continue
            signature = json.dumps([day, raw], sort_keys=True, allow_nan=False)
            grouped.setdefault(int(key), {})[signature] = (day, raw)
    return {
        game: next(iter(rows.values())) if len(rows) == 1 else None
        for game, rows in sorted(grouped.items())
    }

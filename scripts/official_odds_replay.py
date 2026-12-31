"""Offline P07-2 audit. Only accepts the four P07-1 captures."""

import hashlib
import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from scripts.official_odds_history import parse_fixed_bonus_history

CHINA = ZoneInfo("Asia/Shanghai")
ROOT = Path(__file__).resolve().parents[1] / "data/official_history/p07-proof"
# JC home, away, verified kickoff and digest of the entire receipt including its clock.
PROOF = {
    2043566: (
        69,
        15,
        "2026-12-19T20:30:00+08:00",
        "95db7f621178d029efdce6680229b7ee322e427c7bae7e0a6288f0f356751800",
    ),
    2043571: (
        67,
        44,
        "2026-12-19T23:00:00+08:00",
        "d757505a9eb8c0bad724fe37674b672cd56a3b2331bd4383073e95f2bb46b8ff",
    ),
    2043572: (
        49,
        10,
        "2026-12-19T23:00:00+08:00",
        "2c2a2373dc0066dacba10c16e352f80b44e2cfdafdc49d84f2e5738232435b46",
    ),
    2043573: (
        12,
        76,
        "2026-12-19T23:00:00+08:00",
        "ee04d0ae601044d9c1b7c5bb17e68ee8fd8a7b2a3fee89baf0368c0863914d58",
    ),
}
SIZES = {"hadList": 3, "hhadList": 3, "crsList": 31, "ttgList": 8, "hafuList": 9}
SCORES = {f"{i}:{j}" for i in range(6) for j in range(6) if min(i, j) <= 2 or i == j == 3} | {
    "other_a",
    "other_h",
    "other_d",
}


def series(kind: str, entries: list[Any], kickoff: datetime, captured: datetime) -> dict[str, Any]:
    if captured.tzinfo is None or kickoff.tzinfo is None:
        raise ValueError("timezone required")
    groups: dict[datetime, list[dict[str, Any]]] = {}
    undated = 0
    for entry in entries:
        try:
            at = datetime.strptime(
                entry["updateDate"] + " " + entry["updateTime"], "%Y-%m-%d %H:%M:%S"
            ).replace(tzinfo=CHINA)
        except TypeError, KeyError, ValueError:
            undated += 1
            continue
        groups.setdefault(at, []).append(entry)
    timeline = []
    previous = None
    for at, batch in sorted(groups.items()):
        variants = set()
        errors = set()
        for item in batch:
            rows = parse_fixed_bonus_history({"value": {"oddsHistory": {kind: [item]}}})
            prices = {r["option_code"]: r["sp_value"] for r in rows}
            if (
                len(prices) != SIZES[kind]
                or len(rows) != len(prices)
                or (kind == "crsList" and prices.keys() != SCORES)
                or not all(math.isfinite(v) for v in prices.values())
            ):
                errors.add("invalid_options")
                continue
            line = rows[0]["handicap"]
            if kind == "hhadList" and (line is None or not line.is_integer() or line == 0):
                errors.add("invalid_handicap")
                continue
            variants.add((line, tuple(sorted(prices.items()))))
        if len(variants) > 1:
            errors.add("conflict")
        if at >= kickoff:
            errors.add("at_or_after_kickoff")
        if at > captured:
            errors.add("after_capture")
        event: dict[str, Any] = {
            "updated_at": at.isoformat(),
            "errors": sorted(errors),
            "strict_eligible": False,
        }
        if errors:
            previous = None
        else:
            quote = variants.pop()
            event.update(
                handicap=quote[0],
                prices=dict(quote[1]),
                changed=None if previous is None or undated else previous != quote,
            )
            previous = quote
        timeline.append(event)
    return {"missing": not entries, "undated": undated, "timeline": timeline}


def replay(match: int, receipt: bytes) -> dict[str, Any]:
    home, away, start, digest = PROOF[match]
    if hashlib.sha256(receipt).hexdigest() != digest:
        raise ValueError(f"unexpected receipt {match}")
    doc = json.loads(receipt)
    body = json.loads(doc["body"])
    value = body["value"]
    history = value["oddsHistory"]
    if (
        hashlib.sha256(doc["body"].encode()).hexdigest() != doc["sha256"]
        or body["success"] is not True
        or value["isCancel"] != 0
        or history["matchId"] != match
        or history["leagueId"] != "25"
        or int(history["homeTeamId"]) != home
        or int(history["awayTeamId"]) != away
    ):
        raise ValueError(f"invalid evidence {match}")
    captured = datetime.fromisoformat(doc["captured_at"])
    kickoff = datetime.fromisoformat(start)
    if captured < kickoff:
        raise ValueError("expected retrospective capture")
    return {
        "captured_at": captured.isoformat(),
        "kickoff": start,
        "sha256": digest,
        "source": doc["url"],
        "strict_exclusion": "retrospective_capture",
        "markets": {
            kind: series(kind, history.get(kind) or [], kickoff, captured) for kind in SIZES
        },
    }


if __name__ == "__main__":
    print(
        json.dumps(
            {m: replay(m, (ROOT / f"{m}.json").read_bytes()) for m in PROOF},
            sort_keys=True,
            indent=2,
        )
    )

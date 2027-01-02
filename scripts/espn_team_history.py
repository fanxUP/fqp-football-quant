"""Incrementally reuse one team's ESPN league schedule for missing score history."""

from __future__ import annotations

import fcntl
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from psycopg2.extras import Json

from scripts.cross_details import DIR
from scripts.fixture_forecast import forecast
from scripts.football_fixture_identity import IDENTITY_LOCK, _bind_fixture
from scripts.football_fixture_result_facts import EVIDENCE_CONTRACT, store_result_fact

LEAGUE_NAMES = {
    "eng.1": "premier league",
    "eng.2": "championship",
    "eng.3": "league one",
    "eng.4": "league two",
}
SCHEDULE_CACHE = DIR / "bulk" / "team-schedules"
SCHEDULE_TTL = timedelta(hours=6)
ZONE = ZoneInfo("Asia/Shanghai")


def season_for(kickoff: datetime) -> int:
    if kickoff.tzinfo is None or kickoff.utcoffset() is None:
        raise ValueError("kickoff must include a timezone")
    return kickoff.year if kickoff.astimezone(ZONE).month >= 7 else kickoff.year - 1


def _season_key(competition: str, team_id: str, season: int) -> str:
    if (
        competition not in LEAGUE_NAMES
        or not isinstance(team_id, str)
        or not team_id.isascii()
        or not team_id.isdecimal()
        or str(int(team_id)) != team_id
        or not 1 <= int(team_id) <= 9007199254740991
        or type(season) is not int
        or not 1900 <= season <= 2200
    ):
        raise ValueError("invalid ESPN team schedule key")
    return f"{competition}-{team_id}-{season}"


def _valid_root(payload: Any, competition: str, team_id: str, season: int) -> bool:
    if not isinstance(payload, dict):
        return False
    team = payload.get("team")
    season_data = payload.get("season")
    label = season_data.get("displayName", "") if isinstance(season_data, dict) else ""
    return (
        isinstance(team, dict)
        and str(team.get("id")) == team_id
        and isinstance(season_data, dict)
        and season_data.get("year") == season
        and isinstance(label, str)
        and LEAGUE_NAMES[competition] in label.casefold()
        and isinstance(payload.get("events"), list)
    )


def fetch_team_schedule(
    competition: str,
    team_id: str,
    season: int,
    *,
    client: Any | None = None,
    cache_dir: Path | None = None,
    now: datetime | None = None,
) -> dict:
    """Read one ESPN team's schedule, caching its season response for six hours."""
    key = _season_key(competition, team_id, season)
    now = now or datetime.now(UTC)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("cache time must include a timezone")
    folder = cache_dir or SCHEDULE_CACHE
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{key}.json"
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.exists():
            try:
                saved = json.loads(path.read_text())
                acquired = datetime.fromisoformat(saved["acquired_at"])
                age = now - acquired
                payload = saved["payload"]
                if timedelta() <= age < SCHEDULE_TTL and _valid_root(
                    payload, competition, team_id, season
                ):
                    return payload
            except OSError, ValueError, KeyError, TypeError, json.JSONDecodeError:
                pass

        url = (
            "https://site.api.espn.com/apis/site/v2/sports/soccer/"
            f"{competition}/teams/{team_id}/schedule"
        )
        if client is None:
            with httpx.Client(timeout=8, follow_redirects=False) as session:
                response = session.get(url, params={"season": season, "region": "us", "lang": "en"})
        else:
            response = client.get(url, params={"season": season, "region": "us", "lang": "en"})
        response.raise_for_status()
        payload = response.json()
        if not _valid_root(payload, competition, team_id, season):
            raise ValueError("ESPN team schedule identity mismatch")
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(
                {"acquired_at": now.isoformat(), "payload": payload},
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        temporary.replace(path)
        return payload


def _score(competitor: dict) -> int:
    value = competitor.get("score")
    if isinstance(value, dict):
        value = value.get("displayValue")
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ValueError("invalid ESPN final score")
    return int(value)


def parse_team_schedule(
    payload: dict,
    *,
    competition: str,
    team_id: str,
    registry: dict[str, int],
    before: datetime,
    limit: int = 10,
) -> list[dict]:
    """Return mapped regulation-time results before a target match's cutoff."""
    if (
        competition not in LEAGUE_NAMES
        or type(limit) is not int
        or not 1 <= limit <= 25
        or before.tzinfo is None
        or before.utcoffset() is None
        or not isinstance(payload, dict)
        or not isinstance(payload.get("season"), dict)
        or type(payload["season"].get("year")) is not int
        or not _valid_root(payload, competition, team_id, season=payload["season"]["year"])
    ):
        raise ValueError("invalid team schedule scope")
    season = int(payload["season"]["year"])
    if registry.get(team_id) is None:
        raise ValueError("requested ESPN team has no canonical identity")

    results: dict[str, dict] = {}
    for event in payload["events"]:
        if not isinstance(event, dict):
            continue
        try:
            event_id = str(event["id"])
            if not event_id.isascii() or not event_id.isdecimal() or str(int(event_id)) != event_id:
                continue
            event_season = event.get("season", {})
            if not isinstance(event_season, dict) or event_season.get("year") != season:
                continue
            event_date = datetime.fromisoformat(event["date"].replace("Z", "+00:00"))
            (game,) = event["competitions"]
            game_date = datetime.fromisoformat(game["date"].replace("Z", "+00:00"))
            if event_date.tzinfo is None or game_date.tzinfo is None or event_date != game_date:
                raise ValueError("ESPN event kickoff mismatch")
            competitors = game["competitors"]
            sides = {row["homeAway"]: row for row in competitors}
            if len(competitors) != 2 or set(sides) != {"home", "away"}:
                raise ValueError("ESPN event sides mismatch")
            provider_ids = {side: str(sides[side]["team"]["id"]) for side in ("home", "away")}
            if provider_ids["home"] == provider_ids["away"]:
                raise ValueError("ESPN event teams are not distinct")
            if team_id not in provider_ids.values():
                continue
            status = game["status"]["type"]
            if not (
                status.get("name") == "STATUS_FULL_TIME"
                and status.get("state") == "post"
                and status.get("completed") is True
                and game["status"].get("period") == 2
            ):
                continue
            if event_date + timedelta(hours=3) >= before:
                continue
            canonical = {side: registry.get(provider_ids[side]) for side in ("home", "away")}
            if None in canonical.values() or canonical["home"] == canonical["away"]:
                continue
            item = {
                "event_id": event_id,
                "competition": competition,
                "season": season,
                "kickoff": event_date,
                "home_team_id": canonical["home"],
                "away_team_id": canonical["away"],
                "home_provider_team_id": provider_ids["home"],
                "away_provider_team_id": provider_ids["away"],
                "home_goals": _score(sides["home"]),
                "away_goals": _score(sides["away"]),
                "source_url": (
                    "https://site.api.espn.com/apis/site/v2/sports/soccer/"
                    f"{competition}/teams/{team_id}/schedule?season={season}"
                ),
                "source_payload": event,
            }
            old = results.get(event_id)
            if old is not None and old != item:
                raise ValueError("duplicate ESPN event has conflicting results")
            results[event_id] = item
        except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
            if isinstance(exc, ValueError) and str(exc).startswith(
                ("ESPN ", "invalid ESPN ", "duplicate ESPN ")
            ):
                raise
            continue
    return sorted(
        results.values(), key=lambda row: (row["kickoff"], row["event_id"]), reverse=True
    )[:limit]


def result_fact(event: dict, fixture_id: int) -> dict:
    source_id = event["event_id"]
    identity = dict(
        fixture_id=fixture_id,
        source_name="espn",
        id_system="event",
        source_match_id=source_id,
    )
    return dict(
        **identity,
        actual_match_date=event["kickoff"].astimezone(UTC).date(),
        actual_kickoff_at=event["kickoff"],
        kickoff_time_precision="minute",
        match_status="completed",
        score_basis="on_field",
        score_period="regulation",
        half_home_goals=None,
        half_away_goals=None,
        full_home_goals=event["home_goals"],
        full_away_goals=event["away_goals"],
        source_published_at=None,
        source_payload=event["source_payload"],
        evidence={
            "contract": EVIDENCE_CONTRACT,
            "identity": identity,
            "source_reference": {
                "league": event["competition"],
                "season": str(event["season"]),
                "team_ids": [event["home_team_id"], event["away_team_id"]],
                "provider_team_ids": [
                    event["home_provider_team_id"],
                    event["away_provider_team_id"],
                ],
            },
        },
    )


def persist_result(conn: Any, event: dict) -> dict:
    """Bind one verified ESPN event and append its immutable result fact."""
    team_ids = [event["home_team_id"], event["away_team_id"]]
    reference_kickoff = event["kickoff"].astimezone(ZONE).isoformat()
    evidence = {
        "method": "espn_team_schedule_history",
        "team_ids": team_ids,
        "reference_kickoff": reference_kickoff,
        "league_name": event["competition"],
        "season": str(event["season"]),
        "source_reference": event["source_url"],
    }
    with conn, conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout='500ms'")
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (IDENTITY_LOCK,))
        cur.execute(
            """SELECT DISTINCT fixture_id FROM football_fixture_source_links
               WHERE evidence->'team_ids'=%s
                 AND evidence->>'reference_kickoff'=%s""",
            (Json(team_ids), reference_kickoff),
        )
        exact = {row[0] for row in cur.fetchall()}
        bound = _bind_fixture(
            cur,
            [("espn", "event", event["event_id"])],
            {},
            exact,
            evidence,
            None,
        )
        if bound["identity_status"] != "linked":
            raise ValueError("ESPN event identity conflict")
        cur.execute(
            """SELECT fixture_id,evidence FROM football_fixture_source_links
               WHERE source_name='espn' AND id_system='event' AND source_match_id=%s""",
            (event["event_id"],),
        )
        link = cur.fetchone()
        if (
            not link
            or link[0] != bound["fixture_id"]
            or link[1].get("team_ids") != team_ids
            or link[1].get("reference_kickoff") != reference_kickoff
            or link[1].get("league_name") != event["competition"]
        ):
            raise ValueError("ESPN event binding did not match the verified schedule")
        stored = store_result_fact(conn, result_fact(event, bound["fixture_id"]))
    return {"fixture_id": bound["fixture_id"], **stored}


def refresh_missing_team_history(
    conn: Any,
    targets: list[tuple],
    registry: dict[str, int],
    results: dict[int, dict],
    *,
    now: datetime | None = None,
    fetcher=None,
) -> dict[str, int]:
    """Fetch only schedules for teams lacking five earlier samples in eng.4."""
    now = now or datetime.now(UTC)
    requests: dict[tuple[str, int], datetime] = {}
    reverse: dict[int, list[str]] = {}
    for provider_id, team_id in registry.items():
        reverse.setdefault(team_id, []).append(provider_id)

    for fixture_id, _event_id, proof, _jc in targets:
        if proof.get("league_name") != "eng.4":
            continue
        try:
            teams = list(proof["team_ids"])
            kickoff = datetime.fromisoformat(proof["reference_kickoff"])
            if len(teams) != 2 or kickoff <= now:
                continue
            prediction = forecast(
                dict(fixture_id=fixture_id, home=teams[0], away=teams[1], kickoff=kickoff),
                results,
                now,
            )
            season = season_for(kickoff)
        except KeyError, TypeError, ValueError:
            continue
        for side in prediction["short_history"]:
            local_id = teams[0] if side == "home" else teams[1]
            if local_id:
                provider_ids = reverse.get(local_id, [])
                if len(provider_ids) == 1:
                    key = (provider_ids[0], season)
                    requests[key] = min(requests.get(key, kickoff), kickoff)

    def import_schedules(acquire) -> dict[str, int]:
        counts = {"teams_requested": 0, "events_seen": 0, "facts_inserted": 0, "conflicts": 0}
        for (provider_id, season), before in sorted(requests.items()):
            counts["teams_requested"] += 1
            try:
                payload = acquire("eng.4", provider_id, season)
                events = parse_team_schedule(
                    payload,
                    competition="eng.4",
                    team_id=provider_id,
                    registry=registry,
                    before=before,
                    limit=10,
                )
                counts["events_seen"] += len(events)
                for event in events:
                    try:
                        stored = persist_result(conn, event)
                        counts["facts_inserted"] += int(stored.get("inserted", False))
                    except ValueError, httpx.HTTPError, OSError:
                        counts["conflicts"] += 1
            except ValueError, KeyError, TypeError, OSError, httpx.HTTPError:
                counts["conflicts"] += 1
        return counts

    if fetcher is not None:
        return import_schedules(fetcher)
    with httpx.Client(timeout=8, follow_redirects=False) as client:
        return import_schedules(
            lambda competition, team_id, season: fetch_team_schedule(
                competition, team_id, season, client=client
            )
        )

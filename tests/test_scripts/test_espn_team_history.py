from datetime import UTC, datetime, timedelta

import pytest

from scripts.espn_team_history import (
    fetch_team_schedule,
    parse_team_schedule,
    persist_result,
    refresh_missing_team_history,
    result_fact,
    season_for,
)
from scripts.football_fixture_result_facts import validate_result_fact


def event(event_id="401880665", *, day="2027-01-01T15:00:00Z", home=315, away=4703):
    start = day.replace("Z", "+00:00")
    return {
        "id": event_id,
        "date": day,
        "season": {"year": 2026, "displayName": "2026-27 English League Two"},
        "competitions": [
            {
                "date": start,
                "status": {
                    "period": 2,
                    "type": {"name": "STATUS_FULL_TIME", "state": "post", "completed": True},
                },
                "competitors": [
                    {
                        "homeAway": "home",
                        "team": {"id": str(home)},
                        "score": {"displayValue": "1"},
                    },
                    {
                        "homeAway": "away",
                        "team": {"id": str(away)},
                        "score": {"displayValue": "2"},
                    },
                ],
            }
        ],
    }


def schedule(events=None):
    return {
        "team": {"id": "315", "displayName": "York City"},
        "season": {"year": 2026, "displayName": "2026-27 English League Two"},
        "events": [event()] if events is None else events,
    }


def test_season_for_english_summer_boundary():
    assert season_for(datetime(2027, 1, 1, tzinfo=UTC)) == 2026
    assert season_for(datetime(2026, 7, 1, tzinfo=UTC)) == 2026
    assert season_for(datetime(2026, 6, 30, tzinfo=UTC)) == 2025


def test_parse_only_mapped_regulation_finals_before_cutoff():
    live = event("401880666", day="2026-12-30T15:00:00Z")
    live["competitions"][0]["status"]["type"].update(
        name="STATUS_IN_PROGRESS", state="in", completed=False
    )
    future = event("401880667", day="2027-01-02T15:00:00Z")
    extra = event("401880668", day="2026-12-28T15:00:00Z")
    extra["competitions"][0]["status"]["period"] = 4
    unmapped = event("401880669", day="2026-12-27T15:00:00Z", away=999999)
    rows = parse_team_schedule(
        schedule([event(), live, future, extra, unmapped]),
        competition="eng.4",
        team_id="315",
        registry={"315": 285, "4703": 121},
        before=datetime(2027, 1, 2, tzinfo=UTC),
    )
    assert len(rows) == 1
    assert rows[0]["event_id"] == "401880665"
    assert (rows[0]["home_team_id"], rows[0]["away_team_id"]) == (285, 121)
    assert (rows[0]["home_goals"], rows[0]["away_goals"]) == (1, 2)


def test_parse_rejects_wrong_team_league_and_conflicting_duplicate():
    with pytest.raises(ValueError, match="invalid team schedule scope"):
        parse_team_schedule(
            schedule(),
            competition="eng.4",
            team_id="315",
            registry={"315": 285},
            before=datetime(2027, 1, 2, tzinfo=UTC),
            limit=0,
        )
    wrong = schedule()
    wrong["team"]["id"] = "316"
    with pytest.raises(ValueError, match="invalid team schedule scope"):
        parse_team_schedule(
            wrong,
            competition="eng.4",
            team_id="315",
            registry={"315": 285, "4703": 121},
            before=datetime(2027, 1, 2, tzinfo=UTC),
        )
    changed = event()
    changed["competitions"][0]["competitors"][0]["score"]["displayValue"] = "3"
    with pytest.raises(ValueError, match="duplicate ESPN event"):
        parse_team_schedule(
            schedule([event(), changed]),
            competition="eng.4",
            team_id="315",
            registry={"315": 285, "4703": 121},
            before=datetime(2027, 1, 2, tzinfo=UTC),
        )


def test_result_fact_uses_existing_immutable_result_contract():
    row = parse_team_schedule(
        schedule(),
        competition="eng.4",
        team_id="315",
        registry={"315": 285, "4703": 121},
        before=datetime(2027, 1, 2, tzinfo=UTC),
    )[0]
    fact = validate_result_fact(result_fact(row, 9001))
    assert fact["fixture_id"] == 9001
    assert fact["source_name"] == "espn"
    assert fact["evidence"]["source_reference"]["league"] == "eng.4"


def test_team_schedule_cache_reuses_recent_payload(tmp_path):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return schedule()

    class Client:
        calls = 0

        def get(self, url, *, params):
            self.calls += 1
            assert "/eng.4/teams/315/schedule" in url
            assert params["season"] == 2026
            return Response()

    client = Client()
    now = datetime(2027, 1, 1, 18, tzinfo=UTC)
    first = fetch_team_schedule("eng.4", "315", 2026, client=client, cache_dir=tmp_path, now=now)
    second = fetch_team_schedule(
        "eng.4", "315", 2026, client=client, cache_dir=tmp_path, now=now + timedelta(hours=1)
    )
    assert first == second
    assert client.calls == 1


def test_refresh_fetches_only_team_with_short_history(monkeypatch):
    import scripts.espn_team_history as module

    now = datetime(2027, 1, 1, 12, tzinfo=UTC)
    kickoff = datetime(2027, 1, 2, 15, tzinfo=UTC)
    results = {
        100 + index: {
            "fixture_id": 100 + index,
            "home": 121,
            "away": 500 + index,
            "start": now - timedelta(days=index + 1),
            "hg": 1,
            "ag": 0,
        }
        for index in range(5)
    }
    calls = []

    def fetcher(league, team_id, season):
        calls.append((league, team_id, season))
        return schedule()

    monkeypatch.setattr(module, "parse_team_schedule", lambda *args, **kwargs: [])
    counts = refresh_missing_team_history(
        object(),
        [
            (
                900,
                "401880665",
                {
                    "league_name": "eng.4",
                    "team_ids": [285, 121],
                    "reference_kickoff": kickoff.isoformat(),
                },
                None,
            )
        ],
        {"315": 285, "2594": 121},
        results,
        now=now,
        fetcher=fetcher,
    )
    assert calls == [("eng.4", "315", 2026)]
    assert counts["teams_requested"] == 1
    assert counts["facts_inserted"] == 0


def test_persist_result_binds_source_id_before_recording_fact(monkeypatch):
    import scripts.espn_team_history as module

    parsed = parse_team_schedule(
        schedule(),
        competition="eng.4",
        team_id="315",
        registry={"315": 285, "4703": 121},
        before=datetime(2027, 1, 2, tzinfo=UTC),
    )[0]

    class Cursor:
        bound = None

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def execute(self, query, _params=()):
            self.rows = []
            if "SELECT fixture_id,evidence" in query:
                self.rows = [self.bound] if self.bound else []

        def fetchall(self):
            return self.rows

        def fetchone(self):
            return self.rows[0] if self.rows else None

    class Connection:
        def __init__(self):
            self.cur = Cursor()

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def cursor(self):
            return self.cur

    conn = Connection()
    seen = {}

    def bind(cur, keys, names, exact, evidence, official_id):
        seen.update(keys=keys, names=names, exact=exact, evidence=evidence, official_id=official_id)
        cur.bound = (9001, evidence)
        return {"identity_status": "linked", "fixture_id": 9001}

    monkeypatch.setattr(module, "_bind_fixture", bind)
    monkeypatch.setattr(
        module, "store_result_fact", lambda _conn, fact: {"inserted": True, "fact": fact}
    )
    result = persist_result(conn, parsed)
    assert seen["keys"] == [("espn", "event", parsed["event_id"])]
    assert result["fixture_id"] == 9001
    assert result["inserted"] is True
    assert result["fact"]["evidence"]["identity"]["source_match_id"] == parsed["event_id"]

import json
from datetime import UTC, datetime, timedelta

import pytest

from scripts import fixture_discovery


class Cursor:
    def __init__(self, schedule):
        self.schedule = schedule
        self.rows = []
        self.one = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, params=None):
        if sql.startswith("set local") or "pg_advisory_xact_lock" in sql:
            self.rows = []
        elif "select distinct source_competition_id" in sql:
            self.rows = []
        elif "from football_cross_schedule s" in sql:
            self.rows = [self.schedule]
        elif "evidence->'team_ids'" in sql:
            self.rows = []
        elif "football_fixture_source_links" in sql:
            self.rows = []
        else:
            raise AssertionError(sql)
        self.one = None

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.one

    def __iter__(self):
        return iter(self.rows)


class Database:
    def __init__(self, schedule):
        self.cur = Cursor(schedule)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def cursor(self):
        return self.cur


def test_discovery_binds_completed_event_to_exact_cross_schedule(tmp_path, monkeypatch):
    start = datetime(2027, 1, 1, 15, tzinfo=UTC)
    local = start.astimezone(fixture_discovery.ZONE).replace(tzinfo=None)
    status = {"period": 2, "type": {"state": "post", "name": "STATUS_FULL_TIME", "completed": True}}
    event = {
        "id": "401880020",
        "date": start.isoformat(),
        "status": status,
        "competitions": [
            {
                "date": start.isoformat(),
                "status": status,
                "competitors": [
                    {"homeAway": "home", "team": {"id": "991001"}},
                    {"homeAway": "away", "team": {"id": "991002"}},
                ],
            }
        ],
    }
    db = Database(("3007300", local, 136, 105))
    monkeypatch.setattr(fixture_discovery, "ROOT", tmp_path)
    monkeypatch.setattr(
        fixture_discovery, "club_registry", lambda _: {"991001": 136, "991002": 105}
    )
    for day in (start.date(), (start + timedelta(days=1)).date()):
        for comp in ("eng.1", "eng.2", "eng.3", "eng.4"):
            events = [event] if day == start.date() and comp == "eng.3" else []
            (tmp_path / f"live-{comp}-{day}.json").write_text(
                json.dumps({"leagues": [{"slug": comp}], "events": events})
            )

    result = fixture_discovery.discover(db, start + timedelta(seconds=1))

    assert result == {"ready": 1}


def test_completed_binding_requires_regulation_full_time():
    from scripts.bind_live_day import bind

    start = datetime(2027, 1, 1, 15, tzinfo=UTC)
    status = {"period": 1, "type": {"state": "post", "name": "STATUS_FULL_TIME", "completed": True}}
    event = {
        "id": "401880020",
        "date": start.isoformat(),
        "status": status,
        "competitions": [{"date": start.isoformat(), "status": status}],
    }

    with pytest.raises(ValueError, match="conflicting schedule"):
        bind(
            None,
            {
                "home": 136,
                "away": 105,
                "kickoff": "2027-01-01T23:00:00",
                "source_schedule": "titan007_cross",
            },
            event,
            "eng.3",
            False,
            registry={},
            allow_completed=True,
        )

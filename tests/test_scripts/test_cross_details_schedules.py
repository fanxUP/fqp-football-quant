import json
from datetime import datetime

from scripts import cross_details


class RowsCursor:
    def __init__(self, rows):
        self.rows = rows
        self.sql = None
        self.params = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, params=None):
        self.sql = sql
        self.params = params

    def fetchall(self):
        return self.rows

    def __iter__(self):
        return iter(self.rows)


class Database:
    def __init__(self, rows):
        self.cur = RowsCursor(rows)

    def cursor(self):
        return self.cur


def test_linked_scheduled_game_requires_unique_event_and_regulation_score():
    start = datetime(2027, 1, 1, 23)
    row = (
        "3007300",
        9001,
        start,
        "eng.3",
        136,
        105,
        "莱顿东方",
        "牛津联",
        1197,
        1201,
        2,
        1,
        "cross.csv",
    )
    db = Database([row])

    result = cross_details.linked_scheduled_games(db, focus=["3007300"])

    assert result["3007300"] == {
        "titan": "3007300",
        "fixture_id": 9001,
        "home": 136,
        "away": 105,
        "home_name": "莱顿东方",
        "away_name": "牛津联",
        "start": start,
        "end": datetime(2027, 1, 2, 2),
        "early": start,
        "kickoff": start,
        "round_id": None,
        "timing_verified": True,
        "hg": 2,
        "ag": 1,
        "ids": [1197, 1201],
        "source_file": "cross.csv",
        "source_competition_id": "eng.3",
        "source_season": None,
    }
    sql = db.cur.sql
    assert "count(distinct l.fixture_id)" in sql
    assert "count(distinct l.source_match_id)" in sql
    assert "unique_schedule.schedule_matches=1" in sql
    assert "linked.events=1" in sql
    assert "r.model_eligible" in sql
    assert "r.score_period='regulation'" in sql


def test_batch_appends_new_scheduled_ids_to_existing_queue(tmp_path, monkeypatch):
    queue = tmp_path / "queue.json"
    queue.write_text(json.dumps(["old-match"]))
    monkeypatch.setattr(cross_details, "DIR", tmp_path)

    def scheduled(*args, **kwargs):
        assert kwargs["focus"] == ["3007300"]
        return {"3007300": {"fixture_id": 9001}}

    def targets(*args, **kwargs):
        assert kwargs["focus"] == ["3007300"]
        return {"3007300": {"titan": "3007300", "fixture_id": 9001}}

    monkeypatch.setattr(cross_details, "linked_scheduled_games", scheduled)
    monkeypatch.setattr(cross_details, "games", targets)

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def execute(self, sql, params=None):
            assert "football_match_details" in sql

        def __iter__(self):
            return iter([(9001, ["stats", "events", "lineups", "appearances", "injuries"])])

    class Database:
        def cursor(self):
            return Cursor()

    cross_details.batch(Database(), limit=0, focus=["3007300"])

    assert json.loads(queue.read_text()) == ["old-match", "3007300"]


def test_batch_can_limit_a_focused_match_to_the_detail_page(tmp_path, monkeypatch):
    queue = tmp_path / "queue.json"
    queue.write_text(json.dumps(["3007300"]))
    (tmp_path / "d3007300").write_text("cached detail page")
    monkeypatch.setattr(cross_details, "DIR", tmp_path)
    monkeypatch.setattr(cross_details, "linked_scheduled_games", lambda *args, **kwargs: {})
    monkeypatch.setattr(
        cross_details,
        "games",
        lambda *args, **kwargs: {"3007300": {"titan": "3007300", "fixture_id": 9001}},
    )
    monkeypatch.setattr(cross_details, "TitanClient", lambda: object())
    monkeypatch.setattr(cross_details, "write_page", lambda *args: ["stats", "lineups"])

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def execute(self, sql, params=None):
            assert "football_match_details" in sql

        def __iter__(self):
            return iter([])

    class Database:
        def cursor(self):
            return Cursor()

    cross_details.batch(Database(), limit=0, focus=["3007300"], kinds=["d"])

    records = [
        json.loads(line) for line in (tmp_path / "details-v2.jsonl").read_text().splitlines()
    ]
    assert records == [{"key": "d3007300", "sections": ["stats", "lineups"]}]

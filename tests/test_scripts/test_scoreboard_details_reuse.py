from datetime import datetime

from scripts import scoreboard_details


def test_match_uses_shared_aliases_for_espn_and_canonical_team_names():
    event = {
        "date": "2027-01-01T15:00:00Z",
        "status": {"type": {"name": "STATUS_FULL_TIME"}},
        "competitors": [
            {
                "homeAway": "home",
                "score": "1",
                "team": {"id": "309"},
            },
            {
                "homeAway": "away",
                "score": "0",
                "team": {"id": "311"},
            },
        ],
    }
    fixture = {
        "source_competition_id": "eng.3",
        "kickoff": datetime(2027, 1, 1, 23),
        "home_name": "莱顿东方",
        "away_name": "牛津联",
        "hg": 1,
        "ag": 0,
    }

    assert scoreboard_details.COMP["eng.3"] == "eng.3"
    assert scoreboard_details.match(event, fixture, True)


def test_default_import_reads_scheduled_cross_fixtures(monkeypatch):
    observed = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def execute(self, sql, params=None):
            assert "football_match_details" in sql

        def fetchall(self):
            return []

    class Database:
        def cursor(self):
            return Cursor()

    def game_rows(conn, **kwargs):
        observed.append(kwargs)
        return {}

    monkeypatch.setattr(scoreboard_details, "games", game_rows)

    scoreboard_details.run(Database(), apply=False)

    assert observed == [{"include_schedules": True}]


def test_reuses_cached_scoreboard_without_writing_database(tmp_path, monkeypatch, capsys):
    import json

    root = tmp_path / "bulk"
    root.mkdir()
    event = {
        "id": "401880020",
        "competitions": [
            {
                "date": "2027-01-01T15:00:00Z",
                "status": {"type": {"name": "STATUS_FULL_TIME"}},
                "competitors": [
                    {
                        "homeAway": "home",
                        "score": "1",
                        "team": {"id": "309"},
                        "statistics": [
                            {"name": "totalShots", "displayValue": "12"},
                            {"name": "shotsOnTarget", "displayValue": "5"},
                            {"name": "wonCorners", "displayValue": "8"},
                        ],
                    },
                    {
                        "homeAway": "away",
                        "score": "0",
                        "team": {"id": "311"},
                        "statistics": [
                            {"name": "totalShots", "displayValue": "7"},
                            {"name": "shotsOnTarget", "displayValue": "3"},
                            {"name": "wonCorners", "displayValue": "2"},
                        ],
                    },
                ],
            }
        ],
    }
    (root / "live-eng.3-2027-01-01.json").write_text(
        json.dumps({"leagues": [{"slug": "eng.3"}], "events": [event]})
    )
    monkeypatch.setattr(scoreboard_details, "DIR", tmp_path)
    target = {
        "3007300": {
            "titan": "3007300",
            "fixture_id": 6980,
            "source_competition_id": "eng.3",
            "home_name": "莱顿东方",
            "away_name": "牛津联",
            "kickoff": datetime(2027, 1, 1, 23),
            "hg": 1,
            "ag": 0,
            "timing_verified": True,
        }
    }

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def execute(self, *_):
            raise AssertionError("read-only cache verification must not write")

    class Database:
        def cursor(self):
            return Cursor()

    scoreboard_details.run(Database(), apply=False, targets=target)

    assert "ESPN Counter({'stats': 1})" in capsys.readouterr().out

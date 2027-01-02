from datetime import date, datetime

from scripts.features.populate_teams_leagues import (
    _competition_code,
    _infer_country,
    _upsert_competition_season,
)


def test_infer_country_covers_current_official_leagues():
    assert _infer_country("Brann", "挪威超级联赛") == "Norway"
    assert _infer_country("HJK", "芬兰超级联赛") == "Finland"
    assert _infer_country("울산", "韩国职业联赛") == "South Korea"
    assert _infer_country("阿根廷", "世界杯") == "Argentina"


def test_competition_code_is_stable_and_namespaced():
    code = _competition_code("巴西甲级联赛")

    assert code.startswith("sporttery:")
    assert code == _competition_code("巴西甲级联赛")
    assert code != _competition_code("美国职业大联盟")


def test_upsert_competition_season_reuses_known_competition(mock_conn):
    _conn, cur = mock_conn
    cur.fetchone.side_effect = [(7,), None, None, (9,), (11,)]

    created = _upsert_competition_season(
        cur,
        league_name="瑞典超级联赛",
        window=(date(2026, 3, 1), date(2026, 11, 30)),
        kickoff_time=datetime(2026, 7, 16, 19, 0),
    )

    assert created == {"competitions_created": 0, "competition_seasons_created": 1}
    sql_calls = [call.args[0] for call in cur.execute.call_args_list]
    assert any("FROM competitions" in sql for sql in sql_calls)
    assert any("FROM seasons" in sql for sql in sql_calls)
    assert any("INSERT INTO competition_seasons" in sql for sql in sql_calls)


def test_cross_year_and_unconfirmed_seasons():
    from scripts.features.populate_teams_leagues import season_window

    windows: list[tuple[date, date]] = []
    league = "英格兰冠军联赛"
    assert season_window(windows, league, date(2027, 1, 1)) == (
        date(2026, 8, 14),
        date(2027, 5, 30),
    )
    assert season_window(windows, league, date(2027, 5, 31)) is None
    assert season_window(windows, "澳大利亚超级联赛", date(2026, 12, 26)) is None
    windows = [
        (date(2026, 1, 1), date(2026, 12, 31)),
        (date(2026, 8, 1), date(2027, 5, 1)),
    ]
    assert season_window(windows, league, date(2026, 12, 26)) is None


def test_same_name_and_same_side_blocked(mock_conn):
    from scripts.features.populate_teams_leagues import populate_cursor

    _, cur = mock_conn
    cur.fetchall.side_effect = [
        [
            ("同名", "同名", None, None, "21", "22", None),
            ("主", "客", None, None, "23", "23", None),
        ],
        [],
        [],
    ]
    result = populate_cursor(cur)
    assert result["ambiguous_teams"] == 2
    assert result["invalid_sides"] == 2
    assert result["teams_created"] == 0
    assert all("INSERT" not in c.args[0] for c in cur.execute.call_args_list)

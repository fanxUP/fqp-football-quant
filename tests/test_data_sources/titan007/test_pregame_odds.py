from datetime import datetime

import pytest

from scripts.sources.titan007 import companies, odds, store


def test_vip_pregame_and_live_are_distinct():
    def row(*cells):
        return "<tr>" + "".join(f"<td>{value}</td>" for value in cells) + "</tr>"

    rows = odds.parse_vip_change(
        row("7", "1-0", "0.7", "平手", "1.1", "1-1 00:07", "滚")
        + row("", "", "1", "平手", "1", "1-1 00:00", "即")
        + row("", "", "封", "12-31 23:59", "即")
        + row("", "", "0.85", "受让平手/半球", "1.01", "12-31 23:57", "即")
        + row("", "", "0.80", "半球/一球", "1.06", "12-31 23:57", "早")
    )
    assert len(rows) == 5
    snap = odds.vip_snapshot(rows, datetime(2026, 1, 1), 1, 3, "Crow*", "asian")
    assert (snap["initial_line"], snap["live_line"]) == (0.75, -0.25)
    assert rows[3]["line"] == "受让平手/半球"
    assert odds.pregame_quotes(rows[:3], datetime(2026, 1, 1)) == []
    assert odds.line_value("2.5/3") == 2.75
    assert odds.line_value("平手") == 0
    assert odds.line_value("封") is None


def test_euro_kickoff_minute_excluded_even_if_source_latest():
    first = dict(home=2, line=3, away=4, change_time="2025-01-01 02:59")
    last = dict(first, home=1.5, change_time="2025-01-01 03:00")
    company = dict(live_home=1.5, live_draw=3, live_away=4, live_return=92)
    t = datetime(2025, 1, 1, 3)
    snap = odds.euro_snapshot(company, [last, first], t)
    assert snap["initial_home"] == snap["live_home"] == 2
    assert snap["live_return"] is None
    assert odds.euro_snapshot(company, [last], t) is None


def test_source_identity_and_company_split(tmp_path):
    conn = store.connect(str(tmp_path / "odds.db"))
    conn.execute("INSERT INTO odds_companies(company_id,name,brand) VALUES(537,'bet365','bet365')")
    companies.sync_companies(conn)
    assert dict(
        conn.execute("SELECT company_id,brand FROM odds_companies WHERE company_id IN (537,281)")
    ) == {281: "bet365", 537: "Bet3000"}
    meta = dict(ScheduleID="12", MatchTime="2025,12-1,31,16,00,00")
    assert odds.odds_kickoff(conn, 12, meta) == datetime(2026, 1, 1)
    with pytest.raises(ValueError):
        odds.odds_kickoff(conn, 13, meta)
    html = "handicap.aspx?id=12&companyid=8&l=0 &company=36*&scheid=12&type=1"
    assert odds.vip_company(html, 12, 8, "handicap") == "36*"
    with pytest.raises(ValueError):
        odds.vip_company(html, 12, 3, "handicap")

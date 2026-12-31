from scripts.cross_details import minutes


def test_substitution_order_and_substituted_substitute():
    roster = [
        dict(side=s, player_id=i + b, starter=i <= 11)
        for s, b in [("home", 0), ("away", 20)]
        for i in range(1, 14)
    ]

    def sub(t, a, b):
        return dict(
            side="away", event_type="换人", minute=t, raw=f"/player/1/{a}.html /player/1/{b}.html"
        )

    events = [sub("55'", 21, 32), sub("80'", 33, 32)]
    data = minutes(roster, events, {})
    assert sum(p["minutes"] for p in data) == 1980
    assert {p["player_id"]: p["minutes"] for p in data if p["player_id"] in (21, 32, 33)} == {
        21: 55,
        32: 25,
        33: 10,
    }
    assert not minutes(roster, events, {"换人数": {"away": "3"}})
    assert not minutes(roster, [sub("91'", 21, 32)], {})
    assert not minutes(roster, [sub("80'", 21, 22)], {})
    assert not minutes(roster, events + [dict(side="home", event_type="红牌", minute="89'")], {})


def test_partial_page_resume(monkeypatch):
    import pytest

    from scripts import cross_details

    written = set()

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return self

        def execute(self, sql, args):
            assert "on conflict do nothing" in sql
            written.add(args[:2])

    def partial(*args):
        yield "stats", {"射门": {"home": "8", "away": "9"}}
        yield "lineups", []
        raise ValueError("missing substitution")

    monkeypatch.setattr(cross_details, "sections", partial)
    for _ in range(2):
        with pytest.raises(ValueError):
            cross_details.write_page(Cursor(), dict(fixture_id=1, titan="2"), "d", "page")
    assert written == {(1, "stats")}

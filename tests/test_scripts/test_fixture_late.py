from scripts.fixture_late import compare, movement, resolve, update


def test_starter_overrides_alert_without_changing_earlier_evidence():
    team = compare(
        {"a": "门将"},
        {"b": "门将"},
        {"a": 5, "b": 1},
        {"a": "Old", "b": "New"},
        {"a": "s", "b": "d"},
    )
    assert team["same_unit"][0]["starter"]["name"] == "New"
    assert team["confirmed_over_alert"][0]["player"]["id"] == "b"
    teams = dict(home=dict(team, resolved_names=["New"]), away=dict(team, resolved_names=[]))
    checks = dict(availability=[("New", "d", 7)])
    report = dict(checks=dict(home=checks, away=checks))
    assert not resolve(report, teams)["checks"]["home"]["availability"]
    assert checks["availability"]
    d = dict(pick="3", price_candidate=True, reasons=[], scenarios={"3": "", "0": ""})
    update(d, teams, dict(pairs=[], changes_pp={}), dict(pick="0"), {"3": 1})
    assert (
        not d["purchase"]
        and d["price_candidate"]
        and d["late"]["changed"]
        and "门前保护" in d["scenarios"]["3"]
    )


def test_no_ambiguous_replacement():
    t = compare({"a": "中场"}, {"b": "中场"}, {}, {"a": "Tanaka Ao", "b": "Ao Tanaka"}, {})
    assert t["identity_review"] == ["a", "b"] and not t["same_unit"] and not t["changes_in"]
    assert not compare({"a": "后卫", "b": "后卫"}, {"c": "后卫", "d": "后卫"}, {}, {}, {})[
        "same_unit"
    ]


def test_market_same_provider_before_and_after_only():
    def row(company, hour, home):
        return dict(
            market="europe", company=company, until=f"2026-01-01T{hour}:00", last=[home, 3, 3]
        )

    a = dict(cutoff="2026-01-01T13:00", markets=[row(i, 12, 2) for i in range(3)])
    b = dict(
        cutoff="2026-01-01T16:00",
        markets=[row(0, 15, 3), row(1, 14, 3), row(2, 16, 3), row(3, 15, 3)],
    )
    move = movement(a, b, "2026-01-01T14:00")
    assert len(move["pairs"]) == 1 and move["changes_pp"]["europe"]["3"] < 0


def test_latest_uses_visible_xi_without_rewriting_early(monkeypatch):
    from datetime import datetime

    from scripts import fixture_single as single

    a = dict(
        fixture_id=1,
        home=2,
        away=3,
        event="4",
        kickoff="2026-01-01T12:00",
        cutoff="2026-01-01T09:00",
        probabilities={"3": 0.5, "1": 0.3, "0": 0.2},
    )
    b = dict(
        a,
        cutoff="2026-01-01T11:05",
        probabilities={"3": 0.2, "1": 0.3, "0": 0.5},
        evidence={
            s: dict(
                xi={s + str(i): None for i in range(11)}, observed_at="2026-01-01T03:00:00+00:00"
            )
            for s in ("home", "away")
        },
    )

    class Cursor:
        def fetchone(self):
            return None

        def execute(self, *args):
            pass

        def __iter__(self):
            return iter([("paired-02/early/dyn2", a), ("paired-02/lineup/dyn2", b)])

    for name in ("fixtures", "with_cross_results", "history", "recent"):
        monkeypatch.setattr(single, name, lambda *args: {})
    team = dict(compare({}, {}, {}, {}, {}), resolved_names=[])
    monkeypatch.setattr(single, "inspect", lambda *args: dict(home=team, away=team))
    assert single.run(Cursor(), 1, None, datetime(2026, 1, 1, 10))["lineup_status"] == "pending"
    c = single.run(Cursor(), 1, None, datetime(2026, 1, 1, 11, 10))["comparison"]
    assert c["early"]["decision"]["pick"] == "3"
    assert c["latest"]["decision"]["pick"] == "0"
    assert c["latest"]["market_analysis"]["reference"]["stage"] == "lineup"

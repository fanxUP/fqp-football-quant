from scripts.fixture_decision import decide


def test_reversal_requires_football_and_market():
    p = {"3": 0.5, "1": 0.3, "0": 0.2}
    team = dict(
        season=[1, 1, 2], coverage=4, shots_for_against_on_target_for_against=[11, 15, 4, 6]
    )
    ctx = dict(
        cutoff="2026",
        fundamentals=dict(
            home=team,
            away=dict(
                team, season=[2, 1, 1], shots_for_against_on_target_for_against=[15, 11, 6, 4]
            ),
        ),
    )
    m = dict(checks=dict(home={}, away={}, matchup=[]), warnings=[], lines=[], markets={})
    assert decide(ctx, m, p)["pick"] == "3"
    m["markets"]["欧赔"] = dict(favorite="客胜", lead_pp=10, model_minus_market_pp={})
    d = decide(ctx, m, p)
    assert d["pick"] == "0" and d["spf_break_even"] is None
    team["coverage"] = 2
    assert decide(ctx, m, p)["pick"] == "3"


def test_price_and_availability():
    p = {"3": 0.5, "1": 0.3, "0": 0.2}
    ctx = dict(
        cutoff="2026", official_id=1, official=[dict(market="spf", until="2025", last=[2.4, 3, 3])]
    )
    m = dict(
        checks=dict(home={}, away=dict(availability=[("A", "d", 9), ("B", "s", 6)]), matchup=[]),
        warnings=[],
        lines=[],
        markets={"体彩": dict(favorite="主胜", lead_pp=1, model_minus_market_pp={})},
    )
    note = dict(probabilities=p)
    assert decide(ctx, m, p, note)["price_candidate"]
    ctx["single_spf"] = True
    d = decide(ctx, m, p, note)
    assert d["price_candidate"] and not d["purchase"]
    assert d["profiles"]["0"]["suspended"] == ["B"]
    assert not decide(ctx, m, p, dict(probabilities={"3": 0.4}))["price_candidate"]

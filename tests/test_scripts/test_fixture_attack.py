from datetime import datetime, timedelta

import pytest

from scripts.fixture_attack import Attack, corrected, walk


def game(fid, hours, score=(3, 0)):
    start = datetime(2025, 1, 1) + timedelta(hours=hours)
    return dict(
        fixture_id=fid,
        home=1,
        away=2,
        league="L",
        neutral=False,
        kickoff=start,
        start=start,
        score=score,
    )


@pytest.mark.parametrize("rho", [-0.18, 0.07])
def test_mass_and_marginals(rho):
    original = corrected(3.5, 3.5, 0)
    adjusted = corrected(3.5, 3.5, rho)
    assert min(adjusted.values()) >= 0
    assert sum(adjusted.values()) == pytest.approx(1)
    for side in (0, 2):
        for goal in "01":
            assert sum(
                v - original[k] for k, v in adjusted.items() if k[side] == goal
            ) == pytest.approx(0)


def test_only_completed_results_and_no_target_goals():
    def run(score):
        return [p[0] for _, p in walk([game(4, 4), game(1, 0, score), game(2, 0), game(3, 3)])]

    a, b = run((4, 0)), run((0, 4))
    assert a[:3] == b[:3]
    assert a[3][0] > b[3][0] and a[3][1] < b[3][1]


def test_neutral_and_competition_specific_effect():
    model = Attack()
    f = game(1, 0, (0, 0))
    assert model.predict(dict(f, neutral=True))[0] == [1.35, 1.35]
    model.observe(f["start"], f["league"], f["score"], model.predict(f))
    other = dict(f, home=3, away=4)
    rates, rho, _ = model.predict(other)
    assert rho < 0
    assert rates != model.predict(dict(other, league="B"))[0]
    assert model.predict(dict(other, league="B"))[1] == 0

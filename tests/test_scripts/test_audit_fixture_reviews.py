import pytest

from scripts.audit_fixture_reviews import verify
from scripts.fixture_daily import VERSION, assess


@pytest.mark.parametrize("score", [(0, 0), (3, 0), (0, 1)])
def test_receipt_and_frozen_prediction(score):
    pred = dict(
        fixture_id=1,
        mode="prematch",
        kickoff="2026-12-30T04:00:00",
        probabilities={"3": 0.4, "1": 0.35, "0": 0.25},
    )
    o = dict(
        fixture_id=1,
        prediction=pred,
        version=VERSION,
        event="7",
        league="eng.3",
        saved_at="2026-12-29 18:00:00+00:00",
    )
    r = dict(o, review=assess(pred, {score}), result_ids=[5])
    assert verify(o, r, [r], {score}) == "matched"
    assert verify(o, r, [], {score}) == "missing_receipt"
    assert verify(o, r, [r], {score, (7, 7)}) == "conflict"
    assert verify(o, dict(r, prediction=None), [r], {score}) == "changed"
    r["review"]["brier"] += 0.1
    assert verify(o, r, [r], {score}) == "invalid_review"

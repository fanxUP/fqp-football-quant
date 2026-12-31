from datetime import UTC, datetime, timedelta

import pytest

from scripts.audit_epl_eligibility import classify

START = datetime(2026, 12, 27, 1, tzinfo=UTC)
DECISION = START - timedelta(hours=2)
FREEZE = START + timedelta(days=1)


def sample(**changes):
    row = dict(
        confirmed=True,
        home=1,
        away=2,
        kickoff=START,
        official_kickoff=START,
        known_at=START + timedelta(hours=3),
        mapped_at=DECISION - timedelta(days=1),
        quote_at=DECISION,
        independent=True,
        stop_at=START,
        closing=True,
    )
    return classify({**row, **changes}, FREEZE)


def test_distinct_uses_and_midnight():
    row = sample()
    assert row["decision"].day == 26
    assert row["training"] and row["market_comparison"] and row["strict_backtest"]
    row = sample(stop_at=None, closing=False)
    assert row["training"] and row["market_comparison"] and not row["strict_backtest"]
    assert not sample(independent=False)["market_comparison"]
    assert not sample(independent=False)["strict_backtest"]
    assert sample(quote_at=None, independent=False, stop_at=None, closing=False)["training"]


@pytest.mark.parametrize(
    "change",
    [
        {"known_at": None},
        {"known_at": START - timedelta(minutes=1)},
        {"known_at": FREEZE},
        {"trainer_frozen": "team_below_minimum_history"},
        {"trainer_frozen": "result_observation_missing", "trainer_current": "included"},
        {"fact_eligible": False},
        {"round_id": "playoff"},
        {"mapped_at": FREEZE},
        {"confirmed": False},
        {"home": 2},
        {"official_kickoff": START + timedelta(seconds=1)},
    ],
)
def test_future_or_ambiguous_training_data_rejected(change):
    assert not sample(**change)["training"]


def test_later_quote_or_mapping_cannot_enter_earlier_decision():
    for key in ("quote_at", "mapped_at"):
        row = sample(**{key: DECISION + timedelta(microseconds=1)})
        assert not row["market_comparison"] and not row["strict_backtest"]
    assert not sample(stop_at=DECISION)["strict_backtest"]


@pytest.mark.parametrize(
    ("change", "bucket"),
    [
        ({"confirmed": False, "official": None}, "no_score"),
        ({"official": None}, "reference_only"),
        ({"official_kickoff": START + timedelta(minutes=1)}, "kickoff_conflict"),
        ({"fact_eligible": False}, "fact_ineligible"),
        ({"round_id": "playoff"}, "playoff"),
        ({}, "linked_review"),
    ],
)
def test_review_queue_is_not_training_permission(change, bucket):
    row = sample(**{"official": 9, "known_at": None, **change})
    assert row["review"] == bucket
    assert not row["training"]


def test_observation_cutoff_uses_beijing_and_keeps_unlinked_out_of_the_trainer(monkeypatch):
    from types import SimpleNamespace

    from scripts import audit_epl_eligibility as audit

    def load(conn, *, cutoff_at):
        assert cutoff_at == datetime(2026, 12, 27, 9)
        excluded = SimpleNamespace(match_id=7, reason="result_observation_not_value")
        return SimpleNamespace(
            samples=(SimpleNamespace(match_id=1),), manifest=SimpleNamespace(excluded=(excluded,))
        )

    monkeypatch.setattr(audit, "_load_training_dataset", load)
    rows = audit.trainer_rows(None, START)
    assert audit.trainer_status(rows, 1) == "included"
    assert audit.trainer_status(rows, 7) == "result_observation_not_value"
    assert audit.trainer_status(rows, 3) == "outside_cutoff"
    assert audit.trainer_status(rows, None) == "no_official_link"
    with pytest.raises(ValueError):
        audit.trainer_rows(None, START.replace(tzinfo=None))

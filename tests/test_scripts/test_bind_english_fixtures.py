from unittest.mock import MagicMock

import pytest

from scripts import bind_english_fixtures as binding


@pytest.fixture
def sample(monkeypatch):
    monkeypatch.setattr(binding, "EPL", {13: 1})
    monkeypatch.setattr(binding, "CHAMPIONSHIP", {})
    db = MagicMock()
    row = dict(
        fixture="900",
        batch_id=13,
        home=2,
        away=3,
        competition="36",
        reference_id=None,
        official=None,
        sid=None,
        league_name="英格兰超级联赛",
        kickoff=1,
        start=1,
    )
    db.cursor.return_value.__enter__.return_value.fetchall.return_value = [row]
    return db, row


def test_no_listing_needed(sample):
    conn, row = sample
    assert binding.candidates(conn) == [row]


@pytest.mark.parametrize(
    "change",
    [
        {"away": 2},
        {"reference_id": 1},
        {"official": 1, "sid": "2", "start": 2},
        {"official": 1, "sid": "2", "competition": "37"},
        {"official": 1, "sid": None},
    ],
)
def test_conflicting_identity_is_rejected(sample, change):
    conn, row = sample
    row.update(change)
    with pytest.raises(ValueError):
        binding.candidates(conn)

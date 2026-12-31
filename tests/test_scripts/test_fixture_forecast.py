import json
from datetime import datetime, timedelta

import pytest

from scripts.fixture_forecast import forecast, review

NOW = datetime(2026, 12, 30)
TARGET = dict(fixture_id=10, home=1, away=2, kickoff=NOW, start=NOW, hg=3, ag=1)


def test_cutoff_exclusion_and_orientation():
    earlier = dict(TARGET, fixture_id=11, start=NOW - timedelta(hours=4), home=2, away=1)
    rows = {10: TARGET, 12: dict(earlier, start=NOW - timedelta(hours=3)), 11: earlier}
    record = forecast(TARGET, rows, NOW)
    assert record["samples"] == {"home": [[11, 1, 3]], "away": [[11, 3, 1]]}
    assert sum(record["probabilities"].values()) == pytest.approx(1)
    assert forecast(dict(TARGET, hg=0, jc="abc"), rows, NOW) == record
    assert forecast(TARGET, rows, NOW - timedelta(hours=2))["prior_only"]


def test_review_saved_without_official_link():
    record = json.loads(json.dumps(forecast(TARGET, {}, NOW)))
    later = NOW + timedelta(hours=4)
    assert review(record, {}, later)["status"] == "pending"
    assert review(record, {10: TARGET}, NOW)["status"] == "pending"
    assert review(record, {10: dict(TARGET, away=3)}, later)["status"] == "conflict"
    assert review(record, {10: TARGET}, later)["probability"] == record["probabilities"]["3"]


def test_bad_identity():
    with pytest.raises(ValueError):
        forecast(dict(TARGET, home=2), {}, NOW)

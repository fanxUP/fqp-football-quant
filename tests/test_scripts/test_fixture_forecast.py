import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts.fixture_forecast import forecast, review

NOW = datetime(2026, 12, 30)
ZONE = ZoneInfo("Asia/Shanghai")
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


def test_aware_and_local_timestamps_share_the_beijing_cutoff():
    earlier = dict(TARGET, fixture_id=11, start=NOW - timedelta(hours=4), home=2, away=1)
    rows = {10: TARGET, 11: earlier}
    reference = forecast(TARGET, rows, NOW)
    aware_rows = {
        key: dict(
            row,
            kickoff=row["kickoff"].replace(tzinfo=ZONE),
            start=row["start"].replace(tzinfo=ZONE),
        )
        for key, row in rows.items()
    }
    aware_target = dict(TARGET, kickoff=TARGET["kickoff"].replace(tzinfo=ZONE))
    aware_now = NOW.replace(tzinfo=ZONE)

    assert forecast(aware_target, aware_rows, aware_now) == reference
    record = forecast(aware_target, aware_rows, aware_now)
    assert review(record, aware_rows, aware_now + timedelta(hours=4))["status"] == "matched"


def test_bad_identity():
    with pytest.raises(ValueError):
        forecast(dict(TARGET, home=2), {}, NOW)

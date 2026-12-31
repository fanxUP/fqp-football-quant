from itertools import permutations

import pytest

from scripts.official_cutoff_rehearsal import next_evidence, replay_observations

DAY = "2026-12-26"


def fixture(*times):
    pools = []
    for code, t in zip(("HAD", "HHAD"), times, strict=True):
        pool = {"poolCode": code}
        if t is not None:
            pool.update(poolCloseDate=DAY, poolCloseTime=t)
        pools.append(pool)
    return dict(
        matchId=123,
        matchNumStr="周六001",
        matchDate=DAY,
        matchTime="20:00:00",
        homeTeamId=1,
        awayTeamId=2,
        homeTeamAllName="甲",
        awayTeamAllName="乙",
        poolList=pools,
    )


def initial():
    return next_evidence(None, fixture("19:00", "19:00") | {"had": {"h": "2"}}, DAY)


def test_keep_original_calculator_source_until_valid_replacement():
    old = initial()
    assert "Calculator" in old["source_url"]
    assert next_evidence(old, fixture(None, None), DAY) == old
    new = next_evidence(old, fixture("18:00", "18:00"), DAY)
    assert new["sale_stop_time"] == DAY + "T18:00:00"
    assert "MatchList" in new["source_url"]
    assert new["raw_hash"] != old["raw_hash"]


@pytest.mark.parametrize(
    "times",
    [("", ""), ("18:00", "19:00"), ("19:00", None), ("21:00", "21:00"), ("invalid", "invalid")],
)
def test_revoke_without_resurrection(times):
    revoked = next_evidence(initial(), fixture(*times), DAY)
    assert revoked is None
    assert next_evidence(revoked, fixture(None, None), DAY) is None


@pytest.mark.parametrize(
    "change",
    [
        dict(matchTime="21:00"),
        dict(matchId=321),
        dict(matchNumStr="周六002"),
        dict(homeTeamId=3),
        dict(awayTeamId=None),
        dict(homeTeamAllName="丙"),
        dict(poolList=[{"poolCode": "HAD"}]),
    ],
)
def test_identity_or_scope_change(change):
    assert next_evidence(initial(), fixture(None, None) | change, DAY) is None


@pytest.mark.parametrize(
    "key", ["raw_hash", "source_url", "business_date", "sale_stop_time", "raw_json"]
)
def test_damaged_evidence(key):
    assert next_evidence(initial() | {key: None}, fixture(None, None), DAY) is None


def observation(key, start, end, stop="19:00", endpoint="getMatchCalculatorV1.qry"):
    return dict(
        request_id=key, start=start, received=end, endpoint=endpoint, raw=fixture(stop, stop)
    )


@pytest.mark.parametrize("interval", [(1, 2), (1, 8), (3, 4), (2, 3), (4, 5)])
def test_revocation_and_replay_in_every_arrival_order(interval):

    valid = observation("a", *interval)
    revoke = observation("b", 3, 4, "")
    missing = observation("c", 9, 10, None, "getMatchListV1.qry")
    for order in permutations([valid, revoke, missing, valid]):
        assert replay_observations(order, DAY) is None
        recovered = observation("d", 11, 12, "18:00")
        result = replay_observations([recovered, *order], DAY)
        assert result["request"]["request_id"] == "d"
        assert result["proof"]["sale_stop_time"].endswith("18:00:00")


def test_overlapping_valid_responses_and_transitive_overlap():

    a = observation("a", 1, 3)
    b = observation("b", 1, 5, "18:00")
    c = observation("c", 4, 6)
    for order in permutations([a, b, c]):
        assert replay_observations(order, DAY) is None


def test_request_source_survives_missing_fields_and_late_write():

    a = observation("a", 1, 2)
    b = observation("b", 3, 4, None, "getMatchListV1.qry")
    result = replay_observations([b, a, a], DAY)
    assert "MatchList" in result["proof"]["source_url"]
    assert result["request"] == {k: v for k, v in a.items() if k != "raw"}


@pytest.mark.parametrize(
    "change", [dict(received=0), dict(start=None), dict(endpoint="unknown"), dict(request_id="")]
)
def test_bad_metadata(change):

    a = observation("a", 1, 2)
    with pytest.raises(ValueError):
        replay_observations([a | change], DAY)
    with pytest.raises(ValueError):
        replay_observations([a, a | dict(received=3)], DAY)


def test_timeout_must_not_carry_a_response():
    with pytest.raises(ValueError, match="invalid failure"):
        replay_observations([observation("lost", 1, 3) | {"failure": "timeout"}], DAY)

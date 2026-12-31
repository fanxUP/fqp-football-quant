import pytest

from scripts.audit_english_reference import compare


def test_rank_difference_is_reported_but_statistics_conflict_blocks():
    scopes = ("all", "home", "away")
    row = dict(
        team={"id": 5},
        played=1,
        won=1,
        drawn=0,
        lost=0,
        goalsFor=2,
        goalsAgainst=1,
        goalDifference=1,
        points=3,
        form=["W"],
        rank=1,
    )
    tables = {scope: {"rows": [row]} for scope in scopes}
    baseline = {
        ("英超", "2026", scope, "19"): {
            "球探场胜平负进失净": "1/1/0/0/2/1/1",
            "球探积分": "3",
            "球探赛果近五": "W",
            "球探排名": "2" if scope == "home" else "1",
        }
        for scope in scopes
    }
    assert compare(tables, baseline.copy(), "英超", "2026", {5: 19}) == [
        ("英超", "2026", "home", "19", 1, 2)
    ]
    row["points"] = 4
    with pytest.raises(ValueError, match="统计或近况"):
        compare(tables, baseline, "英超", "2026", {5: 19})

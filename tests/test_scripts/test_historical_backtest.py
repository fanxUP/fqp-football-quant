from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from scripts.english_score_history import Game, to_game
from scripts.historical_backtest import historical_dataset, simulate

START = datetime(2024, 8, 1, 15, tzinfo=UTC)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


def game(i=1, **changes):
    original = Game(
        mid=i,
        league=36,
        season="2024-2025",
        home=11,
        away=22,
        kickoff=START + i * DAY,
        goals=(1, 0),
        batch=13,
    )
    return replace(original, **changes)


def row(**changes):
    return dict(
        dict(
            fixture="10",
            competition="36",
            season="2024-2025",
            batch_id=13,
            home=11,
            away=22,
            confirmed=True,
            original_score=True,
            home_goals=2,
            away_goals=1,
            kickoff=START,
            round_id="r1",
            fact_eligible=None,
            official_kickoff=None,
            score_scope="source_reported_full_match",
            official=None,
            source_acquired_at=None,
            reference_imported_at=START + 1000 * DAY,
        ),
        **changes,
    )


def test_no_system_time_or_official_match_required():
    source = row()
    match = to_game(source, {})
    assert match == to_game(
        row(source_acquired_at=START + 1000 * DAY, reference_imported_at=None), {}
    )
    assert match.goals == (2, 1) and match.exclusion is None
    assert match.release == START + 3 * HOUR
    dataset = historical_dataset([match], 36, START + 4 * HOUR, min_matches=1)
    assert len(dataset.samples) == 1
    assert dataset.manifest.selection_version.startswith("historical-scores/")
    assert dataset.samples[0].result_available_at is None
    assert dataset.samples[0].result_first_acquired_at is None
    assert "league_reference" in dataset.samples[0].label_source


def test_actual_finish_takes_precedence_strict_boundary_and_delay():
    match = game(finished_at=START + DAY + 2 * HOUR)
    for hours, expected in ((1, 0), (2, 0), (2.1, 1)):
        assert (
            len(historical_dataset([match], 36, START + DAY + hours * HOUR, min_matches=1).samples)
            == expected
        )
    match = game(alternate=START + DAY + HOUR)
    assert match.decision == START + DAY - 2 * HOUR
    assert match.release == START + DAY + 4 * HOUR
    assert not historical_dataset([match], 36, match.release, min_matches=1).samples
    assert game(alternate=START + DAY - HOUR).decision == START + DAY - 3 * HOUR


@pytest.mark.parametrize(
    "change",
    [
        dict(goals=(-1, 0)),
        dict(goals=(True, 0)),
        dict(home=22),
        dict(home=None),
        dict(finished_at=START),
        dict(kickoff=START.replace(tzinfo=None)),
        dict(league=3),
    ],
)
def test_reject_invalid_fixture(change):
    with pytest.raises(ValueError):
        game(**change)


@pytest.mark.parametrize(
    "changes",
    [
        dict(round_id="playoff"),
        dict(fact_eligible=False),
        dict(score_scope="unknown"),
        dict(official_kickoff=START + HOUR),
    ],
)
def test_do_not_relax_non_temporal_quality_checks(changes):
    candidate = to_game(row(**changes), {})
    assert candidate.exclusion
    assert not historical_dataset([candidate], 36, START + DAY, min_matches=1).samples


def test_schedule_is_not_a_zero_zero_and_missing_teams_cannot_use_future_counts():
    played = [game(1), game(2), game(3, goals=None), game(4, league=37), game(6)]
    selection = historical_dataset(played, 36, START + 5 * DAY)
    assert not selection.samples
    assert [e.match_id for e in selection.manifest.excluded] == [1, 2]
    assert len(historical_dataset(played, 36, START + 7 * DAY).samples) == 3
    with pytest.raises(ValueError):
        historical_dataset(played + [game(1)], 36, START + 5 * DAY)
    with pytest.raises(ValueError):
        simulate(played, START.replace(tzinfo=None))


def history():
    # Four teams, six matches each. All models have enough history before the probe.
    games = []
    for i in range(1, 13):
        home, away = [(1, 2), (3, 4), (1, 3), (2, 4), (4, 1), (3, 2)][(i - 1) % 6]
        games.append(game(i, home=home, away=away, goals=(i % 3, i % 2)))
    return games


def test_score_mutations_and_missing_future_do_not_change_frozen_forecasts():
    past = history()
    kickoff = START + 14 * DAY
    targets = [game(13, home=1, away=4, kickoff=kickoff), game(14, home=2, away=3)]
    future = game(15, home=1, away=2)
    base = past + targets + [future]

    def run(games):
        result = simulate(games, START + 16 * DAY)
        return {r["id"]: r for r in result["matches"]}

    actual = run(base)
    first = actual[13]["forecast"]
    assert set(first["probabilities"]) == {"elo", "maher_poisson", "dixon_coles", "league_rate"}
    assert first["training_count"] == 12
    assert actual[14]["forecast"]["manifest"] == first["manifest"]
    assert actual[15]["forecast"]["training_count"] == 14
    for vector in first["probabilities"].values():
        assert sum(vector.values()) == pytest.approx(1)
    for goals in ((0, 9), None):
        changed = run(list(reversed(past + [replace(g, goals=goals) for g in targets + [future]])))
        assert changed[13]["forecast"] == first
        assert changed[14]["forecast"] == actual[14]["forecast"]
        assert changed[15]["forecast"]["manifest"] != actual[15]["forecast"]["manifest"]
        assert changed[13]["score"] != actual[13]["score"]
    assert run(past + targets)[13]["forecast"] == first
    assert run(base + [game(20, kickoff=START, league=37, home=1, away=2)])[13]["forecast"] == first
    assert run([replace(past[0], goals=(0, 4))] + base[1:])[13]["forecast"] != first


def test_no_score_visible_until_end_and_no_unplayed_match_enters_fit():
    target = game(13, home=1, away=4)
    later = game(14, home=2, away=3)
    games = history() + [target, later]
    report = simulate(games, target.release)
    rows = {r["id"]: r for r in report["matches"]}
    assert rows[13]["score"] is None and rows[13]["forecast"]
    assert rows[14]["score"] is None and not rows[14]["forecast"]
    assert report["leagues"]["36"]["final"]["maher_poisson"]["n_matches"] == 12
    assert report["metrics"]["all"]["elo"]["n"] == 2  # games 11 and 12 already scored
    final = simulate(games, target.release + HOUR)
    assert final["metrics"]["all"]["elo"]["n"] == 3
    assert final["leagues"]["36"]["final"]["maher_poisson"]["n_matches"] == 13


def test_fitter_never_receives_unreleased_scores_even_if_selector_changes(monkeypatch):
    from scripts import historical_backtest as replay

    originals = history()
    pivot = START + 13 * DAY
    originals += [
        game(13, home=1, away=2, kickoff=pivot - 6 * HOUR, finished_at=pivot - HOUR),
        game(14, home=3, away=4, kickoff=pivot - 5 * HOUR),
        game(15, kickoff=pivot, home=1, away=3),
        game(16, kickoff=pivot, home=4, away=2),
        game(17, kickoff=pivot + DAY, goals=None),
        game(18, kickoff=pivot + 2 * DAY, exclusion="playoff"),
    ]
    calls = []
    fit = replay.fit_history

    def record(prefix, league, cutoff):
        calls.append(cutoff)
        assert all(
            not r.exclusion and r.goals and r.release < cutoff and r.league == league
            for r in prefix
        )
        return fit(prefix, league, cutoff)

    monkeypatch.setattr(replay, "fit_history", record)
    report = replay.simulate(originals, pivot + 3 * DAY)
    assert calls.count(pivot - 2 * HOUR) == 1
    assert len(calls) == report["leagues"]["36"]["windows"] + 1
    assert (
        next(row for row in report["matches"] if row["id"] == 15)["forecast"]["training_count"]
        == 12
    )
    assert report["leagues"]["36"]["final"]["maher_poisson"]["n_matches"] == 16


def test_cross_source_review_does_not_allow_a_new_schedule_discrepancy():
    from scripts.english_score_history import timing_reviews

    reviews = timing_reviews()
    for mid, (start, other, kind) in reviews.items():
        original = row(fixture=mid, kickoff=start)
        g = to_game(original, reviews)
        if kind == "kickoff_range":
            assert g.decision == min(start, other) - 2 * HOUR
            assert g.release == max(start, other) + 3 * HOUR
            assert g.exclusion is None
        else:
            assert g.exclusion == "unverified_replay"
        with pytest.raises(ValueError):
            to_game({**original, "kickoff": start + DAY}, reviews)


def test_earlier_cutoff_does_not_expose_later_answers_even_in_final_parameters():
    games = history() + [game(13, home=1, away=2), game(14, home=3, away=4)]
    now = games[12].decision + HOUR
    assert simulate(games, now) == simulate(
        games[:12] + [replace(g, goals=(0, 9)) for g in games[12:]], now
    )


def test_manifest_identity_is_verifiable_and_calibration_has_matching_support():
    from scripts.model_artifact_identity import training_manifest_sha256

    games = history() + [game(i, home=1, away=4, goals=(i % 3, i % 2)) for i in range(13, 24)]
    report = simulate(games, START + 24 * DAY)
    params = report["leagues"]["36"]["final"]["maher_poisson"]
    manifest = params["training_manifest"]
    assert training_manifest_sha256(manifest) == manifest["sha256"]
    assert manifest["cutoff_at"] == "2024-08-25T23:00:00.000000"
    for metric in report["metrics"]["all"].values():
        assert sum(b["count"] for b in metric["top_calibration"]["bins"]) == metric["n"]
        assert 0 <= metric["top_calibration"]["ece"] <= 1

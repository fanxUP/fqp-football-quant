from apps.backend.src.services.english_form import split_history


def game(time, source, official=None, home=1, away=2, goals=1):
    return time, "A", "B", goals, 2, "league", home, away, official, source


def test_current_match_with_earlier_source_time_and_simultaneous_games_are_excluded():
    rows = [
        game(13, 101),
        game(12, 102),
        game(11, 103),
        game(10, 104, 40),
        game(10, 105),
        game(9, 106, goals=None),
        game(8, 107, goals=-1),
        game(7, 108, home=2, away=1),
    ]
    meetings, form = split_history(rows, 40, 1, 2, 12)
    assert meetings == [(*rows[-1][:6], False)]
    assert form[1] == meetings
    assert form[2] == [(*rows[-1][:6], True)]


def test_deduplicate_before_limiting_form_and_keep_all_meetings():
    rows = [game(10, 1, 3), game(9, 2, 3), game(8, 3), game(8, 3)]
    rows += [game(i, i + 10) for i in range(7, 0, -1)]
    meetings, form = split_history(rows, 50, 1, 2, 11)
    assert len(meetings) == 9
    for team in (1, 2):
        assert [r[0] for r in form[team]] == [10, 8, 7, 6, 5]


def test_teams_have_independent_histories_without_padding():
    meetings, form = split_history([game(2, 10, away=3), game(1, 11, home=4)], 90, 1, 2, 3)
    assert meetings == []
    assert [r[0] for r in form[1]] == [2]
    assert [r[0] for r in form[2]] == [1]


def test_earlier_target_cutoff_also_applies_to_finish_and_official_update():
    rows = [
        game(10, 1, 40) + (13, None),
        game(7, 2) + (11, None),
        game(6, 3) + (9, 11),
        game(5, 4) + (8, 10),
    ]
    meetings, _ = split_history(rows, 40, 1, 2, 12)
    assert [r[0] for r in meetings] == [5]


def test_unverified_replay_and_finish_at_cutoff_are_excluded():
    rows = [game(8, 2798225), game(7, 5) + (10,), game(5, 4) + (8,)]
    meetings, _ = split_history(rows, 99, 1, 2, 10)
    assert [r[0] for r in meetings] == [5]

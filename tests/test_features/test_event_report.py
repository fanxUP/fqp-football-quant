from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from scripts.features import event_report as reports
from scripts.features import listed_context, season_prefix
from scripts.sources.titan007 import cli, store


def response(pre=False):
    status = dict(state="pre" if pre else "post", completed=not pre)
    return httpx.Response(
        200,
        request=httpx.Request("GET", "https://example.invalid"),
        json=dict(header=dict(id="7", competitions=[dict(id="7", status=dict(type=status))])),
    )


def test_shared_report(tmp_path, monkeypatch):
    from scripts import fixture_archive, live_squads

    monkeypatch.setattr(live_squads, "ROOT", tmp_path)
    get = Mock(side_effect=[response(True), response()])
    reports.summary(tmp_path, 7, get, pre=True)
    reports.summary(tmp_path, 7, get, pre=True)
    reports.summary(tmp_path, 7, get)
    monkeypatch.setattr(httpx, "get", get)
    fixture_archive.fetch_post(tmp_path / "post", dict(event=7, league="eng.1"))
    assert (tmp_path / "post/r7.json").exists()
    assert get.call_count == 2


def test_backoff(tmp_path, monkeypatch):
    clock = Mock(return_value=100)
    monkeypatch.setattr(reports, "time", SimpleNamespace(time=clock))
    get = Mock(side_effect=[httpx.ReadTimeout("timeout"), response(True), response()])
    with pytest.raises(httpx.ReadTimeout):
        reports.summary(tmp_path, 7, get)
    with pytest.raises(reports.Deferred):
        reports.summary(tmp_path, 7, get)
    clock.return_value = 221
    with pytest.raises(ValueError):
        reports.summary(tmp_path, 7, get)
    assert not (tmp_path / "summary-7.json").exists()
    clock.return_value = 2100
    reports.summary(tmp_path, 7, get)
    assert get.call_count == 3 and not (tmp_path / "summary-7.retry").exists()


def test_sparse_history(tmp_path, monkeypatch):
    monkeypatch.setattr(listed_context, "CACHE", tmp_path)
    now = datetime(2027, 1, 12)
    first = now - timedelta(days=10)

    def row(i, finished):
        return (
            1,
            now.date(),
            "3",
            i,
            first + timedelta(days=i),
            1,
            2,
            "finished" if finished else "scheduled",
            1,
            0,
        )

    covered = set()
    start, games = season_prefix.prefix(
        [row(0, False), row(3, True), row(10, False)],
        first.date(),
        now,
        [(now, [1, 2])],
        covered=covered,
    )
    assert list(games) == ["titan007:3"]
    client = Mock()
    client.get_uniform_league_matches.return_value = {"value": {"matchList": []}}
    listed_context.season_rows(client, 1, 1, start, now.date(), now, covered=covered)
    assert [
        (c.kwargs["start_date"], c.kwargs["end_date"])
        for c in client.get_uniform_league_matches.call_args_list
    ] == [("2027-01-11", "2027-01-12"), ("2027-01-02", "2027-01-02")]


def test_asset_gaps(tmp_path, monkeypatch):
    args = SimpleNamespace(
        db=str(tmp_path / "a.db"),
        out_dir=str(tmp_path),
        type=["player"],
        fill_missing=True,
        limit=3,
    )
    client = Mock()
    monkeypatch.setattr(cli, "make_client", lambda *a, **kw: client)
    client.get.return_value = "/Image/player/images/7/a.png"
    client.get_bytes.return_value = (b"x" * 100, "image/png")
    with store.connection_scope():
        db = store.connect(args.db)
        db.execute("insert into player_directory(player_id,name) values(7,'a'),(8,'b')")
        db.commit()
        cli.cmd_assets(args)
        cli.cmd_assets(args)
        assert client.get.call_count == 2 and client.get_bytes.call_count == 1
        (tmp_path / "players/7.png").unlink()
        cli.cmd_assets(args)
        assert client.get.call_count == 2 and client.get_bytes.call_count == 2
        for url in ["a.png", "a.png", "b.png"]:
            cli._download_all(client, db, "team_logo", [(7, "team", url)], args.out_dir)
        assert client.get_bytes.call_count == 4

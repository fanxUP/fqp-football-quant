from copy import deepcopy

from scripts.fixture_report import recap, render


def sample():
    p = {"3": 0.4, "1": 0.29, "0": 0.31}
    a = dict(
        home=1,
        away=2,
        league="eng.3",
        kickoff="2026-12-31T04:15:00",
        cutoff="2026-12-30T12:00:00",
        probabilities=p,
    )
    profile = dict(
        prior=None,
        season=None,
        net_target=None,
        concentration=None,
        suspended=[],
        doubtful=[],
        tactics=None,
    )
    d = dict(
        outcome="客胜",
        purchase=False,
        purchase_reason="缺报价",
        profiles={"3": profile, "0": profile},
        matchup=[],
        reasons=[],
        scenarios={},
        spf_break_even=None,
        limit="未校准",
    )
    row = dict(
        context=dict(cutoff=a["cutoff"]),
        prices={},
        decision=d,
        football=p,
        market_analysis=dict(markets={}, lines=[], missing=["体彩"]),
    )
    return dict(
        early=a,
        fixture_id=1,
        model="dyn2",
        comparison=dict(early=row, latest=row),
        review=dict(status="pending"),
        lineup_status="pending",
    )


def test_original_is_distinct_and_not_changed():
    data = sample()
    original = deepcopy(data)
    output = render(data, names={1: "甲", 2: "乙"})
    assert data == original
    assert "甲 vs 乙" in output and "主胜|缺报价|客胜|否" in output
    assert "赛前复核" in output and "暂不评分" in output
    assert all(f"## {i}　" in output for i in range(1, 11))
    assert "尚未确认" in output and "缺少 体彩" in output


def test_post_only_changes_review():
    data = sample()
    del data["comparison"]["latest"]
    pending = render(data)
    data["review"] = dict(
        status="matched",
        actual="0",
        score=[0, 1],
        early=dict(football=dict(hit=False, brier=0.8, actual_probability=0.31), decision_hit=True),
        process=dict(events=[dict(kind="Goal", side="away", time="88'", score=[0, 1])]),
    )
    done = render(data)
    assert pending.split("## 10")[0] == done.split("## 10")[0]
    assert "历史回放" in done and "原方向未中" in done and "综合回放命中" in done
    assert "88'　客队进球" in done


def test_no_forecast_or_no_verified_score():
    assert "缺已保存预测" in render(dict(fixture_id=4))
    lines = []
    recap(lines, dict(status="conflict", score=[2, 1]))
    assert "2比1" not in str(lines)


def test_archive_keeps_actual_picks_and_excludes_replay(tmp_path, monkeypatch):
    from datetime import datetime

    from scripts import fixture_archive as archive

    data = sample()
    data["early"]["event"] = "42"
    row = data["comparison"]["latest"]
    row["decision"].update(pick="0", cutoff=data["early"]["cutoff"])
    row.update(market=None)

    def publish(time):
        at = datetime.fromisoformat(time)
        monkeypatch.setattr(archive, "now", lambda: at)
        row["context"]["cutoff"] = time
        archive.publish(("", {}), tmp_path, data)

    publish("2026-12-30T17:00:00")
    first = tmp_path / "live/1/stage-early.json"
    saved = first.read_bytes()
    data["lineup"] = {"stage": "lineup"}
    row["decision"].update(pick="3", outcome="主胜")
    publish("2026-12-31T03:30:00")
    publish("2026-12-31T04:05:00")
    row["decision"].update(pick="0", outcome="客胜")
    data["review"] = dict(status="matched", actual="0", score=[0, 1])
    publish("2026-12-31T08:00:00")
    publish("2026-12-31T08:01:00")
    assert saved == first.read_bytes()
    archive.save(tmp_path / "replay/2/review.json", {})
    metrics = archive.evaluate(tmp_path)
    assert metrics["matches"] == 1
    assert metrics["paired"]["lost"] == metrics["paired"]["n"] == 1
    assert metrics["stages"]["提前赛前"]["decision_hits"] == 1
    assert metrics["stages"]["确认首发"]["decision_hits"] == 0
    pages = archive.read(tmp_path / "fixture-1.json")["pages"]
    assert len(pages) == 3 and "综合判断未中" in pages[0]["markdown"]
    assert "客胜 → 主胜" in pages[1]["markdown"]
    assert "全场" not in pages[2]["markdown"] and "历史回放" not in str(pages)


def test_no_backdating_and_late_start(tmp_path, monkeypatch):
    from datetime import datetime

    from scripts import fixture_archive as archive

    data = sample()
    row = data["comparison"]["latest"]
    row.update(market=None)
    at = datetime.fromisoformat("2026-12-31T03:31:00")
    monkeypatch.setattr(archive, "now", lambda: at)
    archive.publish(("", {}), tmp_path, data)
    assert (tmp_path / "live/1/stage-close.json").exists()
    assert archive.select(data, {}, datetime.fromisoformat(data["early"]["kickoff"])) is None


def test_requested_update_once_without_changing_original(tmp_path, monkeypatch):
    from datetime import datetime

    from scripts import fixture_archive as archive

    data = sample()
    data["comparison"]["latest"]["market"] = None
    folder = tmp_path / "live/1"
    at = datetime.fromisoformat("2026-12-30T18:00:00")
    monkeypatch.setattr(archive, "now", lambda: at)
    archive.publish(("", {}), tmp_path, data)
    original = (folder / "stage-early.json").read_bytes()
    assert archive.requested_stage(data, folder, at) == "supplement"
    data["comparison"]["latest"]["supplement"] = {"issues": {"europe.js": "ValueError"}}
    archive.publish(("", {}), tmp_path, data)
    assert archive.requested_stage(data, folder, at) is None
    assert (folder / "stage-early.json").read_bytes() == original
    pages = archive.read(tmp_path / "fixture-1.json")["pages"]
    assert len(pages) == 2 and "europe.js" in pages[0]["markdown"]
    assert "europe.js" not in pages[1]["markdown"]
    assert (
        archive.requested_stage(data, folder, datetime.fromisoformat(data["early"]["kickoff"]))
        is None
    )


def test_market_only_and_formation_evidence(tmp_path):
    from scripts.fixture_fundamentals import style, supplements

    assert supplements(tmp_path, {}) == ({}, None)
    rows = [
        dict(formation=x, possession=y)
        for x, y in [("4-3-3", "50%"), ("4-3-3", "60"), ("4-2-3-1", None)]
    ]
    result = style(rows, [r["formation"] for r in rows])
    assert "55%" in result and "若由双后腰" in result


def test_early_without_quote_then_priced_and_upgraded(tmp_path, monkeypatch):
    from datetime import datetime

    import pytest

    from scripts import fixture_archive as archive
    from scripts.fixture_case import grade

    data = sample()
    data["model"] = "form5"
    data["early"].update(fixture_id=1, version="form5-poisson/v1")
    row = data["comparison"]["latest"]
    row.update(market=None, football={"0": 0.4, "1": 0.2, "3": 0.4})
    assert grade(row, "3")["football"]["hit"]

    def publish(hour):
        monkeypatch.setattr(archive, "now", lambda: datetime(2026, 12, 30, hour))
        archive.publish(("", {}), tmp_path, data)

    publish(16)
    folder = tmp_path / "live/1"
    original = (folder / "stage-early.json").read_bytes()
    data["early"]["version"] = "paired-02/early/dyn2"
    data["model"] = "dyn2"
    row.update(market=row["football"])
    publish(17)
    assert (folder / "stage-quote.json").exists()
    row["context"]["selling_spf"] = True
    publish(18)
    assert (folder / "stage-opening.json").exists()
    assert (folder / "stage-early.json").read_bytes() == original
    md = archive.read(tmp_path / "fixture-1.json")["pages"][0]["markdown"]
    assert "提前赛前 FORM5" in md and "首次赔率复核 DYN2" in md and "最高概率并列" in md
    data["early"]["home"] = 999
    with pytest.raises(ValueError, match="forecast conflict"):
        publish(19)

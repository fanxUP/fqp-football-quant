"""Isolated cross-competition history for the English reference cohort (Beijing time)."""

import csv
import json
import os
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts.english_analysis import ROOT, analyze, fixtures, record
from scripts.incremental import enabled
from scripts.sources.titan007.leagues import (
    _iter_cup_match_rows,
    normalize_cup_results,
    normalize_results,
    parse_cup_js,
    parse_league_js,
)

DIR = (Path.home() if enabled() and os.getenv("FQP_SANDBOX") else ROOT) / "data/analysis/stage4"
CUPS = (90, 84, 103, 113, 2187, 144, 385, 109, 2595, 41)
ANNUAL = (385, 109, 304, 2595, 41)


def sources():
    for y in range(2024, 2027):
        for c in CUPS:
            yield f"{y}_c{c}"
        for stage in [135, 136, 138] if y < 2026 else [135]:
            yield f"{y}_s39_{stage}"
    yield "2025_c304"


def fetch():
    from scripts.sources.titan007.client import TitanClient, acquisition_session

    DIR.mkdir(parents=True, exist_ok=True)
    with acquisition_session(DIR, 48):
        client = TitanClient()
        for key in sources():
            path = DIR / key
            if path.exists():
                continue
            y, k = key.split("_", 1)
            season = y if int(k[1:].split("_")[0]) in ANNUAL else f"{y}-{int(y) + 1}"
            url = f"https://zq.titan007.com/jsData/matchResult/{season}/{k}.js"
            body = client.get(url, referer="https://zq.titan007.com/")
            if "arrTeam" not in body:
                raise ValueError(key)
            path.write_text(body)
        for mid in ("2591256", "2771125", "2750136"):
            for prefix, url in (
                ("d", f"https://live.titan007.com/detail/{mid}cn.htm"),
                ("a", f"https://zq.titan007.com/analysis/{mid}cn.htm"),
            ):
                path = DIR / f"{prefix}{mid}"
                if not path.exists():
                    path.write_text(client.get(url, referer="https://zq.titan007.com/"))


def load_file(path, teams):
    y, k = path.name.split("_", 1)
    cup = k.startswith("c")
    cid = int(k[1:].split("_")[0])
    d = (parse_cup_js if cup else parse_league_js)(path.read_text())
    if d["league"][0] != cid:
        raise ValueError(path)
    names = {t[0]: t[1] for t in d["teams"]}
    neutral = set()
    if cup:
        for group in d["groups"].values():
            for r in _iter_cup_match_rows(group, cid):
                if len(r) > 23 and str(r[23]) == "1":
                    neutral.add(r[0])
        rows = normalize_cup_results(d, y, cid)
    else:
        if k == "s39_136":
            d["rounds"] = {
                n: [leg for tie in ties for leg in tie[4:]] for n, ties in d["rounds"].items()
            }
        rows = normalize_results(d, y)
        if len(rows) != {"s39_135": 552, "s39_136": 4, "s39_138": 1}[k]:
            raise ValueError(path)
        if k == "s39_138":
            neutral.update(r["match_id"] for r in rows)
    for r in rows:
        a, b = r["home_id"], r["away_id"]
        if not ({a, b} & teams.keys()):
            continue
        t = datetime.fromisoformat(r["match_time"])
        if (
            t.year not in ({int(y)} if cid in ANNUAL else {int(y), int(y) + 1})
            or r["league_id"] != cid
        ):
            raise ValueError(r)
        mid = r["match_id"]
        if not mid or not a or not b or a == b:
            raise ValueError(r)
        yield dict(
            titan=str(mid),
            competition=d["league"][4] if cup else "英甲",
            file=path.name,
            start=t,
            end=t + timedelta(hours=3),
            home=teams.get(a, -a),
            away=teams.get(b, -b),
            home_source=a,
            away_source=b,
            home_name=names[a],
            away_name=names[b],
            hg=r["home_score"],
            ag=r["away_score"],
            hh=r["home_half"],
            ah=r["away_half"],
            neutral=mid in neutral,
            status=r["status"],
            note=r["note"],
        )


def eligible(g, cutoff):
    return (
        g["end"] < cutoff
        and g.get("timing_verified", True)
        and g.get("status", -1) == -1
        and all(isinstance(g[k], int) and g[k] >= 0 for k in ("hg", "ag"))
    )


def metrics(games, team, side, cutoff):
    past = [r for r in games if eligible(r, cutoff)]
    out = {
        "间隔小时": (cutoff - past[0]["start"]).total_seconds() / 3600 if past else None,
        "近14天": sum(cutoff - r["start"] <= timedelta(days=14) for r in past),
    }
    for label, subset in [
        ("近5", past[:5]),
        ("近10", past[:10]),
        ("同主客5", [r for r in past if r[side] == team and not r.get("neutral")][:5]),
    ]:
        v = record(subset, team)
        out[label] = f"{v['wins']}胜{v['draws']}平{v['losses']}负 {v['gf']}:{v['ga']}"
        out[label + "样本"] = " ".join(v["samples"])
    return out


def save(name, rows):
    path = DIR / (name + ".csv")
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def enrich(base, extra, now):
    # Separate target list: non-league matches may affect form but never league points.
    history = base + [
        dict(
            g,
            fixture_id="titan007:" + g["titan"],
            timing_verified=True,
            batch_id=None,
            round_id=None,
        )
        for g in extra
        if eligible(g, now)
        or (g["status"] == 0 and g["start"] >= now and g["hg"] is None and g["ag"] is None)
    ]
    history.sort(key=lambda x: x["start"], reverse=True)
    temp = DIR / "跨赛事分析.tmp"
    with temp.open("w") as f:
        for g in base:
            out = analyze(history, g, now)
            if out["verified"] and out["markets"] is None:
                raise RuntimeError("odds unavailable")
            print(json.dumps(out, ensure_ascii=False), file=f)
    temp.replace(DIR / "跨赛事分析.jsonl")


def evidence(base, extra):
    """Report acquisition coverage only. Historical pages have no publication timestamp."""
    from scripts.sources.titan007.analysis import parse_zq_analysis
    from scripts.sources.titan007.parsers import parse_detail_page

    matches = {g["titan"]: g for g in base + extra}
    rows = []
    for mid in ("2591256", "2771125", "2750136"):
        page = DIR / f"d{mid}"
        analysis = DIR / f"a{mid}"
        if not (page.exists() and analysis.exists()):
            continue
        d = parse_detail_page(page.read_text(), int(mid))
        a = parse_zq_analysis(analysis.read_text())
        g = matches[mid]
        if (
            a["meta"]["match_id"] != int(mid)
            or datetime.fromisoformat(d["header"]["kickoff"]) != g["start"]
            or any(d["header"][s] != g[s] for s in ("home_name", "away_name"))
        ):
            raise ValueError(mid)
        rows.append(
            {
                "比赛": mid,
                "主队": g["home_name"],
                "客队": g["away_name"],
                "技术统计项": len(d["stats"]),
                "事件": len(d["events"]),
                "首发": sum(x["starter"] for x in d["lineups"]),
                "名单人数": len(d["lineups"]),
                "球员有编号": sum(bool(x["player_id"]) for x in d["lineups"]),
                "缺阵记录": len(a["injuries"]),
                "统计字段": "、".join(d["stats"]),
                "首次公布时间": "未知",
            }
        )
    if rows:
        save("技术与阵容抽查", rows)


def run(export=False):
    import psycopg2

    now = datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    with closing(
        psycopg2.connect(
            os.getenv("DATABASE_URL") or "dbname=fqp", options="-c default_transaction_read_only=on"
        )
    ) as conn:
        cur = conn.cursor()
        base = fixtures(cur)
        cur.execute(
            "select source_team_id,team_id from football_team_source_links where source_name='titan007' and id_system='league_team'"
        )
        names = {x[s]: x[s + "_name"] for x in base for s in ("home", "away")}
        teams = {int(a): b for a, b in cur.fetchall() if b in names}
    if len(teams) != 49 or set(teams.values()) != names.keys():
        raise ValueError("cohort")
    extra = []
    friendly = []
    for key in sources():
        if not (DIR / key).exists():
            raise FileNotFoundError(key)
        group = list(load_file(DIR / key, teams))
        print(key, len(group), Counter(g["status"] for g in group))
        if key.endswith("_c41"):
            friendly.extend(
                g for g in group if eligible(g, now) and g["start"] >= datetime(2024, 7, 1)
            )
        else:
            extra.extend(group)
    if friendly:
        save("友谊赛另列", friendly)
    by = defaultdict(list)
    ids = set()
    seen = set()
    for g in base + extra:
        if g["titan"] in ids:
            raise ValueError(g)
        ids.add(g["titan"])
        for s in ("home", "away"):
            team = g[s]
            if team not in names:
                continue
            if eligible(g, now):
                key = team, g["start"]
                if key in seen:
                    raise ValueError(g)
                seen.add(key)
                by[team].append(g)
    for games in by.values():
        games.sort(key=lambda g: g["start"], reverse=True)
    valid = [g for g in extra if eligible(g, now)]
    save("补充赛果", valid)
    if len(valid) < len(extra):
        save(
            "未计入",
            [
                dict(
                    g,
                    原因="赛程未完赛"
                    if g["status"] == 0 and g["start"] >= now
                    else ("推迟" if g["status"] == -14 else "状态或比分待核"),
                )
                for g in extra
                if not eligible(g, now)
            ],
        )
    comps = sorted(set(g["competition"] for g in valid))
    summary = []
    for team, name in names.items():
        counts = Counter(g["competition"] for g in by[team] if "file" in g)
        summary.append(
            {
                "球队": name,
                "新增": counts.total(),
                "另列友谊赛": sum(team in (g["home"], g["away"]) for g in friendly),
                **{c: counts[c] for c in comps},
            }
        )
    save("球队赛事", summary)
    result = []
    for g in base:
        if not eligible(g, now):
            continue
        for s in ("home", "away"):
            team = g[s]
            games = by[team]
            pre = metrics([r for r in games if "file" not in r], team, s, g["early"])
            post = metrics(games, team, s, g["early"])
            result.append(
                {
                    "比赛": g["titan"],
                    "开球": g["early"],
                    "球队": names[team],
                    "位置": s,
                    **{
                        prefix + k: v
                        for prefix, m in [("原", pre), ("补", post)]
                        for k, v in m.items()
                    },
                }
            )
    save("逐场对比", result)
    print(
        len(valid),
        len(result),
        Counter(g["competition"] for g in valid),
        {k: sum(r["原" + k] != r["补" + k] for r in result) for k in pre},
    )

    evidence(base, extra)
    if export:
        enrich(base, extra, now)


if __name__ == "__main__":
    import sys

    if "--fetch" in sys.argv:
        fetch()
    run("--export" in sys.argv)

"""Read-only reconstruction. Supplemental ESPN match facts are retrospective."""

import json
from datetime import datetime

from scripts.english_analysis import record
from scripts.fixture_forecast import ZONE

SIDES = ("home", "away")


def stamp(game):
    return datetime.fromisoformat(game["date"]).astimezone(ZONE).replace(tzinfo=None)


def supplements(folder, forecast):
    if not folder or not (folder / "007esp.json").exists():
        return {}, None
    page = json.loads((folder / "007esp.json").read_text())["header"]
    target = page["competitions"][0]
    if str(page["id"]) != str(forecast["event"]) or stamp(target) != datetime.fromisoformat(
        forecast["kickoff"]
    ):
        raise ValueError("wrong ESPN match")
    teams = {v["homeAway"]: v["team"] for v in target["competitors"]}
    extra = {}
    for path in folder.glob("[0-9]*.json"):
        if not path.stem.isdigit():
            continue
        raw = json.loads(path.read_text())
        game = raw["header"]["competitions"][0]
        if not game["status"]["type"]["completed"] or str(raw["header"]["id"]) != path.stem:
            continue
        pair = {v["homeAway"]: v for v in game["competitors"]}
        stats = {
            v["team"]["id"]: {i["name"]: i["displayValue"] for i in v["statistics"]}
            for v in raw["boxscore"]["teams"]
        }
        formations = {v["team"]["id"]: v.get("formation") for v in raw.get("rosters", [])}
        for side, team in teams.items():
            for loc, v in pair.items():
                if v["team"]["id"] != team["id"]:
                    continue
                ids = [pair[s]["team"]["id"] for s in SIDES]
                key = (side, loc, stamp(game), *(int(pair[s]["score"]) for s in SIDES))
                extra[key] = dict(
                    event=path.stem,
                    formation=formations.get(team["id"]),
                    opponent_shape=formations.get(ids[1 - ids.index(team["id"])]),
                    changes=[
                        e["text"]
                        for e in raw.get("keyEvents", [])
                        if e.get("text", "").startswith(
                            "Substitution, " + team["displayName"] + ". "
                        )
                        and " replaces " in e["text"]
                    ],
                    possession=stats[team["id"]].get("possessionPct"),
                    **{
                        name: {s: stats[i].get(k) for s, i in zip(SIDES, ids, strict=True)}
                        for name, k in [("射门", "totalShots"), ("射正", "shotsOnTarget")]
                    },
                )
    f = folder / "fpl.json"
    if not f.exists() or forecast["league"] != "eng.1":
        return extra, None
    data = json.loads(f.read_text())
    return extra, (
        datetime.fromtimestamp(f.stat().st_mtime, ZONE).replace(tzinfo=None),
        teams,
        data,
    )


def depth(feed, side, at):
    if not feed or feed[0] > at:
        return None
    observed, teams, data = feed
    ids = [x["id"] for x in data["teams"] if x["name"] == teams[side]["displayName"]]
    if len(ids) != 1:
        return None
    pool = sorted([p for p in data["elements"] if p["team"] == ids[0]], key=lambda p: -p["minutes"])

    def brief(p):
        return dict(
            name=p["web_name"],
            minutes=p["minutes"],
            starts=p.get("starts"),
            position=p["element_type"],
        )

    risks = []
    for p in pool:
        if p["status"] not in ("s", "i", "d"):
            continue
        available = [
            q
            for q in pool
            if q["status"] == "a" and q["element_type"] == p["element_type"] and q["minutes"]
        ]
        risks.append(
            dict(
                **brief(p),
                status=p["status"],
                news=p["news"],
                chance=p.get("chance_of_playing_next_round"),
                options=[brief(q) for q in available],
            )
        )
    return dict(
        observed=observed.isoformat(),
        risks=risks,
        limit="FPL同位置可用人选可能已首发，使用量不代表能力，存疑按情景处理",
    )


def rate(r):
    if r["n"]:
        return [round(v / r["n"], 2) for v in (3 * r["wins"] + r["draws"], r["gf"], r["ga"])]


def strength(rows, game, opp):
    past = [
        r
        for r in rows
        if r["end"] < game["early"]
        and opp in (r["home"], r["away"])
        and r.get("source_season") == game.get("source_season")
        and r.get("source_competition_id") == game.get("source_competition_id")
        and game.get("source_competition_id") is not None
    ]
    return dict(n=len(past), ppg=(rate(record(past, opp)) or [None])[0])


def style(samples, forms):
    if not forms:
        return "阵型证据不足"
    parts = []
    for shape in dict.fromkeys(forms):
        games = [x for x in samples if x["formation"] == shape]
        ball = [
            float(str(x["possession"]).rstrip("%"))
            for x in games
            if x["possession"] and str(x["possession"]).rstrip("%").replace(".", "", 1).isdigit()
        ]
        text = f"{shape} 用了{len(games)}场"
        if ball:
            text += f"（{len(ball)}场平均控球{sum(ball) / len(ball):.0f}%）"
        parts.append(text)
    if len(forms) >= 3:
        if len(set(forms)) == 1:
            parts.append("若沿用原阵，重点看人员更替后能否保持协防距离")
        elif {"4-3-3", "4-2-3-1"} <= set(forms):
            parts.append("若由双后腰改为单后腰，观察中场前压后身后空间能否及时覆盖")
    return "，".join(parts)


def build(cur, rows, t, ctx, sources):
    at = datetime.fromisoformat(ctx["cutoff"])
    games = [
        x
        for x in rows
        if x["timing_verified"]
        and x["end"] < at
        and x["fixture_id"] != t["fixture_id"]
        and None not in (x["hg"], x["ag"])
        and min(x["hg"], x["ag"]) >= 0
    ]
    extra, feed = sources
    result = dict(
        basis="历史重建，场均依次为积分、进球、失球。射门为机会代理，缺xG和教练指令。",
        meetings=ctx["meetings"],
    )
    for side in SIDES:
        team = t[side]
        c = ctx[side]
        recent = [x for x in games if team in (x["home"], x["away"])][:5]
        cur.execute(
            "select fixture_id,payload from football_match_details where section='stats' and fixture_id=any(%s)",
            ([x["fixture_id"] for x in recent],),
        )
        details = dict(cur)
        samples = []
        for x in recent:
            loc, other = SIDES if team == x["home"] else SIDES[::-1]
            key = (side, loc, x["kickoff"], x["hg"], x["ag"])
            d = extra.get(key) or details.get(x["fixture_id"]) or {}
            vals = [(d.get(k) or {}).get(s) for k in ("射门", "射正") for s in (loc, other)]
            shots = list(map(int, vals)) if all(str(v).isdigit() for v in vals) else None
            if shots and (shots[0] < shots[2] or shots[1] < shots[3]):
                shots = None
            samples.append(
                dict(
                    id=x["fixture_id"],
                    opponent=x.get(other + "_name") or x[other],
                    strength=strength(games, x, x[other])
                    if x.get("source_competition_id") == t["source_competition_id"]
                    else None,
                    changes=d.get("changes", []),
                    goals=x["hg" if loc == "home" else "ag"],
                    shots=shots,
                    formation=d.get("formation"),
                    opponent_shape=d.get("opponent_shape"),
                    possession=d.get("possession"),
                    espn=d.get("event"),
                )
            )
        good = [s for s in samples if s["shots"]]
        totals = [sum(s["shots"][i] for s in good) for i in range(4)] if good else None
        forms = [s["formation"] for s in samples if s["formation"]]
        risks = depth(feed, side, at)
        for risk in (risks or {}).get("risks", []):
            risk["observed_cover"] = []
            for sample in samples:
                for change in sample["changes"]:
                    incoming, outgoing = change.split(" replaces ", 1)
                    if not outgoing.split(" because")[0].rstrip(".").endswith(" " + risk["name"]):
                        continue
                    matches = [q for q in risk["options"] if incoming.endswith(" " + q["name"])]
                    if len(matches) == 1:
                        risk["observed_cover"].append(
                            dict(
                                event=sample["espn"],
                                evidence=change,
                                option=matches[0],
                                minutes_gap=risk["minutes"] - matches[0]["minutes"],
                                limit="姓名及换人事件匹配，仅比较使用经验",
                            )
                        )
        subset = [s for s in good if s["espn"]]
        result[side] = dict(
            espn_totals=[sum(s["shots"][i] for s in subset) for i in range(4)] if subset else None,
            prior=rate(c["prior"]),
            season=rate(c["season"]),
            venue=c["venue"],
            recent=c["recent"],
            samples=samples,
            without_largest=sum(s["goals"] for s in samples) - max(s["goals"] for s in samples)
            if len(samples) > 1
            else None,
            coverage=len(good),
            shots_for_against_on_target_for_against=totals,
            goals_in_sample=sum(s["goals"] for s in good) if good else None,
            depth=risks,
            tactics=style(samples, forms),
        )
    paths = []
    for side, other in (SIDES, SIDES[::-1]):
        a, b = result[side], result[other]
        q = a["shots_for_against_on_target_for_against"]
        shapes = [x["formation"] for x in b["samples"] if x["formation"]]
        if shapes and max(shapes.count(x) for x in shapes) >= 2:
            shape = max(dict.fromkeys(shapes), key=shapes.count)
            comparable = [
                x["shots"] for x in a["samples"] if x["opponent_shape"] == shape and x["shots"]
            ]
            if comparable:
                net = sum(x[2] - x[3] for x in comparable)
                paths.append(
                    f"{side} 近期面对 {other} 常用的 {shape} 共{len(comparable)}场，合计净射正{net:+d}，仅作相似阵型参照，对手实力不同"
                )
        if q and q[2] > q[3]:
            paths.append(f"{side} 射正占优，检查能否持续创造机会")
        if any(
            float(str(s["possession"]).rstrip("%")) < 45 and s["goals"]
            for s in a["samples"]
            if s["possession"]
        ):
            paths.append(f"{side} 曾低控球得分，观察转换进攻")
        for p in (b["depth"] or {}).get("risks", []):
            if p["position"] == 2 and p["minutes"] and p["status"] == "s":
                paths.append(
                    f"{side} 可试探 {other} 的 {p['name']} 若停赛留下的防区，需确认替代人选和协防"
                )
    h, a = result["home"], result["away"]
    for period in ("prior", "season"):
        if h[period] and a[period]:
            result[period + "_comparison"] = {
                label: ("持平" if m == n else "主队" if m > n else "客队")
                for label, m, n in zip(
                    ("场均积分较高", "场均进球较多", "场均失球较多"),
                    h[period],
                    a[period],
                    strict=True,
                )
            }
    for side in SIDES:
        team = result[side]
        if team["recent"]["gf"] and team["without_largest"] is not None:
            team["peak_share"] = round(1 - team["without_largest"] / team["recent"]["gf"], 3)
        if team["season"] and team["coverage"]:
            avg = team["goals_in_sample"] / team["coverage"]
            if avg > team["season"][1]:
                paths.append(f"{side} 跨赛事场均进球高于联赛均值，需检查对手与单场大胜影响")
    result["matchup"] = paths or ["缺少明确对位依据"]
    return result

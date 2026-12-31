"""Post-match evidence only. Never passed into forecast or market inputs."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

SIDES = ("home", "away")


def process(report, folder=None):
    result = report["review"]
    if result["status"] != "matched":
        return None
    actual = result["actual"]
    stages = {}
    for name, c in report["comparison"].items():
        d = c["decision"]
        p = c["football"]
        stages[name] = dict(
            reasons=d["reasons"],
            cutoff=d["cutoff"],
            top=max(("3", "1", "0"), key=p.get),
            pick=d["pick"],
            hit=d["pick"] == actual,
            actual_probability=p[actual],
            brier=result[name]["football"]["brier"],
            purchase=d["purchase"],
            reason=d["purchase_reason"],
            markets={
                k: dict(
                    top=max(v["last"], key=v["last"].get),
                    actual_probability=v["last"][actual],
                    move_pp=v.get("move_pp"),
                    actual_move_pp=(v.get("move_pp") or {}).get(actual),
                )
                for k, v in c["market_analysis"]["markets"].items()
                if v.get("last")
            },
        )
    final = (
        report["comparison"][next(reversed(stages))]
        if report.get("live")
        else report["comparison"].get("lineup", report["comparison"]["early"])
    )["decision"]
    late = final.get("late", {})
    out = dict(
        fixture_id=report["fixture_id"],
        score=result["score"],
        actual=actual,
        stages=stages,
        profiles=final["profiles"],
        risks=late.get("risks"),
        paired=late.get("market", {}).get("pairs"),
        evidence="missing",
        limit=("综合判断来自真实存档。" if report.get("live") else "综合判断为规则回放。")
        + "未购买不计输赢。射正不等于xG，比分会改变打法，无法分离首发、赔率或单个事件的因果贡献。",
    )
    if "lineup" in stages and "early" in stages:
        out["brier_change"] = stages["lineup"]["brier"] - stages["early"]["brier"]
    a = report["early"]
    path = folder / f"r{a['event']}.json" if folder and a.get("event") else None
    if path and path.is_file():
        try:
            extra = extract(json.loads(path.read_text()), a, result)
        except KeyError, ValueError, IndexError, TypeError, AttributeError, OSError:
            out["evidence"] = "invalid_or_conflicting"
        else:
            out.update(extra)
    stats = out.get("stats", result.get("stats")) or {}
    notes = []
    events = out.get("events", [])
    for i, event in enumerate(events):
        kind = event["kind"].lower()
        if "red card" in kind or "second yellow" in kind:
            changed = any(z["score"] != event["score"] for z in events[i + 1 :])
            notes.append(event["time"] + ("罚下后比分变化" if changed else "罚下后比分未变"))
        if event.get("pattern"):
            notes.append(event["time"] + event["pattern"])
    if out.get("brier_change") == 0:
        notes.append("临场模型Brier未变")
    last = (
        stages[next(reversed(stages))]
        if report.get("live")
        else stages.get("lineup", stages["early"])
    )
    if last["top"] != last["pick"]:
        notes.append("综合改判命中" if last["hit"] else "综合改判未命中")
    if not last["hit"] and actual == "1":
        notes.append("首选未覆盖平局，核对平局概率与破门效率")
    try:
        h, b = [int(stats["射正"][s]) for s in SIDES]
    except KeyError, TypeError, ValueError:
        notes.append("射正缺失")
    else:
        leader = "3" if h > b else "0" if b > h else "1"
        if leader != "1":
            notes.append(
                ("主队" if h > b else "客队")
                + "射正占优"
                + ("并获胜" if leader == actual else "却未取胜")
            )
            if last["pick"] not in (leader, "1"):
                notes.append("首选方射正落后，复查进攻兑现假设")
        for side, key, n in zip(SIDES, ("3", "0"), (h, b), strict=True):
            profile = final["profiles"].get(key, {})
            team = late.get("teams", {}).get(side, {})
            item = dict(
                recent_net=profile.get("net_target"),
                match_net=2 * n - h - b,
                replacements=team.get("same_unit"),
                conflicts=team.get("confirmed_over_alert"),
            )
            attempts = (stats.get("射门") or {}).get(side)
            if str(attempts).isdigit() and int(attempts):
                item["accuracy"] = n / int(attempts)
            if out.get("possession", {}).get(side, 0) > 50 and item["match_net"] < 0:
                notes.append(("主队" if side == "home" else "客队") + "控球较多但射正落后")
            out[side] = item
    out["diagnosis"] = notes
    return out


def extract(x, a, result):
    header = x["header"]
    game = header["competitions"][0]
    kickoff = datetime.fromisoformat(game["date"].replace("Z", "+00:00")).astimezone(
        ZoneInfo(a["timezone"])
    )
    teams = {t["homeAway"]: t for t in game["competitors"]}
    ids = {teams[s]["team"]["id"]: s for s in SIDES}
    if (
        str(header["id"]) != str(a["event"])
        or header["league"]["slug"] != a["league"]
        or not game["status"]["type"]["completed"]
        or len(ids) != 2
        or kickoff.replace(tzinfo=None) != datetime.fromisoformat(a["kickoff"])
        or [int(teams[s]["score"]) for s in SIDES] != result["score"]
    ):
        raise ValueError("fixture")
    stats = {}
    possession = {}
    formations = {}
    for row in x["boxscore"]["teams"]:
        s = ids[row["team"]["id"]]
        values = {v["name"]: v["displayValue"] for v in row["statistics"]}
        possession[s] = float(values["possessionPct"])
        for k, v in (("射门", "totalShots"), ("射正", "shotsOnTarget")):
            n = int(values[v])
            known = ((result.get("stats") or {}).get(k) or {}).get(s)
            if known is not None and int(known) != n:
                raise ValueError("stats")
            stats.setdefault(k, {})[s] = n
    for row in x.get("rosters", []):
        formations[ids[row["team"]["id"]]] = row.get("formation")
    events = []
    goals = [0, 0]
    for e in sorted(x["keyEvents"], key=lambda z: (z["period"]["number"], z["clock"]["value"])):
        kind = e["type"]["text"]
        if e["scoringPlay"] or any(
            w in kind.lower()
            for w in ("red card", "second yellow", "penalty", "own goal", "var review")
        ):
            side = ids[e["team"]["id"]]
            if e["scoringPlay"]:
                goals[SIDES.index(side)] += 1
            events.append(
                dict(
                    time=e["clock"]["displayValue"],
                    side=side,
                    kind=kind,
                    score=goals.copy(),
                    detail=e["text"],
                    pattern=next(
                        (
                            label
                            for phrase, label in (
                                ("fast break", "反击进球"),
                                ("following a corner", "角球后进球"),
                                ("penalty", "点球进球"),
                            )
                            if e["scoringPlay"] and phrase in e["text"].lower()
                        ),
                        None,
                    ),
                )
            )
    if goals != result["score"] or len(possession) != 2:
        raise ValueError("incomplete")
    return dict(
        evidence="ESPN",
        event=a["event"],
        stats=stats,
        possession=possession,
        formations=formations,
        events=events,
    )

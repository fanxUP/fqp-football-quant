"""Read-only explanation of stored XI forecasts. Never infer a substitution from a name."""

from collections import Counter
from datetime import datetime

from scripts.detail_evidence import identity, unit
from scripts.fixture_case import consensus
from scripts.fixture_context import strength
from scripts.fixture_cycle import index_before, snapshots
from scripts.fixture_forecast import ZONE
from scripts.fixture_market import delta

SIDES = ("home", "away")


def role(pos):
    return unit(pos) or {
        "D": "后卫",
        "M": "中场",
        "CD": "后卫",
        "DM": "中场",
        "LW": "前锋",
        "RW": "前锋",
    }.get(pos)


def compare(old, xi, starts, names, alerts):
    retained = old.keys() & xi.keys()
    incoming = sorted(xi.keys() - retained)
    missing = sorted(old.keys() - retained)

    def player(k):
        return dict(id=k, name=names.get(k), role=xi.get(k) or old.get(k), starts=starts.get(k))

    pairs = []

    # Ambiguous cross-source spellings cannot establish a replacement.
    def tokens(k):
        from unicodedata import normalize

        return set(
            normalize("NFKD", names.get(k) or "").encode("ascii", "ignore").decode().lower().split()
        )

    uncertain = {
        k
        for i in missing
        for j in incoming
        if tokens(i) & tokens(j) and old[i] == xi[j]
        for k in (i, j)
    }
    for pos in sorted(set(old.values()) & set(xi.values()) - {None}):
        left = [k for k in missing if old[k] == pos]
        right = [k for k in incoming if xi[k] == pos]
        if len(left) == len(right) == 1:
            i, j = left[0], right[0]
            if uncertain & {i, j}:
                continue
            pairs.append(dict(out=player(i), starter=player(j), alert=alerts.get(i)))
    shape = None
    if old and None not in old.values() and None not in xi.values():
        shape = {
            p: list(xi.values()).count(p) - list(old.values()).count(p)
            for p in ("后卫", "中场", "前锋")
        }
    conflicts = [
        dict(player=player(k), status=alerts[k]) for k in sorted(xi.keys() & alerts.keys())
    ]
    return dict(
        identity_review=sorted(uncertain),
        starters=[player(k) for k in sorted(xi)],
        alerts=alerts,
        confirmed_over_alert=conflicts,
        changes_in=[player(k) for k in incoming if k not in uncertain] if old else None,
        changes_out=[player(k) for k in missing if k not in uncertain] if old else None,
        same_unit=pairs,
        unit_delta=shape,
    )


def inspect(cur, b, results, feed=None):
    parse = datetime.fromisoformat
    at = parse(b["cutoff"]).replace(tzinfo=ZONE)
    target = dict(b, kickoff=parse(b["kickoff"]).replace(tzinfo=ZONE), event=str(b["event"]))
    cur.execute("select source_key,player_id from football_player_sources")
    links = {k: f"player:{v}" for k, v in cur}
    rows = snapshots(cur, target, at)
    index = index_before(results, at.replace(tzinfo=None), b["fixture_id"])
    out = {}
    for side in SIDES:
        ev = b["evidence"][side]
        names = {}
        xi = {identity(k, links): v for k, v in ev["xi"].items()}
        if len(xi) != 11:
            xi = dict(ev["xi"])
        alerts = {}
        prior_alerts = {}
        if feed and feed[0] <= at.replace(tzinfo=None):
            _, clubs, fpl = feed
            ids = [t["id"] for t in fpl["teams"] if t["name"] == clubs[side]["displayName"]]
            for p in fpl["elements"]:
                if ids == [p["team"]] and p.get("code") and p["status"] in ("s", "d", "i"):
                    key = identity("pl:" + str(p["code"]), links)
                    prior_alerts[key] = p["web_name"]
                    alerts[key] = p["status"]
        injury = b["evidence"].get(side + "_injury")
        if injury and parse(injury["observed_at"]) <= at:
            alerts.update({identity(k, links): "i" for k in injury["players"]})
        for team, provider, data, stamp in rows:
            if team != b[side]:
                continue
            if provider == "espn":
                if stamp != parse(ev["observed_at"]):
                    continue
                raw = {identity(p["source_key"], links): p for p in data["starters"]}
                if raw.keys() != xi.keys():
                    continue
                for k, p in raw.items():
                    names[k] = p["name"]
                    xi[k] = role(p.get("position")) or xi[k]
            elif (
                injury and provider == injury["provider"] and stamp == parse(injury["observed_at"])
            ):
                for p in data:
                    k = identity(p["source_key"], links)
                    names.setdefault(k, p["name"])
                    if p.get("status") in ("i", "s", "d"):
                        alerts[k] = p["status"]
        games = sorted(index[b[side]], key=lambda g: g[-1], reverse=True)[:5]
        cur.execute(
            "select fixture_id,payload from football_match_details where section='lineups' and fixture_id=any(%s)",
            ([g[0] for g in games],),
        )
        sheets = dict(cur)
        starts = Counter()
        old = {}
        n = 0
        for idx, (fid, s, *_) in enumerate(games):
            players = [
                p
                for p in sheets.get(fid, [])
                if p["side"] == s and p["starter"] and p.get("player_id")
            ]
            team = {identity(p["player_id"], links): p for p in players}
            if len(team) != 11 or len(players) != 11:
                continue
            n += 1
            starts.update(team.keys())
            for k, p in team.items():
                names.setdefault(k, p.get("player_name"))
            if idx == 0:
                old = {k: role(p.get("position")) for k, p in team.items()}
        out[side] = dict(
            compare(old, xi, starts, names, alerts),
            prior_sheets=n,
            previous=games[0][0] if old else None,
            injury_source=injury and injury["provider"],
            resolved_names=[prior_alerts[k] for k in sorted(prior_alerts.keys() & xi.keys())],
        )
        pairs = out[side]["same_unit"]
        if pairs:
            cur.execute(
                """select fixture_id,side,source_key,minutes,on_target,tackles+interceptions,saves
            from football_player_performance where fixture_id=any(%s) and minutes>0""",
                ([g[0] for g in games],),
            )
            perf = {(f, s, identity(pid, links)): stats for f, s, pid, *stats in cur}
            prior = [(f, s) for f, s, *_ in games]
            for pair in pairs:
                for key in ("out", "starter"):
                    p = pair[key]
                    value, minutes = strength(p["id"], p["role"], prior, perf, p["starts"] or 0)
                    p.update(
                        stat_minutes=minutes,
                        strength_index=round(value, 3) if minutes and p["starts"] else None,
                    )
                a, z = (pair[k]["strength_index"] for k in ("out", "starter"))
                pair["strength_delta"] = round(z - a, 3) if None not in (a, z) else None
    return out


def movement(before, after, confirmed):
    def quotes(c):
        return {
            (q["market"], str(q["company"])): q
            for key in ("official", "markets")
            for q in c.get(key) or []
            if q["until"] < c["cutoff"]
        }

    first, last = quotes(before), quotes(after)
    pairs = []
    for k in sorted(first.keys() & last.keys()):
        a, b = first[k], last[k]
        if b["until"] <= confirmed:
            continue
        pairs.append(
            dict(
                market=k[0],
                company=k[1],
                before=a["last"],
                after=b["last"],
                start=a["until"],
                end=b["until"],
            )
        )
    out = dict(pairs=pairs, confirmed=confirmed, changes_pp={})
    for kind in ("spf", "europe"):
        probs = [
            consensus(
                [
                    dict(market="europe", until=r["end"], last=r[key])
                    for r in pairs
                    if r["market"] == kind
                ],
                datetime.fromisoformat(after["cutoff"]),
            )
            for key in ("before", "after")
        ]
        if all(probs):
            out["changes_pp"][kind] = delta(probs[1], probs[0])
    return out


def resolve(report, teams):
    checks = dict(report["checks"])
    for side in SIDES:
        rows = checks[side]
        checks[side] = dict(
            rows,
            availability=[
                r for r in rows["availability"] if r[0] not in teams[side]["resolved_names"]
            ],
        )
    return dict(report, checks=checks)


def update(decision, teams, move, early, shift):
    risks = []
    for side, k, title in (("home", "3", "主队"), ("away", "0", "客队")):
        row = teams[side]
        if row["confirmed_over_alert"]:
            decision["reasons"].append(title + "有伤停提示球员确认首发，以首发为准，状态仍待观察")
            risks.append(title + "伤停与首发需复核")
        for pair in row["same_unit"]:
            old, new = pair["out"], pair["starter"]
            pos = new["role"]
            check = {
                "前锋": "禁区终结",
                "后卫": "防线协同",
                "中场": "中场推进",
                "门将": "门前保护",
            }[pos]
            decision["scenarios"][k] += f"。{new['name'] or new['id']}进入首发，观察{check}"
            diff = pair.get("strength_delta")
            if diff is not None:
                decision["reasons"].append(
                    f"{title}{pos}近五场同位置使用及技术指数变化{diff:+.2f}，受出场时间影响"
                )
            if (
                (old["starts"] or 0) >= 3
                and new["starts"] is not None
                and new["starts"] < old["starts"]
            ):
                risks.append(title + check + "位置首发经验下降")
        if row["unit_delta"] and row["unit_delta"]["前锋"] and not row["unit_delta"]["中场"]:
            decision["scenarios"][k] += (
                "。前锋标注增多，观察压上后身后空间"
                if row["unit_delta"]["前锋"] > 0
                else "。前锋标注减少，观察前场接应"
            )
        if row["unit_delta"] and row["unit_delta"]["中场"]:
            decision["scenarios"][k] += (
                "。中场人数增加，观察控球"
                if row["unit_delta"]["中场"] > 0
                else "。中场人数减少，观察回防"
            )
    pick = decision["pick"]
    decision["reasons"].append(
        f"临场模型较原预测对当前首选变化{shift[pick]:+.2f}个百分点，含同期其他输入变化"
    )
    if not move["pairs"]:
        decision["reasons"].append("缺少首发前后同来源成对报价，盘口走势不能归因于首发")
    if any(v[pick] < 0 for v in move["changes_pp"].values()):
        risks.append("首发后可比赔率对首选支持下降")
    if risks and decision["price_candidate"]:
        decision.update(
            purchase=False,
            purchase_reason="临场暂停，"
            + "、".join(risks)
            + ("。" + decision.get("purchase_reason", "") if not decision.get("purchase") else ""),
        )
    decision["late"] = dict(
        teams=teams,
        market=move,
        previous_pick=early["pick"],
        changed=pick != early["pick"],
        model_delta_pp=shift,
        risks=risks,
        limit="同位置唯一进出为可能对位，非教练确认。近五场首发次数仅反映使用经验，身份未贯通可能放大变化。无配对报价无法判断首发后变化。",
    )

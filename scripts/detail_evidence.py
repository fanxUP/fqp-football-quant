"""Read only the already selected, finished prior games."""

import csv
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from scripts.english_other_competitions import DIR
from scripts.incremental import enabled
from scripts.reviewed_appearances import reviewed_appearances


def identities():
    with (
        Path(__file__).resolve().parents[1] / "configs/titan007/english_player_links.csv"
    ).open() as stream:
        links = {r["source_id"]: r["pl_code"] for r in csv.DictReader(stream)}
    try:
        current = json.loads((DIR / "bulk/bootstrap-static.json").read_bytes())
        if current["events"][0]["deadline_time"].startswith("2026-"):
            for r in current["elements"]:
                key = f"fpl:2026-27:{r['id']}"
                if key not in links:
                    links[key] = str(r["code"])
    except OSError, ValueError, KeyError, IndexError, TypeError:
        pass
    return links


def identity(pid, links):
    key = f"titan:{pid}" if isinstance(pid, int) else pid
    if key not in links:
        return key
    value = links[key]
    return value if value.startswith(("player:", "local:")) else "pl:" + value


def summarize(samples, links=None):
    if links is None:
        links = identities()
    shots = []
    starts = Counter()
    loads = Counter()
    names = {}
    lineups = reported = estimated = injuries = 0
    latest = []
    for side, source_id, mid, details in samples:
        opponent = "away" if side == "home" else "home"
        stats = details.get("stats", {})
        if all(k in stats for k in ("射门", "射正")):
            shots.append(
                [float(stats[k][s].rstrip("%")) for s in (side, opponent) for k in ("射门", "射正")]
            )
        if "lineups" in details:
            lineups += 1
            for p in details["lineups"]:
                if p["side"] == side:
                    names[identity(p["player_id"], links)] = p["player_name"]
                    if p["starter"]:
                        starts[identity(p["player_id"], links)] += 1
        minutes = details.get("appearances")
        if minutes:
            if minutes["method"] in (
                "fpl_reported",
                "tm_reported",
                "opta_reported",
                "mixed_reported",
            ):
                reported += 1
            else:
                estimated += 1
            for p in minutes["players"]:
                if p["side"] == side:
                    loads[identity(p["player_id"], links)] += p["minutes"]
                    if p.get("player_name"):
                        names[identity(p["player_id"], links)] = p["player_name"]
        records = [p for p in details.get("injuries", []) if p["team_id"] == source_id]
        if records:
            injuries += 1
            if not latest:
                latest = [f"{p['player_name']}（{p['reason']}）" for p in records]
                injury_mid = mid
    return dict(
        stats=len(shots),
        averages=[round(sum(v) / len(v), 1) for v in zip(*shots, strict=True)],
        lineups=lineups,
        starters=[f"{names[k]} {n}次" for k, n in starts.most_common(3)],
        reported=reported,
        multipleSources=True,
        estimated=estimated,
        loads=[f"{names.get(k, '未知球员')} {n}分钟" for k, n in loads.most_common(3)],
        injuries=injuries,
        injuryMatch=injury_mid if latest else None,
        absences=latest,
    )


def unit(position):
    if position in ("Goalkeeper", "GK", "G"):
        return "门将"
    if position in (
        "Defender",
        "DEF",
        "Centre-Back",
        "Left-Back",
        "Right-Back",
        "RB",
        "LB",
        "CD-L",
        "CD-R",
        "Wing Back",
    ):
        return "后卫"
    if position in (
        "MID",
        "CM",
        "LM",
        "RM",
        "AM",
        "CM-R",
        "CM-L",
        "AM-R",
        "AM-L",
    ) or "Midfield" in (position or ""):
        return "中场"
    if position in (
        "Striker",
        "FWD",
        "F",
        "Centre-Forward",
        "CF",
        "CF-L",
        "CF-R",
        "Left Winger",
        "Right Winger",
    ):
        return "前锋"


def squad(games, links):
    # Newest first. Never compare across a missing game or incompatible provider IDs.
    names = {}
    positions = []
    sources = []
    xis = []
    minutes = []
    for side, _age, d in games:
        xi = set()
        positions.append({})
        loads = Counter()
        for p in d.get("lineups", []):
            if p["side"] == side and p["starter"]:
                key = identity(p["player_id"], links)
                names.setdefault(key, p["player_name"])
                xi.add(key)
                positions[-1][key] = unit(p.get("position"))
        sources.append(
            {
                str(p["player_id"]).split(":")[0] if isinstance(p["player_id"], str) else "titan"
                for p in d.get("lineups", [])
                if p["side"] == side
            }
        )
        xis.append(xi)
        for p in d.get("appearances", {}).get("players", []):
            if p["side"] == side:
                key = identity(p["player_id"], links)
                names.setdefault(key, p.get("player_name") or key)
                loads[key] += p["minutes"]
        minutes.append(loads)

    def regulars(window):
        counts = Counter(k for xi in window for k in sorted(xi))
        return [k for k, n in counts.most_common() if n >= 3]

    changes = []
    for i, (a, b) in enumerate(zip(xis[:4], xis[1:5], strict=False)):
        if len(a) != 11 or len(b) != 11:
            continue
        if sources[i] != sources[i + 1] and any(
            not k.startswith(("pl:", "player:")) for k in a | b
        ):
            continue
        changes.append(len(a - b))
    load = []
    heavy = []
    for days in (7, 14, 30):
        rows = [i for i, (_, age, _) in enumerate(games) if age <= days]
        totals = sum((minutes[i] for i in rows), Counter())
        if days == 7:
            heavy = [f"{names[k]} {n}分钟" for k, n in totals.most_common() if n >= 180]
        load.append(
            dict(
                days=days,
                total=len(rows),
                covered=sum(bool(minutes[i]) for i in rows),
                estimated=sum(
                    games[i][2].get("appearances", {}).get("method") == "estimated_regulation_90"
                    for i in rows
                ),
                leaders=[f"{names[k]} {n}分钟" for k, n in totals.most_common(3)],
            )
        )
    bans = Counter()
    for i, (side, _, d) in enumerate(games[:5]):
        for k in regulars(xis[i + 1 : i + 6]):
            if (
                k in d.get("banLinks", {}).get(side, set())
                and k not in xis[i]
                and not minutes[i][k]
            ):
                bans[k] += 1

    def contributions(window):
        totals = defaultdict(Counter)
        for side, _, d in window:
            for key, name, m, shots, on, goals, assists, *defense in d.get("performance", {}).get(
                side, []
            ):
                k = identity(key, links)
                names.setdefault(k, name)
                if len(defense) == 3 and all(v is not None for v in defense):
                    totals[k].update(
                        def_minutes=m, actions=defense[0] + defense[1], saves=defense[2]
                    )
                totals[k].update(
                    games=1, minutes=m, shots=shots, on=on, goals=goals, assists=assists
                )
        return totals

    def summary(k, t):
        return f"{names[k]} {t['games']}场{t['minutes']}分钟，{t['shots']}射{t['on']}正，{t['goals']}球{t['assists']}助"

    recent = contributions(games[:5])
    leaders = sorted(
        recent,
        key=lambda k: (
            -recent[k]["goals"] - recent[k]["assists"],
            -recent[k]["on"],
            -recent[k]["shots"],
            k,
        ),
    )
    replacements = {}
    for i, (side, _, d) in enumerate(games[:5]):
        out = d.get("injuryLinks", {}).get(side, set()) | d.get("banLinks", {}).get(side, set())
        prev = xis[i + 1 : i + 6]
        if not out or len(xis[i]) != 11 or sum(len(x) == 11 for x in prev) < 3:
            continue
        core = set(regulars(prev))
        prior = contributions(games[i + 1 : i + 6])
        for k in sorted(out & core):
            if k in xis[i] or minutes[i][k] or k in replacements:
                continue
            roles = Counter(pos[k] for pos in positions[i + 1 : i + 6] if pos.get(k))
            if not roles or roles.most_common(1)[0][1] < 3:
                continue
            role = roles.most_common(1)[0][0]
            choices = [x for x in sorted(xis[i] - core) if positions[i].get(x) == role]
            if len(choices) != 1:
                continue
            new = choices[0]
            if (
                len(
                    {
                        x
                        for x in core - xis[i]
                        if any(pos.get(x) == role for pos in positions[i + 1 : i + 6])
                    }
                )
                != 1
            ):
                continue
            a, b = prior.get(k), prior.get(new)
            experience = sum(m[new] for m in minutes[i + 1 : i + 6])
            line = (
                f"{names[k]}缺阵，{role}新增首发 {names[new]}（此前5场有记录的出场{experience}分钟）"
                if experience
                else f"{names[k]}缺阵，{role}新增首发 {names[new]}（此前5场出场分钟不足以比较）"
            )
            if role in ("中场", "前锋") and a and b and min(a["minutes"], b["minutes"]) >= 90:
                line += f"，此前每90分钟射门 {90 * a['shots'] / a['minutes']:.1f} 对 {90 * b['shots'] / b['minutes']:.1f}"
            if (
                role in ("门将", "后卫")
                and a
                and b
                and min(a["def_minutes"], b["def_minutes"]) >= 90
            ):
                metric, label = ("saves", "扑救") if role == "门将" else ("actions", "抢断加拦截")
                line += f"，此前每90分钟{label} {90 * a[metric] / a['def_minutes']:.1f} 对 {90 * b[metric] / b['def_minutes']:.1f}"
            if role in ("中场", "前锋") and a and b and min(a["minutes"], b["minutes"]) >= 90:
                line += f"，每90分钟射正 {90 * a['on'] / a['minutes']:.1f} 对 {90 * b['on'] / b['minutes']:.1f}"
            replacements[k] = line
    lost = {}
    affected = Counter()
    returns = {}
    linked = assessed = 0
    for i, (side, _, d) in enumerate(games[:5]):
        absent = d.get("injuryLinks", {}).get(side, set())
        if not absent:
            continue
        linked += 1
        previous = xis[i + 1 : i + 6]
        if sum(bool(x) for x in previous) < 3:
            continue
        assessed += 1
        for k in regulars(previous):
            if k not in absent or k in xis[i] or minutes[i][k] > 0:
                continue
            affected[k] += 1
            before = contributions(games[i + 1 : i + 6]).get(k)
            if before and before["games"] >= 2:
                lost[k] = summary(k, before)
            for j in reversed(range(i)):
                if k in xis[j] or minutes[j][k] > 0:
                    returns[k] = f"{names[k]}（{'首发' if k in xis[j] else '替补'}）"
                    break
            else:
                returns.pop(k, None)
    return dict(
        heavy=heavy,
        regulars=[names[k] for k in regulars(xis[:5])],
        changes=changes,
        retained=round(11 - sum(changes) / len(changes), 1) if changes else None,
        workload=load,
        linked=linked,
        assessed=assessed,
        returns=list(returns.values()),
        suspensions=[f"{names[k]} {n}场" for k, n in bans.most_common()],
        production=[
            summary(k, recent[k]) for k in leaders[:3] if recent[k]["shots"] or recent[k]["assists"]
        ],
        replacements=list(replacements.values()),
        missingProduction=list(lost.values()),
        impact=[f"{names[k]} {n}场" for k, n in affected.most_common()],
    )


def live_cover(xi, games, links, core):
    """Compare a unique same-unit change using only previous appearances."""
    current = {identity(x["source_key"], links): x for x in xi}
    roles = defaultdict(Counter)
    totals = defaultdict(Counter)
    for side, d in games[:5]:
        for p in d.get("lineups", []):
            role = unit(p.get("position"))
            if p["side"] == side and p["starter"] and role:
                roles[identity(p["player_id"], links)][role] += 1
        for key, _, m, shots, on, *extra in d.get("performance", {}).get(side, []):
            defense = extra[2:]
            player = totals[identity(key, links)]
            player.update(minutes=m, on=on, shots=shots)
            if len(defense) == 3 and all(v is not None for v in defense):
                player.update(def_minutes=m, actions=defense[0] + defense[1], saves=defense[2])
    missing = core - current.keys()
    result = {}
    for k in missing:
        if not roles[k]:
            continue
        role, n = roles[k].most_common(1)[0]
        if n < 3 or any(roles[o][role] for o in missing - {k}):
            continue
        choices = [a for a in current.keys() - core if unit(current[a].get("position")) == role]
        if len(choices) != 1:
            continue
        new = choices[0]
        note = f"未首发，同位置新增首发 {current[new]['name']}"
        a, b = totals[k], totals[new]
        if role in ("前锋", "中场") and min(a["minutes"], b["minutes"]) >= 90:
            note += f"，近5场每90分钟射正 {90 * a['on'] / a['minutes']:.1f} 对 {90 * b['on'] / b['minutes']:.1f}"
        elif role in ("门将", "后卫") and min(a["def_minutes"], b["def_minutes"]) >= 90:
            metric, label = ("saves", "扑救") if role == "门将" else ("actions", "抢断加拦截")
            note += f"，近5场每90分钟{label} {90 * a[metric] / a['def_minutes']:.1f} 对 {90 * b[metric] / b['def_minutes']:.1f}"
        else:
            note += "，可比出场数据不足"
        result[k] = note
    return result


def add_player_links(cur, links, keys):
    if not keys:
        return
    cur.execute(
        """select s.source_key,s.player_id::text,exists(
        select from football_player_sources a where a.player_id=s.player_id and a.source_key like 'pl:%%')
        from football_player_sources s where s.source_key=any(%s)""",
        (list(keys),),
    )
    for key, uid, verified in cur.fetchall():
        links[key] = ("player:" if verified else "local:") + uid


def live_evidence(
    cur, target, history, cutoff, links, regulars=None, samples=None, *, scoped=False
):
    from zoneinfo import ZoneInfo

    from scripts.scoreboard_details import COMP

    result = {"home": [], "away": []}
    comp = {
        **COMP,
        "英乙": "eng.4",
        "西甲": "esp.1",
        "意甲": "ita.1",
        "德甲": "ger.1",
        "法甲": "fra.1",
    }.get(str(target.get("source_competition_id")))
    start = target.get("kickoff")
    if not comp or not start or not 0 <= (start - cutoff).total_seconds() <= 48 * 3600:
        return result
    cur.execute("select to_regclass('football_live_squads')")
    if not cur.fetchone()[0]:
        return result
    zone = ZoneInfo("Asia/Shanghai")
    cur.execute(
        """select distinct on(team_id,provider) team_id,provider,payload,observed_at
    from football_live_squads where team_id=any(%s) and observed_at<=%s and observed_at<%s
    and observed_at>=%s - interval '72 hours'
    and ((provider='espn' and kickoff=%s) or (provider='fpl' and ref=%s) or (provider='tm' and ref=%s))
    order by team_id,provider,observed_at desc""",
        (
            [target["home"], target["away"]],
            cutoff.replace(tzinfo=zone),
            start.replace(tzinfo=zone),
            start.replace(tzinfo=zone),
            start.replace(tzinfo=zone),
            str(target.get("source_season", ""))[:5] + str(target.get("source_season", ""))[-2:],
            comp,
        ),
    )
    seen = {}
    conflicts = defaultdict(list)
    covers = {}
    snapshots = cur.fetchall()
    if scoped:
        add_player_links(
            cur,
            links,
            {
                x["source_key"]
                for _, _, payload, _ in snapshots
                for x in (payload.get("starters", []) if isinstance(payload, dict) else payload)
                if isinstance(x, dict) and "source_key" in x
            },
        )
    for team, provider, payload, at in sorted(snapshots, key=lambda r: r[1] != "espn"):
        side = "home" if target["home"] == team else "away"
        stamp = at.astimezone(zone).strftime("%m-%d %H:%M")
        if provider == "espn":
            if (
                payload.get("side") != side
                or payload.get("competition") != comp
                or payload.get("opponent") != target["away" if side == "home" else "home"]
            ):
                continue
            xi = payload["starters"]
            keys = {identity(x["source_key"], links) for x in xi}
            if len(xi) == len(keys) == 11:
                seen[team] = keys
                covers[team] = live_cover(
                    xi, (samples or {}).get(team, []), links, (regulars or {}).get(team, set())
                )
                line = f"ESPN 首发 {stamp} · " + "、".join(x["name"] for x in xi)
                previous = (samples or {}).get(team, [])
                if previous:
                    prior_side, game = previous[0]
                    prior = [
                        identity(p["player_id"], links)
                        for p in game.get("lineups", [])
                        if p["side"] == prior_side and p["starter"]
                    ]
                    if (
                        len(prior) == len(set(prior)) == 11
                        and all(p["source_key"] in links for p in xi)
                        and all(
                            (
                                f"titan:{p['player_id']}"
                                if isinstance(p["player_id"], int)
                                else p["player_id"]
                            )
                            in links
                            for p in game["lineups"]
                            if p["side"] == prior_side and p["starter"]
                        )
                    ):
                        line += f" · 较最近有记录首发最多更换 {len(keys - set(prior))} 人（按已关联身份）"
                result[side].append(line)
        elif provider == "tm" and comp in (
            "eng.2",
            "eng.3",
            "eng.4",
            "esp.1",
            "ita.1",
            "ger.1",
            "fra.1",
        ):
            if (cutoff.replace(tzinfo=zone) - at).total_seconds() > 7 * 3600:
                continue
            notices = []
            for x in payload:
                key = identity(x["source_key"], links)
                if key in seen.get(team, set()):
                    conflicts[side].append(x["name"])
                    continue
                marker = " · 近5场主力" if key in (regulars or {}).get(team, set()) else ""
                if key in covers.get(team, {}):
                    marker += " · " + covers[team][key]
                notices.append(f"{x['name']}（{x['news']}{marker}）")
            if notices:
                result[side].append(f"Transfermarkt 伤病提示 {stamp} · " + "、".join(notices))
        elif provider == "fpl":
            groups = defaultdict(list)
            for x in payload:
                if x["status"] in ("i", "d", "s"):
                    suffix = (
                        "（近5场主力）"
                        if identity(x["source_key"], links) in (regulars or {}).get(team, set())
                        else ""
                    )
                    if x["status"] == "s" and x.get("news", "").startswith("Suspended until "):
                        try:
                            local = (
                                start.replace(tzinfo=zone)
                                .astimezone(ZoneInfo("Europe/London"))
                                .date()
                            )
                            until = datetime.strptime(x["news"][16:] + " 2000", "%d %b %Y").date()
                            year = (
                                local.year
                                + int(local.month - until.month > 6)
                                - int(until.month - local.month > 6)
                            )
                            expiry = until.replace(year=year)
                            if local >= expiry:
                                continue
                            suffix += f"（FPL 英超名单停赛提示；预计解禁日{expiry:%m月%d日}，英国当地日期）"
                        except ValueError:
                            suffix += "（解禁日期待核）"
                    if identity(x["source_key"], links) in seen.get(team, set()):
                        conflicts[side].append(x["name"])
                        continue
                    if x["status"] == "s" and (
                        not x.get("news", "").startswith("Suspended until ") or "日期待核" in suffix
                    ):
                        groups["review"].append(x["name"] + suffix + "（处罚期限和适用赛事待核）")
                        continue
                    notice = at
                    if x["status"] == "s" and x.get("updated"):
                        # A refreshed feed can repeat an older notice after a cup tie.
                        try:
                            published = datetime.fromisoformat(x["updated"])
                            if published.tzinfo is None or published > at:
                                groups["review"].append(x["name"] + "（停赛公告时间待核）")
                                continue
                            notice = published
                        except TypeError, ValueError:
                            groups["review"].append(x["name"] + "（停赛公告时间待核）")
                            continue
                    if x["status"] == "s":
                        intervening = [
                            r
                            for r in history
                            if notice.astimezone(zone).replace(tzinfo=None) <= r["start"] < start
                            and team in (r["home"], r["away"])
                        ]
                        played_epl = any(
                            str(r.get("source_competition_id")) == "36" for r in intervening
                        )
                        played_domestic_cup = any(
                            str(r.get("source_competition_id"))
                            in ("英足总杯", "英联杯", "英社盾", "英锦赛")
                            for r in intervening
                        )
                        if comp == "eng.1":
                            if played_epl:
                                groups["review"].append(
                                    x["name"] + suffix + "（公告后已有英超比赛，剩余停赛场次待核）"
                                )
                                continue
                            if played_domestic_cup:
                                groups["review"].append(
                                    x["name"] + suffix + "（期间有国内杯赛，需核实是否已执行）"
                                )
                                continue
                            groups["s"].append(
                                x["name"] + suffix + "（本场仍按英超停赛提示，处罚场次待核）"
                            )
                            continue
                        if comp in ("eng.fa", "eng.league_cup", "eng.charity"):
                            scope = (
                                "英超黄牌停赛不延伸至足总杯/联赛杯，红牌停赛可跨入国内杯赛；"
                                "当前来源未说明处罚类型，本场适用性待核"
                            )
                        elif comp == "eng.trophy":
                            scope = "EFL Trophy 需按该赛事纪律规则核实，当前来源未说明处罚类型"
                        elif comp.startswith("uefa."):
                            scope = "FPL 英超停赛提示不能证明 UEFA 赛事停赛，需核 UEFA 纪律记录；本场适用性待核"
                        else:
                            scope = "FPL 英超名单不能判定本项赛事停赛，本场适用性待核；需核该赛事纪律记录"
                        if played_epl or played_domestic_cup:
                            scope += "；公告后已有英格兰比赛，是否已执行待核"
                        groups["review"].append(x["name"] + suffix + "（" + scope + "）")
                        continue
                    key = identity(x["source_key"], links)
                    if key in covers.get(team, {}):
                        suffix += "（" + covers[team][key] + "）"
                    groups[x["status"]].append(x["name"] + suffix)
            labels = {
                "review": "处罚记录待复核",
                "i": "伤病",
                "d": "出战存疑",
                "s": "停赛提示（本场适用性待核）",
            }
            result[side].append(
                f"FPL 英超 {stamp} · "
                + (
                    "，".join(labels[k] + " " + "、".join(v) for k, v in groups.items())
                    or "无额外伤停提示"
                )
            )
    for side, names in conflicts.items():
        result[side][0] += " · 已首发，忽略旧伤停提示 " + "、".join(names)
    for team, xi in seen.items():
        side = "home" if target["home"] == team else "away"
        missing = (regulars or {}).get(team, set()) - xi
        names = {}
        for previous, d in (samples or {}).get(team, [])[:5]:
            for p in d.get("lineups", []):
                if p["side"] == previous and p.get("player_name"):
                    names.setdefault(identity(p["player_id"], links), p["player_name"])
        changes = [
            names[k] + "（" + covers[team].get(k, "未首发，同位置替代人选不明确") + "）"
            for k in sorted(missing)
            if k in names
        ]
        if changes:
            result[side][0] += " · 近5场主力变化（可能在替补席）" + "、".join(changes)
    return result


ALL_MOVES = """select m.to_team,t.team_name_cn,m.first_at_new_club,min(g.player_name)
        from football_player_moves m join teams t on t.id=m.from_team
        join football_player_sources s on s.player_id=m.player_id
        join football_player_games g on g.source_key=s.source_key and g.team_id=m.to_team
        and g.kickoff=m.first_at_new_club
        where m.to_team=any(%s) and g.fixture_id=any(%s) and (g.started or g.minutes>0)
        group by m.player_id,m.to_team,t.team_name_cn,m.first_at_new_club
        order by m.first_at_new_club desc,min(g.player_name)"""

# Restrict whole player partitions before calculating spells, never individual
# appearances. Earlier clubs outside the selected fixtures must remain visible.
SCOPED_MOVES = """
    with selected as (
        select distinct s.player_id
        from football_player_games g join football_player_sources s using(source_key)
        where g.team_id=any(%s) and g.fixture_id=any(%s) and (g.started or g.minutes>0)
    ), played as (
        select distinct s.player_id,g.fixture_id,g.team_id,g.kickoff
        from selected join football_player_sources s using(player_id)
        join football_player_games g using(source_key)
        where g.started or g.minutes>0
    ), moves as (
        select player_id, team_id as to_team, kickoff as first_at_new_club,
            lag(team_id) over(partition by player_id order by kickoff,fixture_id) as from_team
        from played
    )
    select m.to_team,t.team_name_cn,m.first_at_new_club,min(g.player_name)
    from moves m join teams t on t.id=m.from_team
    join football_player_sources s on s.player_id=m.player_id
    join football_player_games g on g.source_key=s.source_key and g.team_id=m.to_team
        and g.kickoff=m.first_at_new_club
    where m.from_team<>m.to_team and m.to_team=any(%s) and g.fixture_id=any(%s)
        and (g.started or g.minutes>0)
    group by m.player_id,m.to_team,t.team_name_cn,m.first_at_new_club
    order by m.first_at_new_club desc,min(g.player_name)"""


def enrich(cur, analysis, history, target):
    if not analysis["verified"]:
        return
    rows = {x["titan"]: x for x in history}
    cutoff = datetime.fromisoformat(analysis["cutoff"])
    prior = defaultdict(list)
    ids = set()
    for row in history:
        if (
            not row["timing_verified"]
            or row["end"] >= cutoff
            or row["fixture_id"] == target["fixture_id"]
            or row["hg"] is None
            or row["ag"] is None
            or min(row["hg"], row["ag"]) < 0
        ):
            continue
        age = (cutoff - row["start"]).total_seconds() / 86400
        for side in ("home", "away"):
            team = row[side]
            if team in (target["home"], target["away"]) and (age <= 30 or len(prior[team]) < 10):
                prior[team].append((side, age, row["fixture_id"]))
                ids.add(row["fixture_id"])
    ids = list(ids)
    cur.execute(
        "select fixture_id,section,payload,source_sha256 from football_match_details where fixture_id=any(%s) and section<>'events'",
        (ids,),
    )
    details = defaultdict(dict)
    for fid, section, payload, digest in cur.fetchall():
        if section == "appearances":
            payload = reviewed_appearances(fid, digest, payload)
        details[fid][section] = payload
    cur.execute(
        "select team_id,source_team_id::int from football_team_source_links where source_name='titan007' and id_system='league_team' and team_id=any(%s)",
        ([target["home"], target["away"]],),
    )
    teams = dict(cur.fetchall())
    reported = {}
    cur.execute("select to_regclass('football_reported_minutes')")
    if cur.fetchone()[0]:
        cur.execute(
            "select fixture_id,side,source_key,minutes,split_part(provider_key,':',1) from football_reported_minutes where fixture_id=any(%s)",
            (ids,),
        )
        methods = defaultdict(set)
        for f, s, k, m, provider in cur.fetchall():
            reported[f, s, k] = m
            methods[f].add(provider)
        for fid, d in details.items():
            app = d.get("appearances", {})
            if app.get("method") != "estimated_regulation_90":
                continue
            complete = True
            for p in app["players"]:
                key = p["player_id"]
                k = key if isinstance(key, str) else f"titan:{key}"
                m = reported.get((fid, p["side"], k))
                if m is None:
                    complete = False
                else:
                    p["minutes"] = m
            if complete:
                app["method"] = (
                    next(iter(methods[fid])) if len(methods[fid]) == 1 else "mixed"
                ) + "_reported"
    cur.execute("select to_regclass('football_player_performance')")
    if cur.fetchone()[0]:
        cur.execute(
            """select fixture_id,side,source_key,player_name,minutes,shots,on_target,goals,assists,tackles,interceptions,saves
        from football_player_performance where fixture_id=any(%s)""",
            (ids,),
        )
        for fid, side, *row in cur.fetchall():
            row[2] = reported.get((fid, side, row[0]), row[2])
            if not row[2]:
                continue
            details[fid].setdefault("performance", defaultdict(list))[side].append(row)
    links = identities()
    moves = defaultdict(list)
    cur.execute("select to_regclass('football_player_sources')")
    has_sources = bool(cur.fetchone()[0])
    scoped = enabled() and has_sources
    if has_sources:
        if scoped:
            keys = set()
            for detail in details.values():
                for player in [
                    *detail.get("lineups", []),
                    *detail.get("appearances", {}).get("players", []),
                ]:
                    keys.add(identity(player["player_id"], {}))
                for items in detail.get("performance", {}).values():
                    keys.update(row[0] for row in items)
            add_player_links(cur, links, keys)
        else:
            cur.execute(
                """select source_key,player_id::text,bool_or(source_key like 'pl:%') over (partition by player_id) from football_player_sources"""
            )
            for key, uid, verified in cur.fetchall():
                links[key] = ("player:" if verified else "local:") + uid
        teams = [target["home"], target["away"]]
        cur.execute(
            SCOPED_MOVES if scoped else ALL_MOVES,
            (teams, ids, teams, ids) if scoped else (teams, ids),
        )
        for team, old, day, name in cur.fetchall():
            moves[team].append(f"{name}（此前效力{old}，{day:%Y-%m-%d}起有本队出场记录）")
    transfers = defaultdict(list)
    cur.execute("select to_regclass('football_player_transfers')")
    if cur.fetchone()[0]:
        club_ids = json.loads(
            (
                Path(__file__).resolve().parents[1] / "configs/titan007/english_tm_clubs.json"
            ).read_text()
        )
        cur.execute(
            """select g.team_id,min(g.player_name),m.moved_on,m.from_name,m.to_name,m.to_id
        from football_player_games g join football_player_sources s using(source_key)
        join football_player_sources tm on tm.player_id=s.player_id
        join football_player_transfers m on m.source_key=tm.source_key
        where g.fixture_id=any(%s) and g.team_id=any(%s) and (g.started or g.minutes>0)
        and m.moved_on between %s::date-90 and g.kickoff::date and m.moved_on<%s::date
        group by g.team_id,s.player_id,m.moved_on,m.from_name,m.to_name,m.to_id order by m.moved_on desc,min(g.player_name)""",
            (ids, [target["home"], target["away"]], cutoff.date(), cutoff.date()),
        )
        for team, name, day, old, new, club in cur.fetchall():
            side = "home" if team == target["home"] else "away"
            if club_ids.get(target[side + "_name"]) == str(club):
                transfers[team].append(f"{name}（{day} {old} → {new}）")
    window = defaultdict(list)
    if cutoff >= datetime(2026, 9, 2, 6):
        cur.execute("select to_regclass('football_window_players')")
        if cur.fetchone()[0]:
            cur.execute(
                """select distinct w.club_id,w.player_name,w.direction,w.other_club
            from football_window_players w join football_player_sources s using(player_id)
            join football_player_games g using(source_key)
            where w.season='2026-summer' and w.direction in ('Transfer In','Loan In')
            and g.team_id=w.club_id and g.fixture_id=any(%s) and g.kickoff>='2026-06-15'
            and (g.started or g.minutes>0) order by 1,2""",
                (ids,),
            )
            for club, name, kind, old in cur.fetchall():
                window[club].append(
                    f"{name}（{'租入' if kind == 'Loan In' else '转入'}{('，来自' + old) if old else ''}）"
                )
    cur.execute("select to_regclass('football_absence_links')")
    if cur.fetchone()[0]:
        cur.execute("select to_regclass('football_absence_sheets')")
        if cur.fetchone()[0]:
            cur.execute(
                """select fixture_id,side,pl_code,reason from football_absence_links
            left join football_absence_sheets using(fixture_id,tm_id)
            where fixture_id=any(%s) and ((reason='injury' and listed is not true)
            or (reason='suspension' and listed is false))""",
                (ids,),
            )
        else:
            cur.execute(
                "select fixture_id,side,pl_code,reason from football_absence_links where fixture_id=any(%s) and reason='injury'",
                (ids,),
            )
        epl = {r["fixture_id"] for r in history if str(r.get("source_competition_id")) == "36"}
        absences = cur.fetchall()
        if scoped:
            add_player_links(cur, links, {"pl:" + r[2] for r in absences})
        for fid, side, code, reason in absences:
            if reason == "suspension" and fid not in epl:
                continue
            kind = "injuryLinks" if reason == "injury" else "banLinks"
            details[fid].setdefault(kind, defaultdict(set))[side].add(
                links.get("pl:" + code, "pl:" + code)
            )
    regulars = {}
    for team, games in prior.items():
        starts = Counter()
        for side, _, fid in games[:5]:
            starts.update(
                {
                    identity(p["player_id"], links)
                    for p in details[fid].get("lineups", [])
                    if p["side"] == side and p["starter"]
                }
            )
        regulars[team] = {k for k, n in starts.items() if n >= 3}
    live = live_evidence(
        cur,
        target,
        history,
        cutoff,
        links,
        regulars,
        {
            team: [(side, details[fid]) for side, _, fid in games[:5]]
            for team, games in prior.items()
        },
        scoped=scoped,
    )
    cur.execute("select to_regclass('football_player_events')")
    if cur.fetchone()[0]:
        cur.execute(
            """select e.fixture_id,e.side,g.player_name,e.kind from football_player_events e
        join football_player_games g using(fixture_id,source_key)
        where e.fixture_id=any(%s) and not exists(select from football_player_performance p where p.fixture_id=e.fixture_id)
        order by e.fixture_id,e.event_ref""",
            (ids,),
        )
        for fid, side, name, kind in cur.fetchall():
            labels = {
                "Goal": "进球",
                "Penalty - Scored": "点球命中",
                "Yellow Card": "黄牌",
                "Shot Blocked": "射门被封堵",
                "Shot On Target": "射正",
                "Shot Off Target": "射偏",
                "Shot Hit Woodwork": "击中门框",
                "Red Card": "红牌",
                "Penalty - Saved": "点球被扑",
                "Penalty - Missed": "点球罚失",
            }
            if kind in labels:
                details[fid].setdefault("events", defaultdict(list))[side].append(
                    name + " " + labels[kind]
                )
    for s in ("home", "away"):
        team = target[s]
        samples = []
        for mid in analysis[s]["recent"]["samples"]:
            row = rows[mid]
            samples.append(
                (
                    "home" if row["home"] == team else "away",
                    teams.get(team),
                    mid,
                    details[row["fixture_id"]],
                )
            )
        analysis[s]["details"] = summarize(samples, links)
        analysis[s]["details"]["squad"] = squad(
            [(side, age, details[fid]) for side, age, fid in prior[team]], links
        )
        analysis[s]["details"]["squad"]["transfers"] = transfers[team]
        analysis[s]["details"]["squad"]["summer"] = window[team]
        analysis[s]["details"]["squad"]["live"] = live[s]
        analysis[s]["details"]["squad"]["partialEvents"] = [
            f"近第{i}场 · " + "、".join(events)
            for i, (side, _, fid) in enumerate(prior[team][:5], 1)
            if (events := details[fid].get("events", {}).get(side))
        ]
        analysis[s]["details"]["squad"]["moves"] = moves[team]

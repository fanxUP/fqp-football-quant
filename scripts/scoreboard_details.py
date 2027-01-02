"""Import English ESPN daily scoreboards and optional matched match reports."""

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timedelta

import psycopg2
from psycopg2.extras import Json

from scripts.cross_details import DIR, games

API = "https://site.api.espn.com/apis/site/v2/sports/soccer/"
COMP = {"36": "eng.1", "37": "eng.2", "英甲": "eng.3", "英锦赛": "eng.trophy"}
COMP.update({league: league for league in ("eng.1", "eng.2", "eng.3", "eng.4")})
COMP.update(
    {
        "世俱杯": "fifa.cwc",
        "英社盾": "eng.charity",
        "欧超杯": "uefa.super_cup",
        "英足总杯": "eng.fa",
        "英联杯": "eng.league_cup",
        "欧冠杯": "uefa.champions",
        "欧罗巴杯": "uefa.europa",
        "欧协联": "uefa.europa.conf",
    }
)
CLUBS = dict(
    pair.split("=")
    for pair in """
104=罗马 107=博洛尼亚 2994=布拉加 85=塞尔塔 256=凯尔特人 597=萨格勒布迪纳摩 989=巴塞尔 572=中日德兰
153=乌德勒支 484=布加勒斯特星队 436=费内巴切 622=费伦茨瓦罗斯 142=费耶诺德 3706=前进之鹰 166=里尔 167=里昂
524=特拉维夫马卡比 2720=马尔默 605=塞萨洛尼基 2790=萨尔茨堡 257=格拉斯哥流浪者 3746=格拉茨风暴 2722=年轻人
2731=阿克灵顿 642=巴洛 322=卡利斯尔联 343=切斯特菲尔德 339=科切斯特联 396=克鲁 282=格兰森林流浪
389=吉林汉姆 386=格林斯比 19262=哈洛贾特 131494=马科斯菲尔德 635=纽波特 332=奥德汉姆 4703=索尔福德市
310=南安联 3231=瑟顿联 645=谭禾夫 345=特兰米尔 278=莫雷坎比 7128=艾因 929=利雅得新月 132=拜仁慕尼黑
1929=本菲卡 124=多特蒙德 8377=突尼斯希望 819=弗拉门戈 3445=弗鲁米嫩塞 110=国际米兰 111=尤文图斯
2029=帕尔梅拉斯 8625=卡萨布兰卡维达德 19299=阿森纳U21 20075=阿斯顿维拉U21 18774=布莱顿U21
18775=切尔西U21 18777=富勒姆U21 18779=曼彻斯特城U21 20077=曼彻斯特联U21 18787=托特纳姆热刺U21
19300=狼队U21 887=AEK雅典 4039=AEK拉纳卡 140=阿尔克马尔 440=基辅迪纳摩 20712=诺亚FC 109=佛罗伦萨
8169=古比斯 2990=波兹南莱赫 555=华沙莱吉亚 493=顿涅茨克矿工 2564=沙姆洛克流浪 20297=谢尔伯恩
521=布拉迪斯拉发 433=布拉格斯巴达 180=斯特拉斯堡 8089=克拉约瓦大学 5239=日林斯基 139=阿贾克斯
105=亚特兰大 93=毕尔巴鄂竞技 131=勒沃库森 2980=博德闪耀 125=法兰克福 909=哥本哈根 10414=卡拉巴克
2528=阿拉木图凯拉特 176=马赛 114=那不勒斯 435=奥林匹亚科斯 148=埃因霍温 22281=AEP帕福斯
494=布拉格斯拉维亚 2250=葡萄牙体育 5807=圣吉罗斯 102=比利亚雷亚尔 2339=尤尔加登 3611=根特
4411=LASK林茨 6418=海登海姆 12124=阿斯塔纳 2572=科莫 529=埃尔夫斯堡 152=特温特 7911=霍芬海姆
89=皇家社会 1895=贝西克塔斯 510=维京 21922=萨巴赫 11420=RB莱比锡 132923=布伦特福德U21
132922=伊普斯维奇U21 2922=赫塔菲 7922=亚布洛内茨 20028=考诺萨基列斯 21615=杜连斯 293=多佛
21711=艾华乔奇 18785=桑德兰U21
4181=车斯曼 275=达根汉姆 9812=赫罗纳 3039=腓特烈斯塔 5270=特罗姆瑟 18966=洛杉矶FC 4489=牛津城 20032=塞尔维特
126=弗赖堡 101=巴列卡诺 244=皇家贝蒂斯 1068=马德里竞技 174=摩纳哥 304=曼斯菲尔德 353=北安普敦 348=维尔港
365=布莱克本 392=伯明翰 2567=伯顿 399=谢周三 400=斯托克港 335=哈德斯菲尔德 346=布莱克浦
21033=水晶宫U21 13884=菲尔德 3891=弗利特伍德 86=皇家马德里 437=波尔图 160=巴黎圣日耳曼
11505=比亚韦斯托克雅盖隆 103=AC米兰 11706=比尔森胜利 443=帕纳辛纳科斯
360=曼彻斯特联 393=诺丁汉森林 388=考文垂 363=切尔西 361=纽卡斯尔联 382=曼彻斯特城
306=赫尔城 364=利物浦 368=埃弗顿 366=桑德兰 370=富勒姆 331=布莱顿 373=伊普斯维奇
337=布伦特福德 367=托特纳姆热刺 349=伯恩茅斯 375=莱斯特城 3802=AFC温布尔登
301=卢顿 3129=布罗姆利 311=牛津联队 307=普利茅斯 372=查尔顿 376=南安普敦
314=林肯城 383=西布罗姆维奇 385=朴茨茅斯 395=沃特福德 394=普雷斯顿 374=德比郡
334=女王公园巡游者 333=布里斯托城 371=西汉姆联 381=诺维奇 347=卡迪夫城 391=米尔沃尔
336=斯托克城 352=雷克瑟姆 380=狼队 318=斯旺西 362=阿斯顿维拉 357=利兹联
358=博尔顿 379=伯恩利 398=谢菲尔德联 369=米德尔斯堡 387=布拉德福德 309=莱顿东方
342=彼得堡联 285=斯蒂文尼奇 397=巴恩斯利 338=雷丁 350=维冈竞技 324=埃克塞特城
279=唐卡斯特 402=罗瑟汉姆 351=剑桥联 308=布里斯托流浪 2594=克劳利 302=什鲁斯伯里
401=沃尔索尔 570=布鲁日 340=诺茨郡 390=米尔顿凯恩斯 83=巴塞罗那 341=斯文登 320=切尔滕汉姆 432=加拉塔萨雷
344=韦康比流浪者 359=阿森纳 384=水晶宫 280=巴尼特
4057=弗罗西诺内 97=奥萨苏纳 90=拉科鲁尼亚 273=洛里昂
303=罗奇代尔 315=约克城 94=瓦伦西亚 99=马拉加 96=阿拉维斯 3751=埃尔切
1538=莱万特 243=塞维利亚 87=桑坦德竞技 88=西班牙人 113=莱切 115=帕尔马
2925=卡利亚里 3263=热那亚 4007=蒙扎 112=拉齐奥 118=乌迪内斯 239=都灵
17530=威尼斯 3997=萨索洛 6851=巴黎FC 170=特鲁瓦 2697=勒芒 7868=昂热
169=雷恩 172=欧塞尔 6997=布雷斯特 179=图卢兹 2502=尼斯 3236=勒阿弗尔
175=朗斯 3307=帕德博恩 3841=奥格斯堡 268=门兴格拉德巴赫 133=沙尔克04 2950=美因茨
122=科隆 127=汉堡 10388=埃尔沃斯贝格 134=斯图加特 137=云达不莱梅 598=柏林联合
""".split()
)


def board_day(g):
    hours = 12 if g["source_competition_id"] == "世俱杯" and g["kickoff"].year == 2025 else 8
    return (g["kickoff"] - timedelta(hours=hours)).strftime("%Y%m%d")


def provider_fixture(g):
    # Played 1-2. Swindon were later expelled. Only use the on-field score
    # to match the report, never overwrite the source's administrative result.
    # https://www.efl.com/news/2026/january/16/efl-statement--swindon-town-football-club/
    if (
        str(g["titan"]),
        g["source_competition_id"],
        g["home_name"],
        g["away_name"],
        g["hg"],
        g["ag"],
    ) == ("2914202", "英锦赛", "卢顿", "斯文登", 3, 0):
        return dict(g, hg=1, ag=2)
    if (str(g["titan"]), g["source_competition_id"], g["home_name"], g["away_name"]) == (
        "2729826",
        "英联杯",
        "纽卡斯尔联",
        "利物浦",
    ):
        return dict(
            g,
            home_name=g["away_name"],
            away_name=g["home_name"],
            hg=g["ag"],
            ag=g["hg"],
            reverse_sides=True,
        )
    # Neutral Wembley 2024 Community Shield uses opposite sides in ESPN.
    if (
        str(g["titan"]) == "2606864"
        and g["source_competition_id"] == "英社盾"
        and g["home_name"] == "曼彻斯特联"
        and g["away_name"] == "曼彻斯特城"
    ):
        return dict(
            g,
            home_name=g["away_name"],
            away_name=g["home_name"],
            hg=g["ag"],
            ag=g["hg"],
            reverse_sides=True,
        )
    return g


def club_name(name):
    # Resolve the provider and canonical labels through the same reviewed aliases.
    from scripts.live_squads import ALIASES

    return ALIASES.get(name, name)


def verified_report(d, g):
    c = d["header"]["competitions"][0]
    if match(c, g) and not any(
        x.get("period", {}).get("number") in (3, 4) for x in d.get("keyEvents", [])
    ):
        return True
    if not match(c, g, True):
        return False
    events = d.get("keyEvents", [])
    if not any(x["type"]["text"] == "End Regular Time" for x in events):
        # Some FA Cup feeds omit period-end markers. Require extra-time evidence
        # and reconcile all pre-shootout scoring events against the final score.
        if not any(x.get("period", {}).get("number") in (3, 4) for x in events):
            return False
        totals = Counter(
            x["team"]["id"]
            for x in events
            if x.get("scoringPlay") and x["period"]["number"] in (1, 2, 3, 4)
        )
        if not totals or any(totals[t["team"]["id"]] != int(t["score"]) for t in c["competitors"]):
            return False
    goals = Counter(
        x["team"]["id"] for x in events if x.get("scoringPlay") and x["period"]["number"] in (1, 2)
    )
    return all(goals[t["team"]["id"]] == g[t["homeAway"][0] + "g"] for t in c["competitors"])


def match(c, g, regulation=False):
    extra = c["status"]["type"]["name"] in ("STATUS_FINAL_AET", "STATUS_FINAL_PEN") and regulation
    if c["status"]["type"]["name"] not in ("STATUS_FULL_TIME", "STATUS_FINAL_PEN") and not extra:
        return False
    t = datetime.fromisoformat(c["date"]).replace(tzinfo=None) + timedelta(hours=8)
    if abs(t - g["kickoff"]) > timedelta(minutes=30):
        return False
    teams = {r["homeAway"]: r for r in c["competitors"]}
    return all(
        club_name(CLUBS.get(teams[s]["team"]["id"])) == club_name(g[s + "_name"])
        and (extra or int(teams[s]["score"]) == g[s[0] + "g"])
        for s in ("home", "away")
    )


def stats(c):
    values = {
        r["homeAway"]: {x["name"]: x["displayValue"] for x in r["statistics"]}
        for r in c["competitors"]
    }
    result = {}
    for k, label in [
        ("totalShots", "射门"),
        ("shotsOnTarget", "射正"),
        ("foulsCommitted", "犯规"),
        ("wonCorners", "角球"),
    ]:
        if all(v.get(k, "").isdigit() for v in values.values()):
            result[label] = {s: v[k] for s, v in values.items()}
    if (
        "射门" in result
        and "射正" in result
        and all(0 <= int(result["射正"][s]) <= int(result["射门"][s]) < 100 for s in values)
        and sum(map(int, result["射门"].values()))
    ):
        return result


def text_shots(d, g):
    # Older FA Cup reports carry shots in prose, without play objects.
    sides = {
        t["team"]["displayName"]: t["homeAway"]
        for t in d["header"]["competitions"][0]["competitors"]
    }
    goals = Counter()
    shots = Counter()
    on = Counter()
    seen = set()
    for row in d["commentary"]:
        text = row.get("text", "")
        if text.startswith("Second Half ends"):
            if (goals["home"], goals["away"]) == (g["hg"], g["ag"]) and all(
                shots[s] for s in sides.values()
            ):
                return {
                    k: {s: str(v[s]) for s in sides.values()}
                    for k, v in [("射门", shots), ("射正", on)]
                }
            return
        if text.startswith("Own Goal by "):
            teams = [s for n, s in sides.items() if ", " + n + "." in text]
            if len(teams) != 1:
                return
            goals["away" if teams[0] == "home" else "home"] += 1
            continue
        if not (
            text.startswith(("Attempt ", "Goal!", "Penalty saved", "Penalty missed"))
            or " hits the " in text
        ):
            continue
        teams = [s for n, s in sides.items() if "(" + n + ")" in text.split(" is saved")[0]]
        if len(teams) != 1 or (str(row.get("time")), text) in seen:
            return
        seen.add((str(row.get("time")), text))
        side = teams[0]
        shots[side] += 1
        if text.startswith(("Goal!", "Attempt saved", "Penalty saved")):
            on[side] += 1
        if text.startswith("Goal!"):
            goals[side] += 1


def regulation_shots(d, g):
    teams = {
        x["team"]["displayName"]: x["homeAway"]
        for x in d["header"]["competitions"][0]["competitors"]
    }
    shots = Counter()
    on = Counter()
    goals = Counter()
    seen = set()
    ended = False
    for row in d["commentary"]:
        p = row.get("play")
        if not p:
            continue
        typ = p["type"]["text"]
        if typ == "End Regular Time":
            ended = True
        goal = typ.startswith("Goal - ") or typ in ("Goal", "Penalty - Scored")
        if not goal and typ not in (
            "Shot On Target",
            "Shot Off Target",
            "Shot Blocked",
            "Shot Hit Woodwork",
        ):
            continue
        if p["period"]["number"] not in (1, 2):
            continue
        if p["id"] in seen:
            return
        seen.add(p["id"])
        s = teams[p["team"]["displayName"]]
        shots[s] += 1
        if goal or typ == "Shot On Target":
            on[s] += 1
        if goal:
            goals[s] += 1
    if ended and shots and (goals["home"], goals["away"]) == (g["hg"], g["ag"]):
        return {
            k: {s: str(v[s]) for s in ("home", "away")} for k, v in [("射门", shots), ("射正", on)]
        }


def estimate(d, roster):
    active = {i: 0 for i, p in roster.items() if p["starter"]}
    played = {}
    for e in d["keyEvents"]:
        typ = e["type"]["text"]
        if typ not in ("Substitution", "Red Card", "Second Yellow Card"):
            continue
        t = int(re.match(r"\d+", e["clock"]["displayValue"])[0])
        ids = [p["athlete"]["id"] for p in e["participants"]]
        if t > 90 and e.get("period", {}).get("number") not in (3, 4):
            return
        t = min(t, 90)
        if typ == "Substitution":
            if len(ids) != 2 or sum(i in active for i in ids) != 1:
                return
            old, new = sorted(ids, key=lambda i: i not in active)
            if new not in roster:
                # A named substitute may be absent from the published bench.
                incoming = e["participants"][0]["athlete"]
                if (
                    ids[0] != new
                    or e.get("team", {}).get("id") != roster[old].get("teamId")
                    or not e.get("team", {}).get("id")
                    or not roster[old]["out"]
                ):
                    return
                roster[new] = {
                    "side": roster[old]["side"],
                    "player_name": incoming["displayName"],
                    "starter": 0,
                    "in": True,
                    "out": False,
                }
            if (
                new in played
                or roster[new]["side"] != roster[old]["side"]
                or not roster[new]["in"]
                or not roster[old]["out"]
            ):
                return
            active[new] = t
        else:
            if len(ids) != 1 or ids[0] not in active:
                return
            old = ids[0]
        if active[old] > t:
            return
        played[old] = t - active.pop(old)
    if any(p["in"] != (i in active or i in played) for i, p in roster.items() if not p["starter"]):
        return
    if any(p["out"] and i not in played for i, p in roster.items()):
        return
    played.update({i: 90 - t for i, t in active.items()})
    return dict(
        method="estimated_regulation_90",
        players=[
            dict(
                side=roster[i]["side"],
                player_id=roster[i].get("player_id", "espn:" + i),
                player_name=roster[i]["player_name"],
                minutes=m,
            )
            for i, m in played.items()
        ],
    )


def sections(d, g):
    roster = {}
    for r in d["rosters"]:
        s = r["homeAway"]
        if CLUBS.get(r["team"]["id"]) != club_name(g[s + "_name"]):
            return
        for p in r["roster"]:
            i = p["athlete"]["id"]
            if i in roster:
                return
            roster[i] = dict(
                side=s,
                player_id="espn:" + i,
                player_name=p["athlete"]["displayName"],
                teamId=r["team"]["id"],
                number=p.get("jersey"),
                position=p.get("position", {}).get("abbreviation"),
                starter=int(p["starter"]),
                out=p["subbedOut"],
                **{"in": p["subbedIn"]},
            )
    if str(g.get("titan")) == "2904311" and str(d["header"]["id"]) == "761072":
        # Sky Sports 549990 confirms the omitted #32 started and played through.
        away = {str(p["number"]) for p in roster.values() if p["side"] == "away" and p["starter"]}
        if away == set("20 15 6 31 3 2 12 8 9 29".split()) and not any(
            p["side"] == "away" and str(p["number"]) == "32" for p in roster.values()
        ):
            roster["sky:549990:32"] = dict(
                player_id="opta:1wh4nutrdk7ls1sbwype20oic",
                player_name="Kai Jennings",
                number="32",
                side="away",
                starter=1,
                out=False,
                source="https://www.skysports.com/football/cardiff-city-vs-afc-wimbledon/teams/549990",
                **{"in": False},
            )
    if any(
        sum(p["starter"] for p in roster.values() if p["side"] == s) != 11 for s in ("home", "away")
    ):
        return
    yield (
        "lineups",
        [{k: v for k, v in p.items() if k not in ("in", "out", "teamId")} for p in roster.values()],
    )
    yield "appearances", estimate(d, roster)


def run(conn, apply, *, targets=None, changed=None):
    counts = Counter()
    root = DIR / "bulk"
    with conn.cursor() as cur:
        done = set()
        if targets is None:
            cur.execute(
                "select fixture_id from football_match_details where section in ('stats','appearances','lineups') group by fixture_id having count(*)=3"
            )
            done = {r[0] for r in cur.fetchall()}
            targets = games(conn, include_schedules=True)
        for mid, g in targets.items():
            comp = COMP.get(g["source_competition_id"])
            if not g["timing_verified"] or not comp or g["fixture_id"] in done:
                continue
            g = provider_fixture(g)
            day = board_day(g)
            path = root / f"{comp}-{day}.json"
            if not path.exists():
                iso_day = datetime.strptime(day, "%Y%m%d").date().isoformat()
                path = root / f"live-{comp}-{iso_day}.json"
            if not path.exists():
                continue

            def put(k, v, url, data, g=g, comp=comp):
                if not v:
                    return
                if g.get("reverse_sides"):
                    if k == "stats":
                        v = {label: dict(home=x["away"], away=x["home"]) for label, x in v.items()}
                    else:
                        for player in v if k == "lineups" else v["players"]:
                            player["side"] = "home" if player["side"] == "away" else "away"
                counts[k] += 1
                if apply:
                    try:
                        cur.execute(
                            """insert into football_match_details(fixture_id,section,payload,source_url,source_sha256)
                        values(%s,%s,%s,%s,%s) on conflict do nothing""",
                            (
                                g["fixture_id"],
                                k,
                                Json(v),
                                API + comp + "/" + url,
                                hashlib.sha256(data).hexdigest(),
                            ),
                        )
                        counts["added_" + k] += cur.rowcount
                        if changed is not None and cur.rowcount and k in ("lineups", "appearances"):
                            changed.add(g["fixture_id"])
                    except psycopg2.Error as exc:
                        if not conn.autocommit:
                            raise
                        print(g["titan"], k, exc.pgcode)
                        counts["errors"] += 1

            try:
                raw = path.read_bytes()
                board = json.loads(raw)
                if board["leagues"][0]["slug"] != comp:
                    continue
                found = [e for e in board["events"] if match(e["competitions"][0], g, True)]
                if len(found) != 1:
                    continue
                e = found[0]
                if e["competitions"][0]["status"]["type"]["name"] == "STATUS_FULL_TIME":
                    values = stats(e["competitions"][0])
                    put("stats", values, "scoreboard?dates=" + day, raw)
                    if values and g.get("stats_only"):
                        continue
                report = root / f"summary-{e['id']}.json"
                if report.exists():
                    raw = report.read_bytes()
                    d = json.loads(raw)
                    c = d["header"]["competitions"][0]
                    if c["id"] == e["id"] and verified_report(d, g):
                        teams = d.get("boxscore", {}).get("teams", [])
                        if (
                            comp in ("eng.charity", "uefa.super_cup", "eng.trophy")
                            and len(teams) == 2
                            and all(t.get("statistics") for t in teams)
                            and {t["homeAway"]: t["team"]["id"] for t in teams}
                            == {t["homeAway"]: t["team"]["id"] for t in c["competitors"]}
                        ):
                            put(
                                "stats",
                                stats({"competitors": teams}),
                                "summary?event=" + e["id"],
                                raw,
                            )
                        for k, v in sections(d, g):
                            put(k, v, "summary?event=" + e["id"], raw)
                    if c["id"] == e["id"] and match(c, g, True) and "commentary" in d:
                        put(
                            "stats",
                            regulation_shots(d, g)
                            or (
                                text_shots(d, g)
                                if comp == "eng.fa" and verified_report(d, g)
                                else None
                            ),
                            "summary?event=" + e["id"] + "#regulation-shots",
                            raw,
                        )
            except (KeyError, ValueError, TypeError, IndexError, AttributeError) as exc:
                print(mid, type(exc).__name__)
    print("ESPN", counts)
    if counts["errors"]:
        raise RuntimeError("ESPN section failures")

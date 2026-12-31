"""Independent, pre-kickoff English squad observations. Never reuse post-match data."""

import fcntl
import hashlib
import json
import os
import time
from collections import Counter
from datetime import UTC, datetime, timedelta

import httpx
import psycopg2
from psycopg2.extras import Json

from scripts.bulk_stats import NAMES
from scripts.scoreboard_details import API, CLUBS, COMP, DIR
from scripts.season_update import SEASON, save

ROOT = DIR / "bulk"
FPL_NAMES = {
    **NAMES,
    "Coventry City": "考文垂",
    "Hull City": "赫尔城",
    "Ipswich Town": "伊普斯维奇",
    "Spurs": "托特纳姆热刺",
    "Man Utd": "曼彻斯特联",
}
ALIASES = {
    "牛津联队": "牛津联",
    "朴茨茅斯": "朴次茅斯",
    "莱斯特城": "莱切斯特城",
    "谢周三": "谢菲尔德星期三",
    "雷克瑟姆": "雷克斯汉姆",
    "布里斯托城": "布里斯托尔城",
    "布莱顿": "布赖顿",
    "狼队": "伍尔弗汉普顿",
    "卡迪夫城": "加的夫城",
    "谢菲尔德联队": "谢菲尔德联",
}


def starters(report, event):
    c = report["header"]["competitions"][0]
    if (
        str(report["header"]["id"]) != str(event["id"])
        or c["date"] != event["date"]
        or c["status"]["type"]["state"] != "pre"
    ):
        return
    for r in report.get("rosters", []):
        side = r["homeAway"]
        club = r["team"]["id"]
        if not any(
            t["homeAway"] == side and t["team"]["id"] == club
            for t in event["competitions"][0]["competitors"]
        ):
            continue
        sheet = roster_sheet(r)
        if sheet:
            yield club, dict(side=side, **sheet)


def roster_sheet(r):
    """Keep provider labels, never derive a formation or invent lateral coordinates."""
    xi, bench = [], []
    for p in r.get("roster", []):
        athlete = p.get("athlete") or {}
        key = str(athlete.get("id", ""))
        if not key.isdigit() or not athlete.get("displayName"):
            if p.get("starter") is True:
                return None
            continue
        if p.get("starter") is not True and p.get("starter") is not False:
            continue
        (xi if p["starter"] else bench).append(
            dict(
                source_key="espn:" + key,
                name=athlete["displayName"],
                position=(p.get("position") or {}).get("abbreviation"),
                number=p.get("jersey"),
                slot=p.get("formationPlace"),
            )
        )
    if len(xi) == len({x["source_key"] for x in xi}) == 11:
        if not bench or len({x["source_key"] for x in xi + bench}) != len(xi + bench):
            bench = None
        return dict(
            starters=xi, bench=bench, formation=r.get("formation"), club=str(r["team"]["id"])
        )


# Reviewed Transfermarkt club IDs -> ESPN club IDs, independent of league membership.
TM_CLUBS = dict(
    pair.split(":")
    for pair in """
1010:395 1020:385 1028:391 1039:334 1112:352 1123:381 1132:379 1198:314
164:365 180:376 2288:318 22:374 337:392 350:398 358:372 466:394 512:336
543:380 603:347 641:369 698:333 984:383 1003:375 1027:387 1031:301
1035:399 1045:340 1072:342 1098:400 1110:335 1150:309 2454:279 2805:344
1042:396 1060:339 1074:345 1194:402 1219:343 3371:320 3716:635 6699:324
1050:102 131:83 13:1068 150:244 367:101 3709:2922 418:86 621:93 681:89 940:85
1041:167 1082:166 162:174 244:176 583:160 667:180
1025:107 1047:2572 12:104 430:109 5:103 6195:114 800:105
15:131 23826:11420 24:125 533:7911 60:126
8981:3129 988:311 991:390
1034:386 1078:332 11177:3891 1211:348 1302:353 2455:308 2804:280 2814:389
3054:302 34888:4703 352:341 3537:2594 3688:2731 899:401 355:358 379:371
1032:338 1071:350 1181:346 2262:307 2963:2567 349:397 3684:285 3820:304
3884:3802 986:351 8970:4057 331:97 897:90 1158:273
1088:303 1252:315 1049:94 1084:99 1108:96 1531:3751
3368:1538 368:243 630:87 714:88 1005:113 130:115
1390:2925 252:3263 2919:4007 398:112 410:118 416:239
46:110 506:111 607:17530 6574:3997 10004:6851 1095:170
1164:2697 1420:7868 273:169 290:172 3911:6997 415:179
417:2502 738:3236 826:175 127:3307 167:3841 16:124
18:268 27:132 33:133 39:2950 3:122 41:127
64:10388 79:134 86:137 89:598
""".split()
)


def injury_sheet(raw, league, counts):
    from bs4 import BeautifulSoup

    page = BeautifulSoup(raw, "html.parser")
    if not page.title or not page.title.get_text().startswith(league + " - Injured players"):
        raise ValueError("unexpected injury page")
    rows = page.select_one("table.items")
    if not rows or "Injury" not in rows.get_text():
        raise ValueError("missing injury table")
    groups = {}
    for row in rows.select("tr.odd,tr.even"):
        try:
            cells = row.find_all("td", recursive=False)
            link = cells[0].select_one('a[href*="/profil/spieler/"]')
            club = cells[1].select_one('a[href*="/verein/"]')["href"].split("/")[-1]
            pid = link["href"].split("/")[-1]
            name = link.get_text(strip=True)
            reason = cells[2].get_text(strip=True)
            if not pid.isdigit() or not name or not reason:
                raise ValueError
            if club not in TM_CLUBS:
                counts["unmapped"] += 1
                continue
            groups.setdefault(CLUBS[TM_CLUBS[club]], {})[pid] = dict(
                source_key="tm:" + pid,
                name=name,
                status="i",
                news=reason,
            )
        except TypeError, IndexError, ValueError, KeyError:
            counts["errors"] += 1
    return groups


def collect_tm(client, counts, put):
    for code, slug, league, comp in (
        ("GB2", "championship", "Championship", "eng.2"),
        ("GB3", "league-one", "League One", "eng.3"),
        ("GB4", "league-two", "League Two", "eng.4"),
        ("ES1", "laliga", "LaLiga", "esp.1"),
        ("IT1", "serie-a", "Serie A", "ita.1"),
        ("FR1", "ligue-1", "Ligue 1", "fra.1"),
        ("L1", "bundesliga", "Bundesliga", "ger.1"),
    ):
        path = ROOT / f"live-{code}.html"
        if path.exists() and 0 <= time.time() - path.stat().st_mtime < 21600:
            continue
        try:
            response = client.get(
                f"https://www.transfermarkt.com/{slug}/verletztespieler/wettbewerb/{code}",
                headers={"User-Agent": "Mozilla/5.0"},
            )
            response.raise_for_status()
            before = counts["errors"]
            local = Counter()
            groups = injury_sheet(response.content, league, local)
            counts["outside_clubs"] += local.pop("unmapped", 0)
            counts.update(local)
            for name, players in groups.items():
                put("tm", comp, name, None, list(players.values()))
            if counts["errors"] == before and (groups or code not in ("GB2", "GB3")):
                save(path, response.content)
                path.touch()
        except httpx.HTTPError, ValueError, OSError, ImportError:
            counts["errors"] += 1


def collect(c, client, domain):
    counts = Counter()
    c.execute("select team_name_cn,min(id) from teams group by 1 having count(*)=1")
    teams = dict(c.fetchall())

    def put(provider, ref, name, kickoff, value):
        team = teams.get(ALIASES.get(name, name))
        if not team:
            counts["unmapped"] += 1
            return
        digest = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
        try:
            c.execute(
                """insert into football_live_squads(provider,ref,team_id,kickoff,payload,digest)
            select %s,%s,%s,%s,%s,%s where %s is distinct from
            (select digest from football_live_squads where provider=%s and ref=%s and team_id=%s and (provider='espn' or observed_at>now()-case when provider='tm' then interval '5 hours' else interval '12 hours' end) order by observed_at desc limit 1)""",
                (provider, ref, team, kickoff, Json(value), digest, digest, provider, ref, team),
            )
            counts[provider] += 1
            counts["added"] += c.rowcount
        except psycopg2.Error as exc:
            counts[f"db_{exc.pgcode or 'unknown'}"] += 1
            counts["errors"] += 1

    def failure(stage, comp, day, exc):
        counts["errors"] += 1
        reason = (
            str(exc.response.status_code)
            if isinstance(exc, httpx.HTTPStatusError)
            else type(exc).__name__
        )
        counts[f"{stage}/{comp}/{day}/{reason}"] += 1

    def fetch(url, cache=None, ttl=0):
        if cache and cache.exists() and time.time() - cache.stat().st_mtime < ttl:
            return json.loads(cache.read_bytes())
        response = client.get(url)
        response.raise_for_status()
        data = response.json()
        if cache:
            save(cache, response.content)
        return data

    if domain == "injury":
        collect_tm(client, counts, put)
        data = fetch(
            "https://fantasy.premierleague.com/api/bootstrap-static/", ROOT / "live-fpl.json", 1500
        )
        if (
            not data["events"][0]["deadline_time"].startswith(SEASON[:4])
            or len(data["teams"]) != 20
        ):
            raise ValueError("unexpected season")
        for t in data["teams"]:
            try:
                players = [
                    dict(
                        source_key="pl:" + str(p["code"]),
                        name=p["first_name"] + " " + p["second_name"],
                        status=p["status"],
                        news=p["news"],
                        updated=p["news_added"],
                        chance=p["chance_of_playing_next_round"],
                    )
                    for p in data["elements"]
                    if p["team"] == t["id"]
                ]
                if len(players) < 11 or len({p["source_key"] for p in players}) != len(players):
                    raise ValueError
                put("fpl", SEASON, FPL_NAMES[t["name"]], None, players)
            except KeyError, TypeError, ValueError:
                counts["errors"] += 1
    else:
        now = datetime.now(UTC)
        for comp in dict.fromkeys([*COMP.values(), "eng.4", "esp.1", "ita.1", "ger.1", "fra.1"]):
            for day in sorted({now.date(), (now + timedelta(minutes=90)).date()}):
                try:
                    board = fetch(
                        API + comp + "/scoreboard?dates=" + day.strftime("%Y%m%d"),
                        ROOT / f"live-{comp}-{day}.json",
                        1800,
                    )
                    for event in board["events"]:
                        try:
                            start = datetime.fromisoformat(event["date"])
                            if (
                                not now < start <= now + timedelta(minutes=90)
                                or event["status"]["type"]["state"] != "pre"
                            ):
                                continue
                            counts["window"] += 1
                            report = fetch(API + comp + "/summary?event=" + event["id"])
                            sides = 0
                            for club, payload in starters(report, event):
                                sides += 1
                                payload["competition"] = comp
                                opponent = next(
                                    t["team"]["id"]
                                    for t in event["competitions"][0]["competitors"]
                                    if t["homeAway"] != payload["side"]
                                )
                                name = CLUBS.get(opponent)
                                payload["opponent"] = teams.get(ALIASES.get(name, name))
                                put("espn", event["id"], CLUBS.get(club), start, payload)
                            if sides < 2:
                                counts["pending_sides"] += 2 - sides
                        except (
                            httpx.HTTPError,
                            ValueError,
                            KeyError,
                            TypeError,
                            IndexError,
                            StopIteration,
                        ) as exc:
                            failure("event", comp, day, exc)
                except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                    failure("scoreboard", comp, day, exc)
    return counts


def run(domain):
    ROOT.mkdir(exist_ok=True, parents=True)
    with (ROOT / f"live-{domain}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return dict(status="skipped", reason="busy")
        path = ROOT / f"live-{domain}.json"
        if path.exists() and 0 <= time.time() - path.stat().st_mtime < 240:
            try:
                cached = json.loads(path.read_bytes())
            except ValueError, OSError:
                cached = None
            if (
                isinstance(cached, dict)
                and cached.get("status") == "completed"
                and cached.get("domain") == domain
                and not cached.get("errors")
            ):
                return cached
        try:
            db = psycopg2.connect(
                os.getenv("DATABASE_URL") or "dbname=fqp",
                options="-c lock_timeout=500 -c statement_timeout=5000",
            )
            try:
                db.autocommit = True
                with db.cursor() as c, httpx.Client(timeout=8) as client:
                    counts = collect(c, client, domain)
                    result = dict(
                        status="partial" if counts["errors"] or counts["unmapped"] else "completed",
                        **counts,
                    )
            finally:
                db.close()
        except Exception as exc:
            result = dict(status="error", error=type(exc).__name__)
        result.update(
            domain=domain,
            at=datetime.now(UTC).isoformat(),
            source="FPL + Transfermarkt" if domain == "injury" else "ESPN",
        )
        encoded = json.dumps(result).encode()
        save(path, encoded)
        if domain == "lineup" and result["status"] in ("partial", "error"):
            # A successful retry must not overwrite the previous failure evidence.
            save(ROOT / f"live-lineup-failure-{result['at'][:19].replace(':', '')}.json", encoded)
        return result


if __name__ == "__main__":
    results = [run(k) for k in ("injury", "lineup")]
    print(results)
    if any(r["status"] in ("partial", "error") for r in results):
        raise SystemExit(1)

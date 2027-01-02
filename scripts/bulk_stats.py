"""Import Football-Data English league season CSVs from stage4/bulk/YYzzEx."""

import argparse
import csv
import hashlib
import os
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg2
from psycopg2.extras import Json

from scripts.cross_details import DIR, games


def rows(targets, *, files=None):
    index = defaultdict(list)
    for g in targets.values():
        if g["timing_verified"]:
            index[
                g["source_competition_id"], g["source_season"][:4], g["kickoff"], g["hg"], g["ag"]
            ].append(g)
    for path in sorted((DIR / "bulk").glob("[0-9][0-9][0-9][0-9]E[012]")):
        season, div = path.name[:4], path.name[4:]
        if files is not None and path.name not in files:
            continue
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        with path.open(encoding="utf-8-sig") as stream:
            for r in csv.DictReader(stream):
                try:
                    if r["Div"] != div:
                        continue
                    dt = (
                        datetime.strptime(r["Date"] + " " + r["Time"], "%d/%m/%Y %H:%M")
                        .replace(tzinfo=ZoneInfo("Europe/London"))
                        .astimezone(ZoneInfo("Asia/Shanghai"))
                        .replace(tzinfo=None)
                    )
                    key = (
                        {"E0": "36", "E1": "37", "E2": "英甲"}[div],
                        "20" + season[:2],
                        dt,
                        int(r["FTHG"]),
                        int(r["FTAG"]),
                    )
                except ValueError, TypeError, KeyError:
                    continue
                # Delayed kickoffs and schedule rounding. Never change the feature cutoff.
                yield (
                    path.name,
                    sha,
                    r,
                    [
                        g
                        for offset in range(-30, 31)
                        for g in index.get((*key[:2], dt + timedelta(minutes=offset), *key[3:]), ())
                    ],
                )


NAMES = {
    "AFC Wimbledon": "AFC温布尔登",
    "Arsenal": "阿森纳",
    "Aston Villa": "阿斯顿维拉",
    "Barnsley": "巴恩斯利",
    "Birmingham": "伯明翰",
    "Blackburn": "布莱克本",
    "Blackpool": "布莱克浦",
    "Bolton": "博尔顿",
    "Bournemouth": "伯恩茅斯",
    "Bradford": "布拉德福德",
    "Brentford": "布伦特福德",
    "Brighton": "布莱顿",
    "Bristol City": "布里斯托城",
    "Bristol Rvs": "布里斯托流浪",
    "Bromley": "布罗姆利",
    "Burnley": "伯恩利",
    "Burton": "伯顿",
    "Cambridge": "剑桥联",
    "Cardiff": "卡迪夫城",
    "Charlton": "查尔顿",
    "Chelsea": "切尔西",
    "Coventry": "考文垂",
    "Crawley Town": "克劳利",
    "Crystal Palace": "水晶宫",
    "Derby": "德比郡",
    "Doncaster": "唐卡斯特",
    "Everton": "埃弗顿",
    "Exeter": "埃克塞特城",
    "Fulham": "富勒姆",
    "Huddersfield": "哈德斯菲尔德",
    "Hull": "赫尔城",
    "Ipswich": "伊普斯维奇",
    "Leeds": "利兹联",
    "Leicester": "莱斯特城",
    "Leyton Orient": "莱顿东方",
    "Lincoln": "林肯城",
    "Liverpool": "利物浦",
    "Luton": "卢顿",
    "Man City": "曼彻斯特城",
    "Man United": "曼彻斯特联",
    "Mansfield": "曼斯菲尔德",
    "Middlesbrough": "米德尔斯堡",
    "Millwall": "米尔沃尔",
    "Milton Keynes Dons": "米尔顿凯恩斯",
    "Newcastle": "纽卡斯尔联",
    "Northampton": "北安普敦",
    "Norwich": "诺维奇",
    "Nott'm Forest": "诺丁汉森林",
    "Notts County": "诺茨郡",
    "Oxford": "牛津联队",
    "Peterboro": "彼得堡联",
    "Plymouth": "普利茅斯",
    "Port Vale": "维尔港",
    "Portsmouth": "朴茨茅斯",
    "Preston": "普雷斯顿",
    "QPR": "女王公园巡游者",
    "Reading": "雷丁",
    "Rotherham": "罗瑟汉姆",
    "Sheffield United": "谢菲尔德联",
    "Sheffield Weds": "谢周三",
    "Shrewsbury": "什鲁斯伯里",
    "Southampton": "南安普敦",
    "Stevenage": "斯蒂文尼奇",
    "Stockport": "斯托克港",
    "Stoke": "斯托克城",
    "Sunderland": "桑德兰",
    "Swansea": "斯旺西",
    "Tottenham": "托特纳姆热刺",
    "Watford": "沃特福德",
    "West Brom": "西布罗姆维奇",
    "West Ham": "西汉姆联",
    "Wigan": "维冈竞技",
    "Wolves": "狼队",
    "Wrexham": "雷克瑟姆",
    "Wycombe": "韦康比流浪者",
}


def match_row(r, candidates):
    found = [
        g
        for g in candidates
        if g["home_name"] == NAMES.get(r["HomeTeam"]) and g["away_name"] == NAMES.get(r["AwayTeam"])
    ]
    if len(found) != 1:
        return
    stats = {}
    for code, label in [
        ("S", "射门"),
        ("ST", "射正"),
        ("C", "角球"),
        ("F", "犯规"),
        ("Y", "黄牌"),
        ("R", "红牌"),
    ]:
        pair = [r.get(s + code) for s in "HA"]
        if all(v and v.isdecimal() and int(v) < 100 for v in pair):
            stats[label] = dict(zip(("home", "away"), pair, strict=True))
    if (
        "射门" in stats
        and "射正" in stats
        and all(int(stats["射门"][s]) >= int(stats["射正"][s]) for s in ["home", "away"])
    ):
        return found[0]["fixture_id"], stats


def run(conn, apply, *, targets=None, files=None):
    counts = Counter()
    pending = defaultdict(list)
    if targets is None:
        targets = games(conn)
    for name, sha, r, gs in rows(targets, files=files):
        result = match_row(r, gs)
        if result:
            fid, stats = result
            pending[fid].append((name, sha, stats))
    with conn.cursor() as cur:
        cur.execute(
            "select fixture_id from football_match_details where section='stats' and fixture_id=any(%s)",
            (list(pending),),
        )
        covered = {r[0] for r in cur.fetchall()}
        for fid, items in pending.items():
            if len(items) != 1:
                continue
            ((name, sha, stats),) = items
            counts[name] += 1
            if apply and fid not in covered:
                url = f"https://www.football-data.co.uk/mmz4281/{name[:4]}/{name[4:]}.csv"
                cur.execute(
                    """insert into football_match_details(fixture_id,section,payload,source_url,source_sha256)
    values(%s,'stats',%s,%s,%s) on conflict do nothing""",
                    (fid, Json(stats), url, sha),
                )
                counts["inserted"] += cur.rowcount
    print(len(pending), counts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    conn = psycopg2.connect(
        os.getenv("DATABASE_URL") or "dbname=fqp",
        options="-c lock_timeout=500 -c statement_timeout=15000",
    )
    conn.autocommit = True
    run(conn, args.apply)

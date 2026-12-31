"""Import the reviewed 1229 results from cached source files in one short transaction."""

import csv
import os
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

import psycopg2
from psycopg2.extras import Json

from scripts.english_other_competitions import DIR, ROOT, eligible, load_file, sources
from scripts.football_fixture_identity import IDENTITY_LOCK, _bind_fixture

# Source id, name in the reviewed schedule and existing directory name.
ALIASES = {
    468: ("波尔图", "波尔图"),
    463: ("本菲卡", "本菲卡"),
    459: ("布拉加", "布拉加"),
    466: ("葡萄牙体育", "里斯本竞技"),
    472: ("博德闪耀", "Bodø/Glimt"),
    1986: ("古比斯", "KuPS"),
    478: ("腓特烈斯塔", "Fredrikstad"),
    495: ("维京", "Viking"),
    514: ("特罗姆瑟", "Tromsø"),
    509: ("利勒斯特罗姆", "Lillestrøm"),
}


def reviewed(cur):
    cur.execute(
        "select distinct f.source_match_id,f.home_team_id,f.away_team_id from league_reference_fixtures f join league_reference_batches b on f.batch_id=b.id where b.state='published' and b.source_competition_id in ('36','37')"
    )
    base = [dict(titan=m, home=h, away=a) for m, h, a in cur.fetchall()]
    cohort = {g[s] for g in base for s in ("home", "away")}
    cur.execute(
        "select source_team_id,team_id from football_team_source_links where source_name='titan007' and id_system='league_team'"
    )
    links = {int(k): v for k, v in cur.fetchall()}
    teams = {k: v for k, v in links.items() if v in cohort}
    if len(teams) != 49 or set(teams.values()) != cohort:
        raise ValueError("cohort")
    with (DIR / "补充赛果.csv").open(encoding="utf-8-sig") as f:
        manifest = list(csv.DictReader(f))
    now = datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    rows = [
        g
        for file in sources()
        if not file.endswith("_c41")
        for g in load_file(DIR / file, teams)
        if eligible(g, now)
    ]
    if len(rows) != 1229 or len({g["titan"] for g in rows}) != 1229:
        raise ValueError("count")
    actual = {g["titan"]: {k: str(v) if v is not None else "" for k, v in g.items()} for g in rows}
    if len(manifest) != 1229 or actual != {g["titan"]: g for g in manifest}:
        raise ValueError("manifest")
    if any(g["titan"] in actual for g in base):
        raise ValueError("league collision")
    return rows, links


def resolve(cur, links, sid, name):
    if sid in links:
        return links[sid]
    if sid in ALIASES:
        expected, local = ALIASES[sid]
        if name != expected:
            raise ValueError(sid)
        cur.execute("select id from teams where team_name_cn=%s", (local,))
        [(team,)] = cur.fetchall()
    else:
        cur.execute(
            "insert into teams(team_code,team_name_cn) values(%s,%s) returning id",
            (f"titan007:league_team:{sid}", name),
        )
        team = cur.fetchone()[0]
    if team in links.values():
        raise ValueError(sid)
    cur.execute(
        "insert into football_team_source_links(source_name,id_system,source_team_id,team_id,resolution_method,evidence) values('titan007','league_team',%s,%s,%s,%s)",
        (
            str(sid),
            team,
            "manual" if sid in ALIASES else "source_entity",
            Json({"name": name, "batch": "cross1229"}),
        ),
    )
    links[sid] = team
    return team


def run(conn):
    cur = conn.cursor()
    rows, links = reviewed(cur)
    cur.execute("SET LOCAL lock_timeout='1s'")
    cur.execute("select pg_advisory_xact_lock(%s)", (IDENTITY_LOCK,))
    cur.execute((ROOT / "sql/149_cross_competition.sql").read_text())
    with (DIR / "未计入.csv").open(encoding="utf-8-sig") as f:
        pending = [
            g for g in csv.DictReader(f) if g["status"] == "0" and not g["hg"] and not g["ag"]
        ]
    if len({g["titan"] for g in pending}) != 165:
        raise ValueError("schedule")
    for g in pending:
        cur.execute(
            """insert into football_cross_schedule values(%s,%s,%s,%s,%s)
        on conflict do nothing""",
            (g["titan"], g["start"], g["home_source"], g["away_source"], g["file"]),
        )
    inserted = 0
    for g in rows:
        mid = g["titan"]
        pair = [resolve(cur, links, g[s + "_source"], g[s + "_name"]) for s in ("home", "away")]
        names = {s: g[s] for s in ("home_name", "away_name")}
        evidence = dict(
            method="cross1229",
            team_ids=pair,
            reference_kickoff=g["start"].isoformat(),
            league_name=g["competition"],
            **names,
        )
        binding = _bind_fixture(cur, [("titan007", "matchId", mid)], names, [], evidence, None)
        fid = binding["fixture_id"]
        args = (
            fid,
            mid,
            g["competition"],
            g["file"],
            g["start"],
            *pair,
            *names.values(),
            g["hg"],
            g["ag"],
            g["hh"],
            g["ah"],
            g["neutral"],
        )
        cur.execute(
            "insert into football_cross_results values("
            + ",".join(["%s"] * len(args))
            + ") on conflict do nothing",
            args,
        )
        if cur.rowcount:
            inserted += 1
        else:
            cur.execute("select * from football_cross_results where titan=%s", (mid,))
            if cur.fetchone() != args:
                raise ValueError(mid)
    print("inserted", inserted, "links", len(links))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    with closing(psycopg2.connect(os.getenv("DATABASE_URL") or "dbname=fqp")) as conn:
        if parser.parse_args().apply:
            run(conn)
            conn.commit()
        else:
            print(len(reviewed(conn.cursor())[0]))

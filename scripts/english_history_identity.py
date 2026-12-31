"""Register reviewed English clubs and explicitly selected late JC fixture links.

Run in one transaction. Published history remains immutable. A stale schedule
can prove fixture identity, never a result or a prematch feature.
"""

import argparse
from collections import defaultdict
from os import environ

import psycopg2
from psycopg2.extras import Json, RealDictCursor

from scripts.football_fixture_identity import (
    IDENTITY_LOCK,
    _bind_fixture,
    history_identity_conflicts,
)
from scripts.sources.titan007.fixture_links import LEAGUES, clubs, league_for_name
from scripts.team_registry import official_team_code


def register(cur, batch):
    cur.execute(
        """SELECT source_home_team_id,home_name FROM football_history_matches
      WHERE batch_id=%s AND source_competition_id in (36,37)
      UNION SELECT source_away_team_id,away_name FROM football_history_matches
      WHERE batch_id=%s AND source_competition_id in (36,37)""",
        (batch, batch),
    )
    titan = {c.titan_id: c for c in clubs().values()}
    seen = set()
    for key, name in cur.fetchall():
        if key not in titan or name not in titan[key].titan_names:
            raise ValueError(f"球探球队不一致 {key}")
        seen.add(key)
    if seen != set(titan):
        raise ValueError("批次未覆盖全部审核球队")
    cur.execute("""SELECT DISTINCT raw_json->>'homeTeamId',home_team_name FROM official_matches
        WHERE league_name IN ('英格兰超级联赛','英格兰冠军联赛') AND sport_type='football'
        AND raw_json->>'source' IS DISTINCT FROM '500.com'
        UNION SELECT raw_json->>'awayTeamId',away_team_name FROM official_matches
        WHERE league_name IN ('英格兰超级联赛','英格兰冠军联赛') AND sport_type='football'
        AND raw_json->>'source' IS DISTINCT FROM '500.com'""")
    official = set(cur.fetchall())
    ids = set()
    for jc, c in clubs().items():
        name = c.lottery_name
        if {p for p in official if p[0] == str(jc) or p[1] == name} != {(str(jc), name)}:
            raise ValueError(f"体彩球队不一致 {jc}")
        code = official_team_code("jc:" + str(jc))
        cur.execute(
            "SELECT id,team_name_cn FROM teams WHERE team_code=%s OR team_name_cn=%s", (code, name)
        )
        rows = cur.fetchall()
        if not rows:
            cur.execute(
                """INSERT INTO teams(team_code,team_name_cn,short_name,country)
             VALUES(%s,%s,%s,'England') RETURNING id""",
                (code, name, name[:8]),
            )
            tid = cur.fetchone()[0]
        elif len(rows) == 1 and rows[0][1] == name:
            tid = rows[0][0]
        else:
            raise ValueError(f"球队主记录冲突 {jc}")
        if tid in ids:
            raise ValueError("球队身份重复")
        ids.add(tid)
        cur.execute(
            "SELECT 1 FROM team_aliases WHERE team_id=%s AND source_name='sporttery_id' AND alias_name<>%s",
            (tid, str(jc)),
        )
        if cur.fetchone():
            raise ValueError(f"已有不同体彩编号 {jc}")
        aliases = [("sporttery_id", str(jc)), ("sporttery", name)]
        aliases.extend(("titan007", n) for n in c.titan_names)
        for src, label in aliases:
            cur.execute(
                """INSERT INTO team_aliases(team_id,source_name,alias_name,language,confidence,is_verified)
                VALUES(%s,%s,%s,'zh',1,true) ON CONFLICT(source_name,alias_name) DO UPDATE SET is_verified=true,confidence=1
                WHERE team_aliases.team_id=excluded.team_id AND team_aliases.is_verified IS NOT TRUE""",
                (tid, src, label),
            )
            cur.execute(
                "SELECT team_id,is_verified FROM team_aliases WHERE source_name=%s AND alias_name=%s",
                (src, label),
            )
            if cur.fetchone() != (tid, True):
                raise ValueError(f"别名冲突 {src} {label}")
        cur.execute(
            """INSERT INTO football_team_source_links
           (source_name,id_system,source_team_id,team_id,resolution_method,evidence)
           VALUES('titan007','league_team',%s,%s,'verified_alias',%s) ON CONFLICT DO NOTHING""",
            (
                str(c.titan_id),
                tid,
                Json(dict(jc_team_id=jc, name=name, titan_names=c.titan_names, batch_id=batch)),
            ),
        )
        cur.execute(
            """SELECT source_team_id,team_id FROM football_team_source_links
         WHERE source_name='titan007' AND id_system='league_team' AND (source_team_id=%s OR team_id=%s)""",
            (str(c.titan_id), tid),
        )
        if cur.fetchall() != [(str(c.titan_id), tid)]:
            raise ValueError(f"球探编号冲突 {jc}")
    return len(ids)


def verify(m, t):
    raw = m["raw_json"]
    kickoff = m["kickoff_time"]
    lid = league_for_name(m["league_name"])
    if (
        not lid
        or lid != t["source_competition_id"]
        or LEAGUES.get(int(raw["leagueId"])) != lid
        or raw.get("source") == "500.com"
        or str(raw["matchId"]) != m["source_match_id"]
        or not m["official_match_code"]
        or raw["matchNumStr"] != m["official_match_code"]
        or raw["businessDate"] != str(m["business_date"])
        or raw["matchDate"] != str(kickoff.date())
        or raw["matchTime"] != kickoff.strftime("%H:%M")
        or kickoff != t["local_time"]
        or m["result_status"] != "confirmed"
        or m["match_status"] != "Settled"
        or t["official_match_id"] not in (None, m["id"])
        or t["source_metadata"].get("lottery_links")
        or t["source_home_team_id"] == t["source_away_team_id"]
    ):
        raise ValueError("比赛身份或状态冲突")
    for side in ("home", "away"):
        c = clubs()[int(raw[side + "TeamId"])]
        if (
            c.lottery_name != m[side + "_team_name"]
            or c.lottery_name != raw[side + "TeamAllName"]
            or c.titan_id != t["source_" + side + "_team_id"]
            or t[side + "_name"] not in c.titan_names
        ):
            raise ValueError("主客队冲突")
    if t["match_status"] in ("live", "scheduled"):
        return "identity_only"
    for side in ("home", "away"):
        score = (m["half_" + side + "_goals"], m["full_" + side + "_goals"])
        if (
            t["match_status"] != "finished"
            or None in score
            or score != (t["source_metadata"].get(side + "_half"), t[side + "_goals"])
        ):
            raise ValueError("半全场比分冲突")
    return "scores_verified"


def apply(conn, batch, official_ids):
    if conn.autocommit or len(set(official_ids)) != len(official_ids):
        raise ValueError("需要事务和唯一比赛编号")
    with conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout='3s'")
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (IDENTITY_LOCK,))
        cur.execute(
            "SELECT content_sha256 FROM football_history_batches WHERE id=%s AND source_name='titan007' AND state='published'",
            (batch,),
        )
        digest = cur.fetchone()[0]
        count = register(cur, batch)
        links = defaultdict(list)
        for pk in official_ids:
            with conn.cursor(cursor_factory=RealDictCursor) as read:
                read.execute(
                    """SELECT m.*,r.result_status,r.half_home_goals,r.half_away_goals,r.full_home_goals,r.full_away_goals
                    FROM official_matches m JOIN official_results r ON m.id=r.match_id
                    WHERE m.id=%s AND m.sport_type='football' FOR SHARE OF m,r""",
                    (pk,),
                )
                m = read.fetchone()
                raw = m["raw_json"]
                read.execute(
                    """SELECT *,kickoff_at AT TIME ZONE 'Asia/Shanghai' AS local_time
                    FROM football_history_matches WHERE batch_id=%s AND source_competition_id=%s
                    AND source_home_team_id=%s AND source_away_team_id=%s
                    AND kickoff_at AT TIME ZONE 'Asia/Shanghai'=%s""",
                    (
                        batch,
                        league_for_name(m["league_name"]),
                        clubs()[int(raw["homeTeamId"])].titan_id,
                        clubs()[int(raw["awayTeamId"])].titan_id,
                        m["kickoff_time"],
                    ),
                )
                (t,) = read.fetchall()
            proof = verify(m, t)
            mid = t["source_match_id"]
            if history_identity_conflicts(cur, pk, mid):
                raise ValueError(f"历史关联冲突 {pk}")
            names = {key: m[key] for key in ("league_name", "home_team_name", "away_team_name")}
            cur.execute(
                """SELECT DISTINCT fixture_id FROM football_pool_issue_matches
               WHERE identity_status='linked' AND league_name=%s AND home_team_name=%s AND away_team_name=%s AND kickoff_time=%s""",
                (*names.values(), m["kickoff_time"]),
            )
            exact = {row[0] for row in cur.fetchall()}
            evidence = dict(
                **names,
                method="reviewed_english_ids_exact_kickoff",
                history_batch_id=batch,
                history_content_sha256=digest,
                history_source_match_id=mid,
                official_match_id=pk,
                kickoff_time=m["kickoff_time"].isoformat(),
                result_check=proof,
                historical_prematch_eligible=False,
                jc_team_ids=[raw["homeTeamId"], raw["awayTeamId"]],
                titan_team_ids=[t["source_home_team_id"], t["source_away_team_id"]],
            )
            result = _bind_fixture(
                cur,
                [
                    ("sporttery", "jc.matchId", m["source_match_id"]),
                    ("titan007", "matchId", str(mid)),
                ],
                names,
                exact,
                evidence,
                pk,
            )
            if result["identity_status"] != "linked":
                raise ValueError(f"来源关联冲突 {pk}")
            links[proof].append((pk, mid))
        return count, dict(links)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=int, required=True)
    parser.add_argument("--official-ids", type=int, nargs="+", required=True)
    parser.add_argument("--commit", action="store_true")
    args = parser.parse_args()
    with psycopg2.connect(environ["DATABASE_URL"]) as conn:
        print(apply(conn, args.batch, args.official_ids))
        if not args.commit:
            conn.rollback()

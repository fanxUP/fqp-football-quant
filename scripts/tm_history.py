"""Historical roster checks and dated moves from the same player-scores export."""

import argparse
import os
from collections import Counter, defaultdict
from datetime import date

import psycopg2

from scripts.tm_season import CLUBS, fixtures, rows, sections


def run(db, apply):
    counts = Counter()
    with db.cursor() as c:

        def put(table, values):
            counts[table] += 1
            if apply:
                try:
                    c.execute(f"insert into {table} values %s on conflict do nothing", (values,))
                    counts["added_" + table] += c.rowcount
                except psycopg2.Error as exc:
                    counts["errors"] += 1
                    print(table, exc.pgcode)

        c.execute("select source_key from football_player_sources where source_key like 'tm:%'")
        keys = {r[0] for r in c}
        # Do not treat scheduled loan returns beyond the last completed dataset day as actual moves.
        through = min(
            date.today().isoformat(),
            max(
                r["date"]
                for r in rows("games")
                if r["competition_id"] == "GB1" and r["home_club_goals"].isdigit()
            ),
        )
        # A later appearance confirms the destination of a move after the
        # export's final EPL game, including returns from loan.
        c.execute(
            """select tm.source_key,t.team_name_cn,max(g.kickoff::date)
        from football_player_games g join football_player_sources s using(source_key)
        join football_player_sources tm on tm.player_id=s.player_id
        join teams t on g.team_id=t.id where tm.source_key like 'tm:%%'
        and (g.minutes>0 or g.started) and g.kickoff::date>%s and g.kickoff::date<=current_date
        group by 1,2""",
            (through,),
        )
        proof = {(k, CLUBS.get(team)): str(day) for k, team, day in c}
        c.execute(
            "select source_key,moved_on::text,from_id::text,to_id::text from football_player_transfers"
        )
        known = set(c.fetchall())
        for r in rows("transfers"):
            if (
                "tm:" + r["player_id"],
                r["transfer_date"],
                r["from_club_id"],
                r["to_club_id"],
            ) in known:
                continue
            key = "tm:" + r["player_id"]
            if (
                key not in keys
                or not r["transfer_date"]
                or r["transfer_date"] > max(through, proof.get((key, r["to_club_id"]), ""))
                or r["from_club_id"] == r["to_club_id"]
            ):
                continue
            if not all(r[s + "_club_id"].isdigit() and r[s + "_club_name"] for s in ("from", "to")):
                continue
            put(
                "football_player_transfers",
                (
                    key,
                    r["transfer_date"],
                    int(r["from_club_id"]),
                    int(r["to_club_id"]),
                    r["from_club_name"],
                    r["to_club_name"],
                    "davidcariboo/player-scores/transfers.csv",
                ),
            )
        c.execute(
            "select fixture_id,tm_id from football_absence_links except select fixture_id,tm_id from football_absence_sheets"
        )
        check = defaultdict(set)
        for fid, tm in c:
            check[fid].add(tm)
        matches = (
            {
                i: v
                for i, v in fixtures(db).items()
                if v[1]["competition_id"] == "GB1" and v[0]["fixture_id"] in check
            }
            if check
            else {}
        )
        by = defaultdict(list)
        if matches:
            for r in rows("game_lineups"):
                if r["game_id"] in matches:
                    by[r["game_id"]].append(r)
        for i, (g, r) in matches.items():
            if not next(sections(r, by[i], []), None):
                continue
            if min(Counter(p["club_id"] for p in by[i]).values()) < 18:
                continue
            listed = {p["player_id"] for p in by[i]}
            for tm in check[g["fixture_id"]]:
                put("football_absence_sheets", (g["fixture_id"], tm, i, tm in listed))
    print(through, counts)
    if counts["errors"]:
        raise RuntimeError("Check history failures")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    db = psycopg2.connect(
        os.getenv("DATABASE_URL") or "dbname=fqp",
        options="-c lock_timeout=500 -c statement_timeout=15000",
    )
    db.autocommit = True
    run(db, parser.parse_args().apply)

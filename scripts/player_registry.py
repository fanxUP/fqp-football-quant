"""Persist scoped player aliases and observed appearances without assuming transfer dates."""

import csv
from collections import defaultdict
from pathlib import Path
from uuid import uuid4

from psycopg2.extras import execute_values

from scripts.cross_details import games
from scripts.detail_evidence import identities


def roster_by_id(xi, apps):
    # Only the canonical lineup determines starts. Minute feeds may use
    # another player namespace even for the same starting XI.
    roster = {p["player_id"]: dict(p, starter=False) for p in (apps or {}).get("players", [])}
    roster.update({p["player_id"]: p for p in (xi or [])})
    return roster


# Manually verified pairs. These are provider IDs, never fuzzy name rules.
# The two Plzen profiles both resolve to #6 and the same Opta player in
# 5863 and 6754. Keep raw IDs and refuse any overlapping ESPN fixture.
REVIEWED = {
    # Forest Green #3, Neil Kengni Kuemo, Opta match sheets 6139 and 6635.
    "opta:f4a559iour1xcbyuewysrlzah": "opta:61diot3u3exeei5du920te9sk",
    "opta:7j2h7bq14b9n6xephp8vchfu2": "pl:494928",  # Juanlu #24, 6683/6700
    "espn:192929": "pl:169359",  # Matt Targett, Newcastle and Middlesbrough
    "tm:848682": "pl:578545",  # Kosta Nedeljkovic, Villa #20
    # Same two clubs before and after the 2026 summer move.
    "espn:304470": "tm:743591",  # Sávio / Savinho
    "espn:201304": "tm:673492",  # Morato
    "opta:bocgbpxctelmsucqoba2dujca": "tm:673492",
    "espn:303726": "espn:326596",
    # Same club and shirt across independent match sheets.
    "espn:173666": "tm:16306",  # Manchester United 18
    "opta:6nb8hub5usi3iasywa2fjf1lh": "tm:16306",
    "espn:231828": "tm:357565",  # Manchester City 16
    "opta:dqfk7czrayirrvonirtk2mk15": "tm:357565",
    "espn:289511": "tm:595809",  # Everton 14 then 9
    "espn:318087": "tm:743597",  # Palace 11
    "opta:c1t15gruivggercijwgto2yac": "tm:743597",  # 5714 and 5717
    "espn:235116": "pl:224995",  # Bournemouth 17, 5719
    "espn:318680": "pl:531442",  # Leicester 7, 2925 TM and Opta
    "opta:8fzlajntb46z03pjf53ua3z10": "espn:365355",  # 5361,5373,5382
    "opta:9rnlusrvrnnnn6738eym2ytxw": "espn:392313",  # 64,5374
    "tm:627248": "espn:296615",  # Lewis Dobbin, same DOB and Southampton history
    "tm:586834": "espn:317718",  # Jesurun Rak-Sakyi, same DOB and loan destination
    "tm:661208": "espn:312592",  # Leo Hjelde, same DOB and Sunderland history
    "tm:660768": "espn:326220",  # Max Thompson, Newcastle goalkeeper and Gateshead
    "tm:814848": "espn:330618",  # Owen Goodman, Palace keeper and Dundee loan
    "tm:874538": "espn:348305",  # Ryan Trevitt, same DOB and Wigan history
    "espn:409932": "tm:1286987",  # Harrison Bettoni, official Chelsea move from Wigan; same Wigan 2025/26 squad
    "espn:172922": "pl:111773",  # Emil Krafth, Newcastle #17 and exact full name across ESPN and PL
    "espn:298524": "pl:441428",  # Jarell Quansah, Liverpool #78 and exact full name across ESPN and PL
    "espn:310598": "opta:u4p0xblzwysukkqdenv2j9qs",  # Callum Doyle, Wrexham #2
    "espn:234449": "opta:egr5n9jynbg3llc2tn2g5ncnp",  # George Dobson, Wrexham #15
    # Danny Imray's ESPN identity owns the linked 2026 summer move; merge the Opta alias into it.
    "opta:6kcz7wxabmd0c0se921y5tm5m": "espn:326250",  # Danny Imray, Wrexham #30
    "espn:301285": "opta:7ybjr8x5s8j4zj17p544h6rmy",  # George Thomason, Wrexham #14
}


def reconcile_reviewed(c):
    # Ryan Trevitt has an FPL/PL group and an ESPN/Opta group. The ESPN
    # profile DOB matches the Transfermarkt profile; fixture sets are disjoint.
    keys = ["fpl:2024-25:602", "fpl:2025-26:134", "pl:591357"]
    c.execute(
        """update football_player_sources s set player_id=t.player_id,evidence=t.source_key
        from football_player_sources t where t.source_key='espn:348305'
        and s.source_key=any(%s) and s.player_id<>t.player_id
        and (select array_agg(a.source_key::text order by a.source_key)
             from football_player_sources a where a.player_id=s.player_id)=%s
        and not exists(select from football_window_players where player_id=s.player_id)
        and not exists(select from football_player_sources a where a.player_id=t.player_id
                       and split_part(a.source_key,':',1) in ('fpl','pl'))
        and not exists(select from football_player_games g join football_player_games h using(fixture_id)
            join football_player_sources a on h.source_key=a.source_key
            where g.source_key=any(%s) and a.player_id=t.player_id)""",
        (keys, sorted(keys), keys),
    )
    changed = c.rowcount
    # Alex Murphy, Newcastle #37 and Bolton. Move both aliases together
    # only while the reviewed source group is intact and fixtures disjoint.
    keys = ["tm:900601", "opta:en2qiiaubgikr1aeklrzkku8k"]
    c.execute(
        """update football_player_sources s set player_id=t.player_id,evidence=t.source_key
        from football_player_sources t where t.source_key='pl:545477'
        and s.source_key=any(%s) and s.player_id<>t.player_id
        and (select array_agg(a.source_key::text order by a.source_key)
             from football_player_sources a where a.player_id=s.player_id)=%s
        and not exists(select from football_window_players where player_id=s.player_id)
        and not exists(select from football_player_sources a where a.player_id=t.player_id
                       and split_part(a.source_key,':',1) in ('tm','opta'))
        and not exists(select from football_player_games g join football_player_games h using(fixture_id)
            join football_player_sources a on h.source_key=a.source_key
            where g.source_key=any(%s) and a.player_id=t.player_id)""",
        (keys, sorted(keys), keys),
    )
    changed += c.rowcount
    # Danny Imray already has a reviewed Opta/Transfermarkt source group.
    # Keep the linked 2026-summer announcement on the ESPN player row while
    # moving the intact Opta/TM pair together after a same-team review.
    keys = ["opta:6kcz7wxabmd0c0se921y5tm5m", "tm:862109"]
    c.execute(
        """update football_player_sources s set player_id=t.player_id,evidence=t.source_key
        from football_player_sources t where t.source_key='espn:326250'
        and s.source_key=any(%s) and s.player_id<>t.player_id
        and (select array_agg(a.source_key::text order by a.source_key)
             from football_player_sources a where a.player_id=s.player_id)=%s
        and not exists(select from football_window_players where player_id=s.player_id)
        and not exists(select from football_player_sources a where a.player_id=t.player_id
                       and a.source_key<>t.source_key
                       and split_part(a.source_key,':',1) in ('tm','opta'))
        and not exists(select from football_player_games g join football_player_games h using(fixture_id)
            join football_player_sources a on h.source_key=a.source_key
            where g.source_key=any(%s) and a.player_id=t.player_id and
            (g.team_id<>h.team_id or exists(
              select from football_match_details d where d.fixture_id=g.fixture_id
              and d.section='lineups'
              and d.payload @> jsonb_build_array(jsonb_build_object('player_id',g.source_key))
              and d.payload @> jsonb_build_array(jsonb_build_object('player_id',h.source_key)))
            or split_part(g.source_key,':',1)=split_part(h.source_key,':',1)))""",
        (keys, sorted(keys), keys),
    )
    changed += c.rowcount
    for key, anchor in REVIEWED.items():
        c.execute(
            """update football_player_sources s set player_id=t.player_id,evidence=t.source_key
            from football_player_sources t
            where s.source_key=%s and t.source_key=%s and s.player_id<>t.player_id
            and s.evidence=s.source_key
            and not exists(select from football_window_players where player_id=s.player_id)
            and not exists(select from football_player_sources a
                where a.player_id=s.player_id and a.source_key<>s.source_key)
            and not exists(select from football_player_sources a where a.player_id=t.player_id
                and a.source_key<>t.source_key
                and split_part(a.source_key,':',1)=split_part(s.source_key,':',1))
            and not exists(select from football_player_games g join football_player_games h using(fixture_id)
                join football_player_sources a on h.source_key=a.source_key
                where g.source_key=s.source_key and a.player_id=t.player_id and
                (g.team_id<>h.team_id or exists(
                  select from football_match_details d where d.fixture_id=g.fixture_id
                  and d.section='lineups'
                  and d.payload @> jsonb_build_array(jsonb_build_object('player_id',g.source_key))
                  and d.payload @> jsonb_build_array(jsonb_build_object('player_id',h.source_key)))
                or split_part(g.source_key,':',1)=split_part(h.source_key,':',1)))""",
            (key, anchor),
        )
        changed += c.rowcount
    return changed


def register(conn, fixtures=None):
    scoped = fixtures is not None
    if not scoped:
        fixtures = {g["fixture_id"]: g for g in games(conn).values() if g["timing_verified"]}
    groups = defaultdict(set)
    for key, code in identities().items():
        groups["pl:" + code].update((key, "pl:" + code))
    rows = []
    with conn.cursor() as c:
        c.execute(
            """select fixture_id,l.payload,a.payload from
        (select fixture_id,payload from football_match_details where section='lineups') l
        full join (select fixture_id,payload from football_match_details where section='appearances') a using(fixture_id)"""
            + (" where fixture_id=any(%s)" if scoped else ""),
            (list(fixtures),) if scoped else None,
        )
        for fid, xi, apps in c.fetchall():
            if fid not in fixtures:
                continue
            g = fixtures[fid]
            loads = {p["player_id"]: p["minutes"] for p in (apps or {}).get("players", [])}
            roster = roster_by_id(xi, apps)
            for pid, p in roster.items():
                if not pid:
                    continue
                key = f"titan:{pid}" if isinstance(pid, int) else pid
                rows.append(
                    (
                        fid,
                        g[p["side"]],
                        key,
                        g["start"],
                        p.get("player_name") or key,
                        bool(p.get("starter")),
                        loads.get(pid),
                    )
                )
        touched = {row[2] for row in rows}
        if scoped and not touched:
            return
        with (
            Path(__file__).resolve().parents[1] / "configs/titan007/english_opta_links.csv"
        ).open() as stream:
            anchors = {k: a for a, keys in groups.items() for k in keys}
            records = list(csv.DictReader(stream))
            if scoped:
                anchors_needed = {anchors.get(k, k) for k in touched}
                anchors_needed.update(
                    anchors.get(r["anchor"], r["anchor"])
                    for r in records
                    if r["source_key"] in touched
                )
                groups = defaultdict(set, {a: g for a, g in groups.items() if a in anchors_needed})
                records = [
                    r for r in records if anchors.get(r["anchor"], r["anchor"]) in anchors_needed
                ]
                keys = touched | anchors_needed | {r["source_key"] for r in records}
                keys.update(k for keys_in_group in groups.values() for k in keys_in_group)
                c.execute(
                    "select source_key,player_id::text from football_player_sources where source_key=any(%s)",
                    (list(keys),),
                )
            else:
                c.execute("select source_key,player_id::text from football_player_sources")
            known = dict(c.fetchall())
            for r in records:
                key = r["anchor"]
                if key not in known and key not in anchors:
                    continue
                groups[anchors.get(key, key)].update((r["source_key"], key))
        c.execute("select to_regclass('football_player_performance')")
        if c.fetchone()[0] and not scoped:
            c.execute("select distinct source_key from football_player_performance")
            mapped = set().union(*groups.values())
            for (source,) in c.fetchall():
                if source not in mapped:
                    groups[source].add(source)
        linked = set().union(*groups.values())
        for row in rows:
            if row[2] not in linked:
                groups[row[2]].add(row[2])
        new = []
        aliases = []
        conflicts = 0
        for anchor, keys in groups.items():
            ids = {known[k] for k in keys if k in known}
            # Attach a previously unlinked provider singleton only to a reviewed anchor.
            if len(ids) > 1 and anchor in known:
                for key in sorted(keys):
                    if (
                        not key.startswith(("espn:", "opta:"))
                        or key not in known
                        or known[key] == known[anchor]
                    ):
                        continue
                    c.execute(
                        """update football_player_sources s set player_id=%s,evidence=%s
                      where source_key=%s and player_id=%s and evidence=source_key
                      and not exists(select 1 from football_player_sources a where a.player_id=s.player_id and a.source_key<>s.source_key)
                      and not exists(select 1 from football_player_sources a where a.player_id=%s and split_part(a.source_key,':',1)=split_part(s.source_key,':',1))
                      and not exists(select 1 from football_player_games g join football_player_games h using(fixture_id)
                        join football_player_sources a on h.source_key=a.source_key
                        where g.source_key=s.source_key and a.player_id=%s and (g.team_id<>h.team_id or (g.started<>h.started and exists(select from football_match_details d where d.fixture_id=g.fixture_id and d.section='lineups' and d.payload @> jsonb_build_array(jsonb_build_object('player_id',g.source_key)) and d.payload @> jsonb_build_array(jsonb_build_object('player_id',h.source_key))))))""",
                        (known[anchor], anchor, key, known[key], known[anchor], known[anchor]),
                    )
                    if c.rowcount:
                        known[key] = known[anchor]
                ids = {known[k] for k in keys if k in known}
            if len(ids) > 1:
                conflicts += 1
                continue
            if not ids:
                new.append((str(uuid4()),))
            uid = next(iter(ids)) if ids else new[-1][0]
            for key in keys:
                if key not in known:
                    aliases.append((key, uid, anchor))
                    known[key] = uid
        execute_values(c, "insert into football_players(id) values %s", new)
        execute_values(c, "insert into football_player_sources values %s", aliases)
        execute_values(
            c,
            """insert into football_player_games values %s on conflict(fixture_id,source_key)
        do update set minutes=coalesce(excluded.minutes,football_player_games.minutes),
        started=football_player_games.started or excluded.started
        where (football_player_games.minutes is null and excluded.minutes is not null)
        or (excluded.started and not football_player_games.started)""",
            [r for r in rows if r[2] in known],
            page_size=1000,
        )
        c.execute("select to_regclass('football_window_players')")
        if c.fetchone()[0]:
            reconcile_reviewed(c)
        print(
            "players",
            len(new),
            "aliases",
            len(aliases),
            "conflicts",
            conflicts,
            "observations",
            len(rows),
        )


def sync(conn, fixtures=None):
    conn.autocommit = False
    try:
        with conn:
            with conn.cursor() as c:
                c.execute("select pg_try_advisory_xact_lock(1513549)")
                if not c.fetchone()[0]:
                    return
            register(conn, fixtures)
        return True
    finally:
        conn.autocommit = True

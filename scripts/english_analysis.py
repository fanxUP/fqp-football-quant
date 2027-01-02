"""English pre-match analysis. Run with python -m scripts.english_analysis."""

import json
import os
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts.english_fixture_history import CROSS_FIXTURES, ENGLISH_FIXTURES
from scripts.english_score_history import timing_reviews
from scripts.sources.titan007.odds import change_at, line_value

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data/sources/titan007/titan007.db"


def fixtures(cur, *, include_odds=True, room=None):
    source = f"({ENGLISH_FIXTURES})"
    prefix = scope = ""
    if room:
        # Rank needs every team in the target batch. Other seasons only need the pair.
        prefix = f"WITH league AS ({ENGLISH_FIXTURES})"
        source = "league"
        scope = """WHERE e.batch_id IN (SELECT batch_id FROM league WHERE official_id=%(match)s)
             OR e.home IN %(teams)s OR e.away IN %(teams)s"""
    cur.execute(
        f"""
    {prefix}
    SELECT e.*, f.round_id,
      coalesce((h.source_metadata->>'home_half')::int,r.half_home_goals) hh,
      coalesce((h.source_metadata->>'away_half')::int,r.half_away_goals) ah,
      m.kickoff_time official_start
    FROM {source} e
    JOIN league_reference_fixtures f ON f.batch_id=e.batch_id AND f.source_match_id=e.titan
    JOIN league_reference_batches b ON b.id=e.batch_id
    JOIN football_history_matches h ON h.batch_id=(b.raw_payload->>'history_batch')::bigint
      AND h.source_match_id=e.titan::bigint
    LEFT JOIN official_matches m ON m.id=e.official_id
    LEFT JOIN official_results r ON r.match_id=m.id AND r.result_status IN ('confirmed','final')
    {scope}
    ORDER BY e.start DESC,e.titan DESC""",
        room,
    )
    keys = [d[0] for d in cur.description]
    reviews = timing_reviews()
    rows = []
    for row in cur.fetchall():
        x = dict(zip(keys, row, strict=True))
        times = [x["kickoff"], x["official_start"] or x["kickoff"]]
        if x["titan"] in reviews and reviews[x["titan"]][2] == "kickoff_range":
            times.extend(v.replace(tzinfo=None) for v in reviews[x["titan"]][:2])
        x["early"] = min(times)
        x["end"] = max(times) + timedelta(hours=3)
        rows.append(x)
    if not include_odds:
        return rows
    by_id = {x["official_id"]: x for x in rows if x["official_id"]}
    cur.execute(
        """
      SELECT match_id,play_type,handicap,snapshot_time,
             max(sp_value) FILTER (WHERE option_code='h'),
             max(sp_value) FILTER (WHERE option_code='d'),
             max(sp_value) FILTER (WHERE option_code='a')
      FROM official_odds_snapshots WHERE play_type IN ('spf','rqspf')
        AND match_id=ANY(%s) AND is_open AND sp_value>0
      GROUP BY match_id,play_type,handicap,snapshot_time
      HAVING count(*)=3 AND count(distinct option_code)=3 ORDER BY snapshot_time
    """,
        (list(by_id),),
    )
    for mid, kind, line, at, h, d, a in cur.fetchall():
        if h and d and a:
            by_id[mid].setdefault("official", []).append(
                (kind, str(line or ""), at, [float(h), float(d), float(a)])
            )
    return rows


def markets(mid, kickoff, before, path=DB):
    groups = defaultdict(list)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
        for kind, cid, seq, h, line, a, raw in db.execute(
            """
          SELECT odds_type,company_id,seq,home,line,away,change_time FROM odds_history
          WHERE match_id=? AND (minute IS NULL OR minute='') AND (score IS NULL OR score='')
          AND ((source='1x2d' AND odds_type='europe' AND coalesce(status,'')!='滚')
          OR (source='vip' AND odds_type IN ('asian','overunder') AND status IN ('早','即','初')))
          """,
            (int(mid),),
        ):
            at = change_at(raw, kickoff)
            if at and at < before and h and a and line_value(line) is not None:
                groups[kind, cid].append((at, -seq, [h, line, a]))
    result = []
    for (kind, cid), values in sorted(groups.items()):
        values.sort()
        first, last = values[0], values[-1]
        result.append(
            dict(
                market=kind,
                company=cid,
                count=len(values),
                first=first[2],
                last=last[2],
                since=first[0].isoformat(),
                until=last[0].isoformat(),
                changes=sum(a[2] != b[2] for a, b in zip(values, values[1:], strict=False)),
            )
        )
    return result


def outcome(a, b):
    return "胜" if a > b else "负" if a < b else "平"


def record(rows, team):
    results = Counter()
    halves = Counter()
    gf = ga = 0
    for x in rows:
        a, b, c, d = x["hg"], x["ag"], x["hh"], x["ah"]
        if x["away"] == team:
            a, b, c, d = b, a, d, c
        gf += a
        ga += b
        results[outcome(a, b)] += 1
        if c is not None and d is not None and 0 <= c <= a and 0 <= d <= b:
            halves[outcome(c, d) + outcome(a, b)] += 1
    return dict(
        n=len(rows),
        wins=results["胜"],
        draws=results["平"],
        losses=results["负"],
        gf=gf,
        ga=ga,
        halfFull=dict(halves),
        samples=[x["titan"] for x in rows],
    )


def analyze(rows, target, as_of, path=DB, *, form_only=False):
    cutoff = min(as_of, target["early"])
    data = {k: target[k] for k in ("fixture_id", "titan", "official_id", "home_name", "away_name")}
    data.update(cutoff=cutoff.isoformat(), verified=target["timing_verified"])
    if not data["verified"]:
        return data
    pair = {target["home"], target["away"]}
    table = defaultdict(lambda: [0, 0, 0, 0])
    meetings = []
    history = defaultdict(list)
    for x in rows:
        if (
            x["end"] >= cutoff
            or x["fixture_id"] == target["fixture_id"]
            or not x["timing_verified"]
        ):
            continue
        if x["hg"] is None or x["ag"] is None or min(x["hg"], x["ag"]) < 0:
            continue
        if {x["home"], x["away"]} == pair:
            meetings.append(x)
        for side, a, b in [("home", x["hg"], x["ag"]), ("away", x["ag"], x["hg"])]:
            team = x[side]
            if team in pair:
                history[team].append(x)
            if x["batch_id"] == target["batch_id"] and x["round_id"] != "playoff":
                score = table[team]
                score[0] += 3 if a > b else int(a == b)
                score[1] += a - b
                score[2] += a
                score[3] += 1
    data["meetings"] = record(meetings, target["home"])
    for side in ("home", "away"):
        team = target[side]
        games = history[team]
        standing = None
        if team in table:
            s = table[team]
            standing = dict(
                points=s[0], played=s[3], rank=1 + sum(v[:3] > s[:3] for v in table.values())
            )
        scheduled = [
            x
            for x in rows
            if cutoff <= x["start"] < target["early"]
            and team in (x["home"], x["away"])
            and x["timing_verified"]
        ]
        prior = scheduled or games
        gap = (target["early"] - prior[0]["start"]).total_seconds() / 3600 if prior else None
        data[side] = dict(
            recent=record(games[:5], team),
            venue=record([x for x in games if x[side] == team and not x.get("neutral")][:5], team),
            standing=standing,
            intervalHours=round(gap, 1) if prior else None,
            scheduled14=sum(target["early"] - x["start"] <= timedelta(days=14) for x in scheduled),
            last14=sum(target["early"] - x["start"] <= timedelta(days=14) for x in games),
            windowComplete=cutoff == target["early"],
        )
    if form_only:
        return data
    try:
        data["markets"] = markets(target["titan"], target["kickoff"], cutoff, path)
    except sqlite3.Error:
        data["markets"] = None
    official = defaultdict(list)
    for kind, line, at, quote in target.get("official", []):
        if at < cutoff:
            official[kind, line].append((at, quote))
    data["official"] = [
        dict(
            market=kind,
            company=line,
            count=len(v),
            first=v[0][1],
            last=v[-1][1],
            since=v[0][0].isoformat(),
            until=v[-1][0].isoformat(),
            changes=sum(a[1] != b[1] for a, b in zip(v, v[1:], strict=False)),
        )
        for (kind, line), v in official.items()
    ]
    return data


def with_cross_results(cur, base, *, teams=None):
    params = {"teams": teams} if teams else None
    where = " WHERE c.home IN %(teams)s OR c.away IN %(teams)s" if teams else ""
    cur.execute(CROSS_FIXTURES + where, params)
    keys = [d[0] for d in cur.description]
    rows = list(base)
    for row in cur.fetchall():
        x = dict(zip(keys, row, strict=True))
        x.update(end=x["start"] + timedelta(hours=3), early=x["kickoff"], round_id=None)
        rows.append(x)
    schedule_filter = " AND (h.team_id IN %(teams)s OR a.team_id IN %(teams)s)" if teams else ""
    cur.execute(
        f"""
        SELECT s.titan,s.kickoff,h.team_id,a.team_id
        FROM football_cross_schedule s
        LEFT JOIN football_team_source_links h ON h.source_name='titan007'
           AND h.id_system='league_team' AND h.source_team_id=s.home_source
        LEFT JOIN football_team_source_links a ON a.source_name='titan007'
           AND a.id_system='league_team' AND a.source_team_id=s.away_source
        WHERE NOT EXISTS (SELECT FROM football_fixture_source_links l
            WHERE l.source_name='titan007' AND l.id_system='matchId' AND l.source_match_id=s.titan)
        {schedule_filter}
    """,
        params,
    )
    for mid, start, home, away in cur.fetchall():
        rows.append(
            dict(
                titan=mid,
                fixture_id=None,
                home=home,
                away=away,
                start=start,
                end=start + timedelta(hours=3),
                timing_verified=True,
                hg=None,
                ag=None,
            )
        )
    return sorted(rows, key=lambda x: (x["start"], x["titan"]), reverse=True)


def overview(cur, match_id, before, *, form_only=False):
    rows = fixtures(cur, include_odds=not form_only)
    target = next((x for x in rows if x["official_id"] == match_id), None)

    if not target:
        return None
    history = with_cross_results(cur, rows)
    if form_only:
        return analyze(history, target, before, form_only=True)
    from scripts.detail_evidence import enrich

    result = analyze(history, target, before)
    enrich(cur, result, history, target)
    return result


if __name__ == "__main__":
    import psycopg2

    now = datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    with closing(
        psycopg2.connect(
            os.getenv("DATABASE_URL") or "dbname=fqp", options="-c default_transaction_read_only=on"
        )
    ) as conn:
        rows = fixtures(conn.cursor())
        history = with_cross_results(conn.cursor(), rows)
    assert len(rows) == len({x["fixture_id"] for x in rows})
    out = ROOT / "data/analysis"
    out.mkdir(exist_ok=True, parents=True)
    temp = out / f"english-{os.getpid()}.tmp"
    with temp.open("w") as stream:
        for row in rows:
            item = analyze(history, row, now)
            if item.get("verified") and item["markets"] is None:
                raise RuntimeError("Odds database unavailable")
            print(json.dumps(item, ensure_ascii=False), file=stream)
    temp.replace(out / "english.jsonl")
    print(len(rows), now)

"""Stage four queue, with database coverage independent of the page ledger."""

import json
from collections import Counter, defaultdict
from datetime import UTC, datetime

from apps.backend.src.services.english_progress import DATA
from scripts.english_fixture_history import FORM_FIXTURES
from scripts.sources.titan007.client import MAX_DAILY_REQUESTS

LABELS = {
    "stats": "技术统计",
    "lineups": "首发阵容",
    "appearances": "出场分钟",
    "injuries": "伤停记录",
    "events": "比赛事件",
}


def snapshot_details(conn, root=DATA / "analysis/stage4"):
    try:
        ids = set(json.loads((root / "queue.json").read_text()))
        logs = (root / "details-v2.jsonl").read_text().splitlines()
    except OSError, ValueError:
        return None
    if not ids:
        return None
    last = {}
    attempts = Counter()
    incomplete = False
    for line in logs:
        try:
            r = json.loads(line)
            key = r["key"]
            if key[1:] in ids:
                last[key] = r
                attempts[key] += 1
        except ValueError, KeyError, TypeError:
            incomplete = True
    try:
        usage = json.loads((root / "daily-usage.json").read_text())
        used = int(usage["requests"]) if usage["day"] == datetime.now(UTC).date().isoformat() else 0
    except ValueError, KeyError, OSError, TypeError:
        used = None
    with conn.cursor() as cur:
        cur.execute(
            f"""select f.titan,f.home_name,f.away_name,f.kickoff,f.source_competition_id,f.source_season,
  d.section,d.imported_at,d.payload->>'method',d.source_url
  from ({FORM_FIXTURES}) f left join football_match_details d on f.fixture_id=d.fixture_id
  where f.titan=any(%s) order by f.kickoff desc,f.titan""",
            (list(ids),),
        )
        rows = cur.fetchall()
        cur.execute("select to_regclass('football_reported_minutes')")
        complete_minutes = {}
        if cur.fetchone()[0]:
            cur.execute(
                f"""select f.titan,case when count(distinct split_part(m.provider_key,':',1))=1 then min(split_part(m.provider_key,':',1)) else 'mixed' end || '_reported' from ({FORM_FIXTURES}) f
            join football_match_details d on d.fixture_id=f.fixture_id and d.section='appearances'
            join football_reported_minutes m on m.fixture_id=f.fixture_id
            where f.titan=any(%s) and d.payload->>'method'='estimated_regulation_90'
            group by f.titan,f.fixture_id having count(distinct m.source_key)=max(jsonb_array_length(d.payload->'players'))""",
                (list(ids),),
            )
            complete_minutes = dict(cur.fetchall())
        partial = defaultdict(list)
        perf = None
        cur.execute(
            "select to_regclass('football_stat_evidence'),to_regclass('football_player_performance')"
        )
        stats_table, players_table = cur.fetchone()
        if stats_table:
            cur.execute(
                f"""select f.titan,s.metric,s.home,s.away from ({FORM_FIXTURES}) f
              join football_stat_evidence s using(fixture_id) where f.titan=any(%s)""",
                (list(ids),),
            )
            for mid, metric, h, a in cur.fetchall():
                partial[mid].append(f"{metric} {h} 比 {a}")
        if players_table:
            cur.execute(
                f"""select count(distinct f.titan) from ({FORM_FIXTURES}) f
            join football_player_performance p using(fixture_id) where f.titan=any(%s)""",
                (list(ids),),
            )
            perf = cur.fetchone()[0]
    sections = defaultdict(set)
    titles = {}
    counts = Counter(dict.fromkeys(LABELS, 0))
    latest = None
    methods = Counter()
    bulk = reported = reconstructed = espn = 0
    expected_bulk = {}
    for mid, h, a, dt, league, season, k, at, method, csv in rows:
        titles[mid] = f"{dt:%Y-%m-%d} {h} vs {a}"
        if league in ("36", "37", "英甲") and season[:4] in ("2024", "2025", "2026"):
            expected_bulk[mid] = {"stats"}
            if league == "36":
                expected_bulk[mid].update(("lineups", "appearances"))
        if k:
            sections[mid].add(k)
            latest = max(latest, at) if latest else at
            counts[k] += 1
            bulk += int(csv.startswith("https://www.football-data.co.uk/"))
            reconstructed += int(csv.endswith("#regulation-shots"))
            espn += int(k == "stats" and csv.startswith("https://site.api.espn.com/"))
            if k == "appearances":
                if mid in complete_minutes:
                    method = complete_minutes[mid]
                methods[method or "unknown"] += 1
            reported += int(
                method in ("fpl_reported", "tm_reported", "opta_reported", "mixed_reported")
            )
    gaps = [
        dict(
            mid=mid,
            title=titles[mid],
            errors=[LABELS[k] for k in LABELS if k in wanted - sections[mid]],
        )
        for mid, wanted in expected_bulk.items()
        if wanted - sections[mid]
    ]
    issues = []
    for mid in dict.fromkeys([*titles, *sorted(ids)]):
        errors = []
        if mid not in titles:
            errors.append("当前赛程未匹配")
        for kind, expected in [
            ("d", ["stats", "events", "lineups", "appearances"]),
            ("a", ["injuries"]),
        ]:
            key = kind + mid
            if key not in last:
                continue
            if "error" in last[key]:
                errors.append(
                    ("详情" if kind == "d" else "伤停")
                    + "页 "
                    + str(last[key]["error"])
                    + (" · 重试耗尽" if attempts[key] >= 3 else " · 待重试")
                )
            else:
                missing = [LABELS[k] for k in expected if k not in sections[mid]]
                if missing:
                    errors.append("未取得有效" + "、".join(missing))
        if errors:
            issues.append(dict(mid=mid, title=titles.get(mid, ""), errors=errors))
    try:
        update = json.loads((root / "bulk/last-update.json").read_bytes())
    except OSError, ValueError:
        update = None
    report = None
    try:
        job = json.loads((root / "bulk/reports.json").read_bytes())
        pending = [mid for mid in ids if not {"lineups", "appearances"} <= sections[mid]]
        problems = [
            dict(mid=mid, title=titles.get(mid, ""), reason=job["issues"][mid]["reason"])
            for mid in sorted(pending)
            if mid in job["issues"]
        ]
        report = dict(
            at=job["at"],
            status=job["status"],
            requests=job["requests"],
            pending=len(pending),
            issues=problems,
        )
    except FileNotFoundError:
        pass
    except OSError, ValueError, KeyError, TypeError:
        incomplete = True
    feeds = []
    try:
        records = json.loads((root / "bulk/feeds.json").read_bytes())
        for key, label in [("opta", "Opta"), ("tm", "Transfermarkt")]:
            if key not in records:
                continue
            entry = records[key]
            parts = [v for k, v in records.items() if k.startswith("scripts." + key + "_")]
            feeds.append(
                dict(
                    name=label,
                    at=entry["at"],
                    changed=entry.get("changed"),
                    error=entry.get("error"),
                    failed=sum(not r["ok"] for r in parts),
                    complete=len(parts) == (3 if key == "opta" else 2),
                )
            )
    except FileNotFoundError:
        pass
    except OSError, ValueError, TypeError, AttributeError, KeyError:
        incomplete = True
        feeds = []
    live = []
    for domain in ("injury", "lineup"):
        try:
            obs = json.loads((root / f"bulk/live-{domain}.json").read_bytes())
            live.append(
                dict(
                    source=obs["source"],
                    at=obs["at"],
                    status=obs["status"],
                    teams=obs.get("fpl", obs.get("espn", 0)),
                    window=obs.get("window", 0),
                )
            )
        except FileNotFoundError:
            pass
        except OSError, ValueError, TypeError, KeyError:
            incomplete = True
    return dict(
        live=live,
        performance=perf,
        statsPending=[
            dict(mid=mid, title=titles.get(mid, ""), partial=partial[mid])
            for mid in sorted(ids)
            if "stats" not in sections[mid]
        ],
        feeds=feeds,
        report=report,
        seasonUpdate=update,
        espn=espn,
        reconstructed=reconstructed,
        target=len(ids),
        counts=counts,
        latest=latest,
        bulk=bulk,
        reported=reported,
        minuteSources=dict(methods),
        pages=sum("error" not in r for r in last.values()),
        used=used,
        budget=MAX_DAILY_REQUESTS,
        issues=issues,
        gaps=gaps,
        incomplete=incomplete,
    )

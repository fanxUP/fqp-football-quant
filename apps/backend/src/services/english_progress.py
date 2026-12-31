"""Read the English odds job's atomic reports. Never import or open its worker DB."""

import csv
import os
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

DATA = Path(__file__).resolve().parents[4] / "data"
JOB = DATA / "backups/eng35/odds2315"
LOCAL = ZoneInfo("Asia/Shanghai")
PAGES = ("eu",) + tuple(p + c for p in ("handicap", "overunder") for c in ("", "8", "12", "1"))
MARKETS = {"europe": "欧赔", "asian": "让球", "overunder": "大小球"}
EXPECTED = {("europe", c) for c in "281 545 80 90 115 82 177 2 474".split()} | {
    (market, c) for market in ("asian", "overunder") for c in ("3", "8", "12", "1")
}


def published_groups(path):
    """Only inspect a stable main file. Never touch shared memory or take writer locks."""

    def version():
        for suffix in ("-wal", "-journal"):
            side = Path(str(path) + suffix)
            if side.exists() and side.stat().st_size:
                raise OSError("active database")
        return path.stat().st_mtime_ns, path.stat().st_ino

    try:
        before = version()
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            combinations = defaultdict(set)
            for mid, market, cid in db.execute(
                "SELECT match_id, odds_type, company_id FROM odds "
                "WHERE (odds_type='europe' AND source='1x2d') OR (odds_type IN ('asian','overunder') AND source='vip')"
            ):
                combinations[str(mid)].add((market, str(cid)))
            counts = {mid: len(keys & EXPECTED) for mid, keys in combinations.items()}
        return counts if before == version() else None
    except OSError, sqlite3.Error:
        return None


def published_ids(path):
    counts = published_groups(path)
    return None if counts is None else {mid for mid, n in counts.items() if n == len(EXPECTED)}


def reason(error):
    if "kickoff" in error:
        return "开赛时间缺失或冲突"
    if "KeyError" in error:
        return "缺少公司记录"
    if "brand" in error:
        return "公司标识异常"
    if "empty" in error:
        return "无有效记录"
    return "解析或核验失败"


def merge_reviews(rows, published, failures, seen, targets):
    reviews = defaultdict(list)
    for row in rows:
        mid = row["mid"]
        if mid in published and failures.get(mid) == ["开赛时间缺失或冲突"] and not seen.get(mid):
            reviews[mid].append(row)
    for mid, series in reviews.items():
        group, kickoff = targets[mid]
        if len(series) != 17 or {(r["market"], r["cid"]) for r in series} != EXPECTED:
            continue
        if any(
            r["issue"]
            or int(r["npre"]) <= 0
            or not r["last_at"]
            or r["last_at"] >= kickoff
            or r["season"] != group["season"]
            for r in series
        ):
            continue
        for row in series:
            group[row["market"]] += 1
            group["quotes"] += int(row["npre"])
            group["parsed"] += 1
        seen[mid] = EXPECTED.copy()
        failures[mid] = []


def read_job(root, groups, published):
    names = set(os.listdir(root / "raw"))
    targets = {}
    with (root / "games").open() as file:
        for mid, league, season, _, _, kickoff, *_ in csv.reader(file):
            if (
                mid in targets
                or not mid.isdigit()
                or datetime.fromisoformat(kickoff).isoformat(" ") != kickoff
            ):
                raise ValueError("invalid manifest")
            group = groups[int(league), season]
            targets[mid] = group, kickoff
            count = sum(mid + p in names for p in PAGES)
            group["target"] += 1
            group["pages"] += count
            group["downloaded"] += count == len(PAGES)
            if published is not None:
                n = published.get(mid, 0)
                group["published"] += n == len(EXPECTED)
                group["partial"] += 0 < n < len(EXPECTED)
                group["publishedGroups"] += n
    if len(targets) != 2315:
        raise ValueError("incomplete manifest")
    details, issues = root / "details.csv", root / "issues.csv"
    stamps = (details.stat(), issues.stat())
    failures = defaultdict(list)
    with issues.open(encoding="utf-8-sig") as file:
        for row in csv.DictReader(file):
            mid, err = row["mid"], row["error"]
            if "/" not in err.split(" ")[0]:
                failures[mid].append(reason(err))
    seen = defaultdict(set)
    with details.open(encoding="utf-8-sig") as file:
        for row in csv.DictReader(file):
            mid, market, cid = row["mid"], row["market"], row["cid"]
            key = market, cid
            if key not in EXPECTED or key in seen[mid]:
                raise ValueError("unexpected series")
            seen[mid].add(key)
            group = targets[mid][0]
            if (
                group["season"] != row["season"]
                or groups[int(row["league"]), row["season"]] is not group
            ):
                raise ValueError("series mismatch")
            if int(row["nraw"]) > 0:
                group["parsed"] += 1
            if row["issue"]:
                failures[mid].append(f"{MARKETS[market]} · 公司 {cid} · {reason(row['issue'])}")
            else:
                if int(row["npre"]) <= 0:
                    raise ValueError("empty series")
                group[market] += 1
                group["quotes"] += int(row["npre"])
    if (
        stamps != (details.stat(), issues.stat())
        or abs(stamps[0].st_mtime - stamps[1].st_mtime) > 5
    ):
        raise ValueError("checkpoint changing")
    # The original worker keeps its kickoff conflict. Only merge an independently
    # reviewed report after all 17 snapshots are present in the official store.
    review = root.parent / "review1249/details.csv"
    if published and review.is_file():
        with review.open(encoding="utf-8-sig") as file:
            merge_reviews(
                csv.DictReader(file),
                {m for m, n in published.items() if n == len(EXPECTED)},
                failures,
                seen,
                targets,
            )
    for mid in sorted(seen.keys() | failures.keys()):
        group, kickoff = targets[mid]
        if not all(mid + p in names for p in PAGES):
            raise ValueError("downloads and report disagree")
        group["checked"] += 1
        if seen[mid] == EXPECTED and not failures[mid]:
            group["passed"] += 1
        else:
            errors = failures[mid] or ["核验组合不齐"]
            if len(errors) > 1 and "解析或核验失败" in errors:
                errors = [e for e in errors if e != "解析或核验失败"]
            if published is not None:
                errors = [f"正式库 {published.get(mid, 0)}/{len(EXPECTED)} 组", *errors]
            group["issues"].append({"mid": mid, "kickoff": kickoff, "errors": errors})
    return datetime.fromtimestamp(stamps[0].st_mtime, UTC)


def snapshot(conn, root=JOB):
    from scripts.english_score_history import load_games

    now = datetime.now(UTC)
    groups = {}
    games = load_games(conn)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT source_match_id FROM football_history_odds_time_evidence WHERE batch_id=3"
        )
        evidence = {str(r[0]) for r in cur.fetchall()}
    published = published_groups(DATA / "sources/titan007/titan007.db")
    for game in games:
        key = game.league, game.season
        g = groups.setdefault(
            key,
            dict(
                league="英超" if game.league == 36 else "英冠",
                season=game.season,
                fixtures=0,
                scores=0,
                eligible=0,
                evidence=0,
                target=0,
                pages=0,
                downloaded=0,
                checked=0,
                passed=0,
                parsed=0,
                quotes=0,
                europe=0,
                asian=0,
                overunder=0,
                issues=[],
                partial=0 if published is not None else None,
                publishedGroups=0 if published is not None else None,
                published=0 if published is not None else None,
            ),
        )
        g["fixtures"] += 1
        g["scores"] += game.goals is not None
        g["eligible"] += game.goals is not None and not game.exclusion and game.release < now
        g["evidence"] += str(game.mid) in evidence
    try:
        updated = read_job(root, groups, published)
    except KeyError, OSError, ValueError, csv.Error, TypeError, AttributeError:
        return {
            "available": False,
            "groups": [
                {
                    k: g[k]
                    for k in ("league", "season", "fixtures", "scores", "eligible", "evidence")
                }
                for g in groups.values()
            ],
        }
    latest = (root / "raw").stat().st_mtime
    remaining = sum(g["target"] * len(PAGES) - g["pages"] for g in groups.values())
    try:
        eta = estimate_minutes(root, remaining, now.timestamp(), latest)
    except OSError, ValueError:
        eta = None
    return {
        "available": True,
        "groups": list(groups.values()),
        "auditAt": updated,
        "downloadAt": datetime.fromtimestamp(latest, UTC),
        "etaMinutes": eta,
        "stale": bool(remaining and now.timestamp() - latest > 300),
    }


def estimate_minutes(root, remaining, now, latest):
    if not remaining or now - latest >= 180:
        return None
    with (root / "fetch.log").open("rb") as log:
        log.seek(max(0, os.fstat(log.fileno()).st_size - 65536))
        times = [
            datetime.strptime(line[:19].decode(), "%Y-%m-%d %H:%M:%S")
            .replace(tzinfo=LOCAL)
            .timestamp()
            for line in log.readlines()[1:]
            if line[19:23] == b" ok " and line.endswith(b"\n")
        ]
    if len(times) > 30 and 0 <= now - times[-1] < 180 and times[-1] > times[0]:
        return round(remaining * (times[-1] - times[0]) / (len(times) - 1) / 60)
    return None

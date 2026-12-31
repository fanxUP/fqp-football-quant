"""Append-only decision evidence. Only the current wall clock can create live records."""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean
from tempfile import NamedTemporaryFile

from scripts.fixture_forecast import ZONE
from scripts.fixture_report import header, prob, render
from scripts.fixture_single import grade, process, run

ROOT: Path = Path(__file__).resolve().parents[1] / "data/analysis/stage5/paired/reports"
LABELS = {
    "early": "提前赛前",
    "assessment": "单关与价格复核",
    "quote": "首次赔率复核",
    "opening": "开售复核",
    "supplement": "赛前补充分析",
    "close": "临场首版（缺首发）",
    "lineup": "确认首发",
    "latest": "开球前15分钟内",
}


def now():
    return datetime.now(ZONE).replace(tzinfo=None)


def save(path, value, *, once=False, end=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as f:
        tmp = Path(f.name)
        try:
            json.dump(value, f, ensure_ascii=False, allow_nan=False)
            f.close()
            if end and now() >= end:
                raise ValueError("kickoff reached")
            if once:
                os.link(tmp, path)
            else:
                tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def read(path):
    return json.loads(path.read_text())


def select(data, old, at):
    left = datetime.fromisoformat(data["early"]["kickoff"]) - at
    if left <= timedelta() or "latest" not in data["comparison"]:
        return None
    if "lineup" in data and "lineup" not in old:
        return "lineup"
    if not old:
        return "early" if left > timedelta(minutes=90) else "close"
    if left <= timedelta(minutes=15) and "latest" not in old:
        return "latest"
    return None


def requested_stage(data, folder, at):
    old = {p.stem.removeprefix("stage-") for p in folder.glob("stage-*.json")}
    due = select(data, old, at)
    if due:
        return due
    if (
        "early" in old
        and "supplement" not in old
        and not read(folder / "stage-early.json")["row"].get("supplement")
        and "lineup" not in old
        and "latest" in data["comparison"]
        and datetime.fromisoformat(data["early"]["kickoff"]) - at > timedelta(minutes=90)
    ):
        return "supplement"
    return None


def enrich(db, root, data):
    import subprocess
    import sys
    from tempfile import mkdtemp

    fid = data["fixture_id"]
    folder = root / "live" / str(fid)
    if not (root / "requested" / str(fid)).is_file():
        return data
    stage = requested_stage(data, folder, now())
    if not stage or datetime.fromisoformat(data["early"]["kickoff"]) - now() < timedelta(
        seconds=60
    ):
        return data
    ctx = data["comparison"]["latest"]["context"]
    if not ctx.get("verified"):
        return data
    cache = root / "sources" / str(fid)
    cache.mkdir(parents=True, exist_ok=True)
    batch = Path(mkdtemp(dir=cache, prefix=stage + "-"))
    subprocess.run(
        [sys.executable, "-m", "scripts.fixture_refresh", str(batch.resolve())],
        input=json.dumps([data["early"], ctx.get("titan")]),
        text=True,
        timeout=45,
        check=True,
    )
    with db, db.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        fresh = run(cur, fid, None, now(), evidence=batch)
    if fresh["early"] != data["early"] or "latest" not in fresh["comparison"]:
        raise ValueError("fixture changed")
    row = fresh["comparison"]["latest"]
    row["supplement"] = dict(batch=batch.name, issues=read(batch / "issues.json"))
    if (
        stage == "supplement"
        and not any(batch.glob("*.js"))
        and not any(batch.glob("*.html"))
        and not (batch / "007esp.json").exists()
    ):
        raise ValueError("no evidence")
    return fresh


def changes(old, row):
    d = row["decision"]
    notes = []
    if old:
        if row.get("supplement"):
            notes.append("重新核对赔率、近期阵型和伤停消息，详见第5至9层")
        prev = old["decision"]
        notes.append("综合 " + prev["outcome"] + " → " + d["outcome"])
        for key, title in [("football", "模型"), ("market", "市场")]:
            if old[key] != row[key] or (
                key == "market" and old.get("market_source") != row.get("market_source")
            ):
                notes.append(title + " " + prob(old[key]) + " → " + prob(row[key]))
        if "late" in d and "late" not in prev:
            notes.append("确认双方首发，替代及冲突见第5层")
        if prev["purchase_reason"] != d["purchase_reason"]:
            notes.append("此前购买判断依据 " + prev["purchase_reason"])
    return notes + d["reasons"] + [d["purchase_reason"]]


def settle(data, rows, post):
    # Discard all retrospectively reconstructed grades.
    result = {
        k: v
        for k, v in data["review"].items()
        if k in ("status", "actual", "score", "half", "stats", "result_source")
    }
    for stage, row in rows.items():
        result[stage] = dict(
            grade(row, result["actual"]),
            decision_hit=row["decision"]["pick"] == result["actual"],
            purchase=row["decision"]["purchase"],
        )
    result["process"] = process(dict(data, live=True, comparison=rows, review=result), post)
    return result


def publish(identity, root, data, post=None, replay=False):
    fid = data["fixture_id"]
    folder = root / ("replay" if replay else "live") / str(fid)
    a = data["early"]
    end = datetime.fromisoformat(a["kickoff"])
    code, names = identity
    oid = data["comparison"]["early"]["context"].get("official_id")
    if replay:
        if data["review"]["status"] != "matched":
            raise ValueError("not finished")
        if (root / "live" / str(fid)).exists():
            raise ValueError("live record exists")
        if not (folder / "source.json").exists():
            save(folder / "source.json", data, once=True)
        data = read(folder / "source.json")
        pages = [dict(label="历史回放", markdown=render(data, code, names))]
    else:
        snapshots = sorted([read(f) for f in folder.glob("stage-*.json")], key=lambda x: x["saved"])
        # The independent form estimate can precede the paired forecasts.
        ranks = {
            "form5-poisson/v1": 0,
            "paired-01/early/v1": 1,
            "paired-01/early/lean1": 2,
            "paired-02/early/dyn2": 3,
        }
        if any(
            x["early"] != a
            and not (
                x["early"].get("version") in ranks
                and a.get("version") in ranks
                and ranks[x["early"]["version"]] < ranks[a["version"]]
                and all(x["early"][k] == a[k] for k in ("fixture_id", "home", "away", "kickoff"))
            )
            for x in snapshots
        ):
            raise ValueError("forecast conflict")
        rows = {x["stage"]: x["row"] for x in snapshots}
        stage = select(data, rows, now())
        if (
            not stage
            and snapshots
            and snapshots[-1].get("rules") == "5.7.8"
            and oid
            and "assessment" not in rows
            and "latest" in data["comparison"]
            and now() < end
        ):
            stage = "assessment"
        latest = data["comparison"].get("latest", {})
        if (
            not stage
            and snapshots
            and "opening" not in rows
            and now() < end
            and latest.get("context", {}).get("selling_spf")
            and not any(
                r["context"].get("selling_spf") or r["context"].get("actionable")
                for r in rows.values()
            )
        ):
            stage = "opening"
        if (
            not stage
            and snapshots
            and now() < end
            and "quote" not in rows
            and latest.get("market")
            and not any(r.get("market") for r in rows.values())
        ):
            stage = "quote"
        if not stage and latest.get("supplement"):
            stage = requested_stage(data, folder, now())
        if stage and data["review"]["status"] != "pending":
            raise ValueError("unexpected result before kickoff")
        if stage:
            row = data["comparison"]["latest"]
            item = dict(
                rules="5.8.4",
                stage=stage,
                saved=now().isoformat(),
                early=a,
                model=data["model"],
                lineup=data.get("lineup"),
                lineup_status=data["lineup_status"],
                row=row,
                changes=changes(next(reversed(rows.values()), None), row),
            )
            save(folder / f"stage-{stage}.json", item, once=True, end=end)
            snapshots.append(item)
            rows[stage] = row
        if not rows:
            return
        result = dict(status="pending")
        if data["review"]["status"] == "matched":
            path = folder / "review.json"
            if not path.exists():
                save(path, settle(data, rows, post), once=True)
            result = read(path)
            if result["score"] != data["review"]["score"]:
                raise ValueError("score conflict")
        pages = []
        timeline = {}
        for i, x in enumerate(snapshots):
            key = x["stage"]
            timeline[key] = x["row"]
            view = dict(
                fixture_id=fid,
                early=x["early"],
                live=True,
                model=x["model"],
                stage_models={s["stage"]: s["model"] for s in snapshots[: i + 1]},
                lineup_status=x["lineup_status"],
                comparison=timeline,
                labels={k: LABELS[k] for k in timeline},
                review=result if i == len(snapshots) - 1 else dict(status="pending"),
            )
            md = render(view, code, names)
            pages.append(
                dict(
                    label=LABELS[key],
                    markdown=md.replace(
                        "## 判断时间线",
                        "## 本次判断依据与变化\n\n" + "。".join(x["changes"]) + "\n\n## 判断时间线",
                    ),
                )
            )
        pages.reverse()
    value = dict(
        fixture_id=fid, official_id=oid, mode="历史回放" if replay else "真实存档", pages=pages
    )
    save(root / f"fixture-{fid}.json", value)
    if oid:
        save(root / f"official-{int(oid)}.json", value)


def evaluate(root):
    records = [read(f) for f in (root / "live").glob("*/review.json")]
    metrics = {}
    for key, label in LABELS.items():
        group = [r[key] for r in records if key in r]
        if not group:
            continue
        common = [x for x in group if "market" in x]
        metrics[label] = dict(
            comparable=dict(
                n=len(common),
                model_hits=sum(x["football"]["hit"] for x in common),
                decision_hits=sum(x["decision_hit"] for x in common),
                market_hits=sum(x["market"]["hit"] for x in common),
                model_brier=mean(x["football"]["brier"] for x in common) if common else None,
                market_brier=mean(x["market"]["brier"] for x in common) if common else None,
            ),
            purchase_hits=sum(x["purchase"] and x["decision_hit"] for x in group),
            n=len(group),
            model_hits=sum(x["football"]["hit"] for x in group),
            decision_hits=sum(x["decision_hit"] for x in group),
            brier=mean(x["football"]["brier"] for x in group),
            market_n=sum("market" in x for x in group),
            market_hits=sum(x["market"]["hit"] for x in group if "market" in x),
            purchases=sum(x["purchase"] for x in group),
        )
    pairs = [r for r in records if "early" in r and "lineup" in r]
    paired = dict(
        n=len(pairs),
        corrected=sum(
            not r["early"]["decision_hit"] and r["lineup"]["decision_hit"] for r in pairs
        ),
        lost=sum(r["early"]["decision_hit"] and not r["lineup"]["decision_hit"] for r in pairs),
        brier_delta=mean(
            r["lineup"]["football"]["brier"] - r["early"]["football"]["brier"] for r in pairs
        )
        if pairs
        else None,
    )
    return dict(matches=len(records), stages=metrics, paired=paired)


def fetch_post(folder, a):
    import httpx

    if not a.get("event"):
        return
    event = int(a["event"])
    path = folder / f"r{event}.json"
    if path.exists() or a["league"] not in ("eng.1", "eng.2", "eng.3", "eng.4"):
        return
    try:
        response = httpx.get(
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/{a['league']}/summary",
            params={"event": event},
            timeout=3,
        )
        response.raise_for_status()
        save(path, response.json(), once=True)
    except ValueError, httpx.HTTPError, OSError:
        pass  # The score can still be graded without events.


def cycle(db, root, ids, post=None, replay=False, fetch=False):
    errors = []
    if not replay:
        ids = set(ids) | {
            int(p.name)
            for p in (root / "live").glob("[0-9]*")
            if not (p / "review.json").exists() or not (root / f"fixture-{p.name}.json").exists()
        }
    for fid in sorted(ids):
        try:
            with db, db.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                data = run(cur, fid, None, now(), post=post)
                if data["review"]["status"] == "conflict":
                    raise ValueError("conflict")
                identity = header(cur, data)
            if fetch and not replay and data["review"]["status"] == "pending":
                try:
                    data = enrich(db, root, data)
                except Exception as exc:
                    errors.append([fid, "supplement", type(exc).__name__])
            if fetch and data["review"]["status"] == "matched":
                fetch_post(root / "post", data["early"])
            publish(identity, root, data, root / "post" if fetch else post, replay)
        except Exception as exc:
            errors.append([fid, type(exc).__name__])
    if not replay:
        save(
            root / "evaluation.json", dict(evaluate(root), errors=errors, updated=now().isoformat())
        )
    return errors

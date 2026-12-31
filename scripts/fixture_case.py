"""Small offline match dossiers. Run with python -m scripts.fixture_case."""

import json
import math
import os
import sys
from contextlib import closing
from datetime import datetime, timedelta
from statistics import mean

import psycopg2

from scripts.english_analysis import analyze, fixtures, with_cross_results
from scripts.fixture_context import loss
from scripts.fixture_cycle import index_before, live_inputs
from scripts.fixture_forecast import ZONE, forecast, history, review
from scripts.fixture_metrics import lean
from scripts.fixture_squad import load, predict

LABEL = {"3": "主胜", "1": "平局", "0": "客胜"}


def consensus(quotes, cutoff):
    prices = []
    for row in quotes or []:
        if row["market"] != "europe" or datetime.fromisoformat(row["until"]) >= cutoff:
            continue
        try:
            h, d, a = map(float, row["last"])
        except ValueError, TypeError:
            continue
        if all(math.isfinite(x) and x > 1 for x in (h, d, a)):
            inv = [1 / h, 1 / d, 1 / a]
            prices.append([x / sum(inv) for x in inv])
    if prices:
        return dict(zip(LABEL, map(mean, zip(*prices, strict=True)), strict=True))


def assessment(p, market):
    pick = max(p, key=p.get)
    reason = "缺少可用欧赔，保留足球判断"
    if market:
        other = max(market, key=market.get)
        reason = f"市场倾向{LABEL[other]}，与足球判断" + (
            "一致" if pick == other else "分歧，原因待查"
        )
    return dict(
        football=p, market=market, assessment=f"足球倾向{LABEL[pick]}（{p[pick]:.1%}）。{reason}。"
    )


def snapshot(t, rows, results, data, minutes):
    at = t["early"] - timedelta(minutes=minutes)
    context = analyze(rows, t, at)
    base = forecast(t, results, at)
    idx = index_before(results, at, t["fixture_id"])
    masked, _ = live_inputs(t, "early", [], {}, data)
    model = lean(base, predict(t, base, idx, masked))
    return dict(
        context=context,
        base=base,
        model=model,
        personnel="未确认首发和伤停",
        **assessment(model["probabilities"], consensus(context["markets"], at)),
    )


def grade(stage, actual):
    return {
        key: dict(
            hit=max(LABEL, key=p.get) == actual, brier=loss(p, actual), actual_probability=p[actual]
        )
        for key in ("football", "market")
        if (p := stage[key])
    }


def dossier(cur, t, rows, results, data, now):
    early, late = [snapshot(t, rows, results, data, n) for n in (1440, 15)]
    changes = (
        {k: late["market"][k] - early["market"][k] for k in LABEL}
        if late["market"] and early["market"]
        else None
    )
    case = dict(early=early, late=late, market_delta=changes)
    result = review(late["base"], results, now)
    case["review"] = result
    if result["status"] != "matched":
        return case
    actual = result["actual"]
    result.update(early=grade(early, actual), late=grade(late, actual))
    cur.execute(
        "select payload from football_match_details where fixture_id=%s and section='stats'",
        (t["fixture_id"],),
    )
    stats = cur.fetchone()
    result["stats"] = {k: stats[0].get(k) for k in ("射门", "射正", "角球")} if stats else None
    fid = t["fixture_id"]
    if all((fid, s) in data[0] for s in ("home", "away")):
        # Retrospective counterfactual only. Strip bench, absences and participation.
        sheets = dict(data[0])
        for s in ("home", "away"):
            xi = sheets[fid, s][0]
            sheets[fid, s] = (xi, set(xi))
        idx = index_before(results, datetime.fromisoformat(late["base"]["cutoff"]), fid)
        v3 = predict(t, late["base"], idx, (sheets, data[1], {}, *data[3:]))
        masked, _ = live_inputs(t, "early", [], {}, data)
        case["historical_xi_only_unscored"] = dict(
            v3_without=predict(t, late["base"], idx, masked)["probabilities"],
            v3_with=v3["probabilities"],
        )
    return case


def render(case):
    late = case["late"]
    x = late["context"]
    yield f"## {x['home_name']} vs {x['away_name']} · {x['fixture_id']}"
    for title, k in [("赛前24小时", "early"), ("临场15分钟", "late")]:
        stage = case[k]
        yield f"### {title} · {stage['context']['cutoff']}"
        for side, name in [("home", "主队"), ("away", "客队")]:
            r = stage["context"][side]["recent"]
            yield f"{name}近{r['n']}场 {r['wins']}胜{r['draws']}平{r['losses']}负，进{r['gf']}失{r['ga']}。"
        yield stage["assessment"] + stage["personnel"] + "。"
        for key, label in [("football", "Lean1"), ("market", "欧赔去水均值")]:
            if stage[key]:
                yield label + "　" + "　".join(f"{LABEL[c]} {stage[key][c]:.1%}" for c in LABEL)
    if case["market_delta"]:
        yield "市场概率变化（公司集合可能变化）　" + "　".join(
            f"{LABEL[c]} {v * 100:+.1f} 个百分点" for c, v in case["market_delta"].items()
        )
    yield "### 赛后核对"
    r = case["review"]
    if r["status"] != "matched":
        yield r["status"]
        return
    yield f"比分 {r['score'][0]}∶{r['score'][1]}。" + "　".join(
        label + ("命中" if r["late"][k]["hit"] else "未命中")
        for k, label in [("football", "临场足球"), ("market", "临场市场")]
        if k in r["late"]
    )
    for name, pair in (r["stats"] or {}).items():
        if isinstance(pair, dict):
            yield f"{name} {pair.get('home', '未知')}∶{pair.get('away', '未知')}"


def main():
    if sys.argv[1:] == ["--report"]:
        print(
            "# 单场分析样例 · 历史模拟（北京时间）\n\n按联赛、体彩关联及市场分歧选例，仅验流程。首发时间未核实，历史名单只做单独对照。"
        )
        for line in sys.stdin:
            print("\n" + "\n\n".join(render(json.loads(line))))
        return
    now = datetime.now(ZONE).replace(tzinfo=None)
    with closing(
        psycopg2.connect(
            os.getenv("DATABASE_URL") or "dbname=fqp", options="-c default_transaction_read_only=on"
        )
    ) as db:
        cur = db.cursor()
        targets = fixtures(cur)
        rows = with_cross_results(cur, targets)
        results = history(cur)
        data = load(cur)
        seen = set()
        for t in targets:
            if not t["timing_verified"] or t["fixture_id"] not in results or t["end"] >= now:
                continue
            key = (t["source_competition_id"], bool(t["official_id"]))
            if key in seen and "split" in seen:
                continue
            case = dossier(cur, t, rows, results, data, now)
            if (
                not case["early"]["market"]
                or not case["late"]["market"]
                or not case["review"].get("stats")
                or "historical_xi_only_unscored" not in case
            ):
                continue
            p = case["late"]
            if key in seen:
                if max(LABEL, key=p["football"].get) == max(LABEL, key=p["market"].get):
                    continue
                key = "split"
            seen.add(key)
            print(json.dumps(case, ensure_ascii=False, allow_nan=False))
            if len(seen) == 5:
                break
    if not seen:
        raise RuntimeError("no complete demonstration fixtures")


if __name__ == "__main__":
    main()

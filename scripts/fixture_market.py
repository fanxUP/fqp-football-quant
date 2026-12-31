"""Read-only market evidence. Shanghai times, reconstructed by quote time."""

from collections import defaultdict
from datetime import datetime

from scripts.fixture_case import LABEL, consensus
from scripts.sources.titan007.odds import (
    change_at,
    line_value,
    parse_1x2d,
    parse_vip_change,
    pregame_quotes,
    vip_company,
)


def load_market(folder, t):
    if not folder or not t or not t["timing_verified"]:
        return {}
    if not t.get("titan"):
        return {}
    mid = int(t["titan"])
    groups = defaultdict(list)

    def add(kind, rows, cid=None):
        for r in pregame_quotes(rows, t["kickoff"]):
            company = cid if cid is not None else r["company_id"]
            if kind == "europe" and (company == 1129 or min(r["home"], r["line"], r["away"]) <= 1):
                continue
            groups[kind, company].append(
                (change_at(r["change_time"], t["kickoff"]), [r["home"], r["line"], r["away"]])
            )

    path = folder / "europe.js"
    if path.exists():
        data = parse_1x2d(path.read_text())
        if str(data["meta"]["ScheduleID"]) != str(mid):
            raise ValueError("wrong European match")
        add("europe", data["history"])
    for page, kind in (("handicap", "asian"), ("overunder", "overunder")):
        for path in folder.glob(page + "-*.html"):
            cid = int(path.stem.split("-")[-1])
            html = path.read_text()
            vip_company(html, mid, cid, page)
            add(kind, [r for r in parse_vip_change(html) if r["status"] in ("早", "初", "即")], cid)
    return groups


def merge(ctx, groups):
    cutoff = datetime.fromisoformat(ctx["cutoff"]).replace(second=0, microsecond=0)
    index = {
        (q["market"], q["company"]): q
        for q in ctx.get("markets") or []
        if not (q["market"] == "europe" and str(q["company"]) == "1129")
    }
    for (kind, cid), history in groups.items():
        v = [x for x in history if x[0] < cutoff]
        if not v:
            continue
        key = kind, cid
        if key in index and datetime.fromisoformat(index[key]["until"]) > v[0][0]:
            continue
        index[key] = dict(
            market=kind,
            company=cid,
            source="球探变价记录重建",
            count=len(v),
            since=v[-1][0].isoformat(),
            until=v[0][0].isoformat(),
            first=v[-1][1],
            last=v[0][1],
            changes=sum(a[1] != b[1] for a, b in zip(v, v[1:], strict=False)),
        )
    if index or ctx.get("markets") is not None:
        ctx["markets"] = list(index.values())


def delta(a, b):
    return {k: round(100 * (a[k] - b[k]), 2) for k in LABEL}


def diagnose(ctx, prices, model):
    at = datetime.fromisoformat(ctx["cutoff"])
    rows = [q for q in ctx.get("markets") or [] if datetime.fromisoformat(q["until"]) < at]
    eu = [
        q
        for q in rows
        if q["market"] == "europe"
        and all(consensus([dict(q, last=q[s])], at) for s in ("first", "last"))
    ]
    report = dict(
        markets={},
        lines=[],
        warnings=[],
        limit="首笔为可见最早记录，各公司起点不同。价格热门不代表交易量，无法证明诱盘或消息因果。",
    )
    for name, first, last in (
        ("体彩", prices.get("first"), prices.get("last")),
        ("欧赔", consensus([dict(q, last=q["first"]) for q in eu], at), consensus(eu, at)),
    ):
        if not first or not last:
            continue
        leader = max(last, key=last.get)
        top = sorted(last.values(), reverse=True)
        gap = delta(model, last)
        move = delta(last, first)
        report["markets"][name] = dict(
            n=len(eu) if name == "欧赔" else 1,
            first=first,
            last=last,
            move_pp=move,
            model_minus_market_pp=gap,
            initial=LABEL[max(first, key=first.get)],
            favorite=LABEL[leader],
            lead_pp=round(100 * (top[0] - top[1]), 2),
        )
        if top[0] - top[1] < 0.03:
            report["warnings"].append(name + "前两项相差不足3个百分点，热门不稳")
        if max(model, key=model.get) != leader:
            report["warnings"].append(name + "首选与模型不同")
        for k in LABEL:
            if gap[k] >= 5:
                report["warnings"].append(
                    f"模型对{LABEL[k]}比{name}高{gap[k]}个百分点，复核高估风险"
                )
            if move[k] >= 3:
                report["warnings"].append(f"{name}{LABEL[k]}升温，检查追热风险")
    for q in rows:
        if q["market"] not in ("asian", "overunder"):
            continue
        a, b = [line_value(q[k][1]) for k in ("first", "last")]
        if a is None or b is None:
            continue
        asian = q["market"] == "asian"
        direction = (
            ("主让加深或受让减少" if asian else "升盘")
            if b > a
            else ("主让减少或受让加深" if asian else "降盘")
        )
        if a == b:
            water = q["last"][0] - q["first"][0]
            direction = ("主队" if asian else "大球") + (
                "降水" if water < 0 else "升水" if water > 0 else "水位不变"
            )
        report["lines"].append(dict(**q, direction=direction, first_line=a, last_line=b))
    report["official_handicap"] = [
        q
        for q in ctx.get("official", [])
        if q["market"] == "rqspf" and datetime.fromisoformat(q["until"]) < at
    ]
    report["missing"] = [
        key
        for key in ("体彩", "欧赔", "asian", "overunder")
        if key not in report["markets"] and not any(q["market"] == key for q in report["lines"])
    ]
    for q in report["lines"]:
        if q["market"] == "asian" and q["last_line"] == 0:
            report["warnings"].append("亚洲平手盘，不能仅凭热门反转推断一方明显占优")
    f = ctx.get("fundamentals", {})
    report["checks"] = dict(
        season=f.get("season_comparison"),
        prior=f.get("prior_comparison"),
        matchup=f.get("matchup", []),
    )
    for side in ("home", "away"):
        team = f.get(side, {})
        depth = team.get("depth") or {}
        report["checks"][side] = dict(
            peak_share=team.get("peak_share"),
            observed=depth.get("observed"),
            availability=[
                (r["name"], r["status"], r["starts"])
                for r in depth.get("risks", [])
                if r["starts"] >= 5
            ],
        )
        if (team.get("peak_share") or 0) >= 0.4:
            report["warnings"].append(
                ("主队" if side == "home" else "客队") + "近况进球集中于单场，警惕放大强势"
            )
    return report


def compare_versions(report, ref, store, stage):
    group = {
        key: row["probabilities"]
        for key, row in store.items()
        if f"/{stage}/" in key
        and row.get("cutoff") == ref["cutoff"]
        and row.get("fixture_id") == ref["fixture_id"]
        and row.get("kickoff") == ref["kickoff"]
    }
    report["reference"] = dict(
        cutoff=ref["cutoff"], stage=stage, rates=ref.get("rates"), versions=group
    )
    pick = max(ref["probabilities"], key=ref["probabilities"].get)
    for name, m in report["markets"].items():
        if len(group) > 1 and all(v[pick] - m["last"][pick] >= 0.05 for v in group.values()):
            report["warnings"].append(
                f"同批{len(group)}版本对{LABEL[pick]}均比{name}高至少5个百分点，检查共同假设"
            )
    for side in ("home", "away"):
        info = report["checks"][side]
        if info["observed"] and info["observed"] > ref["cutoff"]:
            report["warnings"].append(
                ("主队" if side == "home" else "客队") + "伤停快照晚于预测，仅用于复核"
            )

"""Qualitative sidecar. No result, human pick or future stage enters the decision."""

from scripts.fixture_case import LABEL


def profile(team, checks):
    shots = team.get("shots_for_against_on_target_for_against")
    n = team.get("coverage", 0)
    net = (shots[2] - shots[3]) / n if shots and n else None
    peak = max(team.get("samples", []), key=lambda x: x["goals"], default=None)
    risk = None
    if peak and (team.get("peak_share") or 0) >= 0.4:
        risk = dict(
            opponent=peak["opponent"],
            goals=peak["goals"],
            ppg=(peak.get("strength") or {}).get("ppg"),
            remaining=team["without_largest"],
        )
    availability = checks.get("availability", [])
    return dict(
        prior=team.get("prior"),
        season=team.get("season"),
        coverage=n,
        net_target=net,
        concentration=risk,
        tactics=team.get("tactics"),
        suspended=[p for p, s, _ in availability if s == "s"],
        doubtful=[p for p, s, _ in availability if s == "d"],
        observed=checks.get("observed"),
    )


def decide(ctx, market, probabilities, note=None):
    f = ctx.get("fundamentals") or {}
    checks = market["checks"]
    teams = {
        k: profile(f.get(side, {}), checks[side]) for k, side in (("3", "home"), ("0", "away"))
    }
    model = max(LABEL, key=probabilities.get)
    pick = model
    views = market["markets"]
    reasons = []
    scenarios = {"1": "双方限制对方射正，或领先后被追平，检查半场比分及换人后机会"}
    for k, other in (("3", "0"), ("0", "3")):
        a, b = teams[k], teams[other]
        title = LABEL[k]
        path = ["先取得射正优势并限制对方反击"]
        if a["season"] and b["season"]:
            if a["season"][0] > b["season"][0] and a["season"][2] < b["season"][2]:
                reasons.append(title + "有本季积分效率和防守支持")
                path.append("延续联赛防守优势")
                if (
                    model == other
                    and views
                    and all(v["favorite"] == title and v["lead_pp"] >= 3 for v in views.values())
                    and min(a["coverage"], b["coverage"]) >= 3
                    and a["net_target"] > b["net_target"]
                ):
                    pick = k
                    reasons.append("市场反向且赛季与近期净射正共同支持，调整首选")
            if a["season"][1] > b["season"][1]:
                reasons.append(title + "有联赛场均进球优势")
        if a["concentration"]:
            reasons.append(
                title + "需防单场高进球放大近期进攻表现"
                if a["concentration"]["goals"] >= 3
                else title + "近期进球集中，样本敏感"
            )
        if b["suspended"]:
            path.append("利用对方" + "/".join(b["suspended"]) + "停赛后的补位空档")
        if b["doubtful"]:
            path.append("如" + "/".join(b["doubtful"]) + "缺席，复核对手替补和协防")
        scenarios[k] = "，".join(path)
    for line in market["lines"]:
        if line["market"] == "asian" and line["last_line"] == 0:
            reasons.append("亚洲平手盘，双向胜负均需保留")
        if line["market"] == "overunder" and line["direction"] == "大球升水":
            scenarios["1"] += "。大球升水，检查高进球预期落空的可能"
    for name, v in views.items():
        for k, gap in v["model_minus_market_pp"].items():
            if abs(gap) >= 5:
                reasons.append(
                    f"模型{LABEL[k]}相对{name}{gap:+.2f}个百分点，需防"
                    + ("高估" if gap > 0 else "低估")
                )
        if v["lead_pp"] < 3:
            reasons.append(name + "领先不足3个百分点，价格变化不足以确认强势")
    if pick == model:
        reasons.append("保留模型方向，未满足反向市场与两项足球证据共同支持条件")
    quote = next(
        (q for q in ctx.get("official", []) if q["market"] == "spf" and q["until"] < ctx["cutoff"]),
        None,
    )
    sale = bool(quote and ctx.get("official_id") and "体彩" in views)
    threshold = None
    reason = "无可核对的体彩胜平负报价"
    if sale:
        threshold = 1 / float(quote["last"][list(LABEL).index(pick)])
        reason = (
            "综合首选与模型不同，缺少对应校准概率"
            if pick != model
            else (
                "模型概率未超过报价盈亏平衡点"
                if probabilities[pick] <= threshold
                else "模型表面优势未经独立校准，无法确认可购买价值"
            )
        )
    manual = note["probabilities"][pick] if note else None
    if (
        sale
        and model == pick
        and probabilities[pick] > threshold
        and manual is not None
        and manual <= threshold
    ):
        reason = "原人工判断未超过报价盈亏平衡点，模型优势缺乏交叉支持"
    candidate = bool(
        sale
        and model == pick
        and probabilities[pick] > threshold
        and (manual is None or manual > threshold)
    )
    if candidate:
        reason = "超过报价盈亏平衡点，仅供复核，未确认当前可售"
    purchase = False
    if candidate and ctx.get("short_history"):
        reason = "近况样本不足，仅列价格候选"
    elif candidate and ctx.get("single_spf") and ctx.get("actionable"):
        purchase = True
        reason = "单关在售，独立概率高于盈亏平衡点，仅模拟建议，概率未经校准"
    if sale and not ctx.get("single_spf"):
        restriction = "胜平负不支持单关" if ctx.get("single_spf") is False else "未确认单关资格"
        reason = ("" if candidate and not ctx.get("short_history") else reason + "，") + restriction
    return dict(
        single_eligible=bool(ctx.get("actionable") and ctx.get("single_spf")),
        single_spf=ctx.get("single_spf"),
        price_candidate=candidate,
        manual_pick_probability=manual,
        cutoff=ctx["cutoff"],
        model=model,
        pick=pick,
        outcome=LABEL[pick],
        profiles=teams,
        reasons=reasons,
        scenarios=scenarios,
        matchup=checks["matchup"],
        market_alerts=market["warnings"],
        purchase=purchase,
        purchase_reason=reason,
        spf_break_even=threshold,
        limit="定性判断，未校准。缺资料沿用原模型，不推断资金流或诱盘意图。报价不证明仍在售。",
    )

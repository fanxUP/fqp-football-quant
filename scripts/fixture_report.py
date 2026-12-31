"""Read-only Markdown projection of fixture_single, including unlisted fixtures."""

from datetime import datetime

OUTCOME = {"3": "主胜", "1": "平局", "0": "客胜"}
SIDE = {"home": "主队", "away": "客队"}
MARKET = {"asian": "亚洲让球", "overunder": "大小球"}
STAGE = {"early": "赛前原版", "judgment": "人工意见", "lineup": "确认首发版", "latest": "当前复核"}


def join(values, sep=" / "):
    return sep.join(map(str, values)) if values else "未知"


def prob(p):
    return join([f"{p[k]:.2%}" for k in OUTCOME]) if p else "缺报价"


def record(r):
    if not r or not r.get("n"):
        return "未知"
    return f"{r['n']}场{r['wins']}胜{r['draws']}平{r['losses']}负，进{r['gf']}失{r['ga']}"


def header(cur, data):
    a = data["early"]
    cur.execute("SELECT id,team_name_cn FROM teams WHERE id IN (%s,%s)", (a["home"], a["away"]))
    names = dict(cur.fetchall())
    oid = data["comparison"]["early"]["context"].get("official_id")
    code = ""
    if oid:
        cur.execute("SELECT official_match_code FROM official_matches WHERE id=%s", (oid,))
        row = cur.fetchone()
        if row:
            code = row[0] or ""
    return code, names


def squad(lines, late):
    for side, t in late["teams"].items():
        lines.append(f"- {SIDE[side]}首发　" + join([x["name"] for x in t["starters"]], "、"))
        for x in t["confirmed_over_alert"]:
            lines.append(f"  - {x['player']['name']} 已首发，撤销此前缺阵预警。")
        for x in t["same_unit"]:
            index = x.get("strength_delta")
            lines.append(
                f"  - 可能对位　{x['out']['name']} → {x['starter']['name']}，指数变化"
                + (f"{index:+.2f}" if index is not None else "未知")
            )
    lines.extend("- " + x for x in late["risks"])
    moves = late["market"]["changes_pp"]
    for name, v in moves.items():
        lines.append(f"- {name} 首发前后变化（百分点）" + join([f"{v[k]:+.2f}" for k in OUTCOME]))
    if not moves:
        lines.append("- 缺可比的首发前后概率，不能判断市场反应。")
    lines.append(late["limit"])


def recap(lines, r, labels=STAGE):
    lines.append("## 10　赛后复盘")
    if r["status"] != "matched":
        lines.append("尚无核验通过的赛果，暂不评分。")
        return
    lines.append(
        f"**全场 {join(r['score'], '比')} · {OUTCOME[r['actual']]}**　半场 {join(r.get('half'), '比')}"
    )
    p = r.get("process") or {}
    for key in labels:
        if key not in r:
            continue
        grade = r[key]
        f = grade["football"]
        lines.append(
            f"- {labels[key]}　原方向{'命中' if f['hit'] else '未中'}，实际结果概率 {f['actual_probability']:.2%}，Brier 分数 {f['brier']:.3f}（越低越好），{'综合回放' if labels is STAGE else '综合判断'}{'命中' if grade['decision_hit'] else '未中'}。"
        )
    for name, market in (
        (
            p.get("stages", {}).get(next(reversed(labels)))
            if labels is not STAGE
            else p.get("stages", {}).get("latest")
            or p.get("stages", {}).get("lineup")
            or p.get("stages", {}).get("early", {})
        )
        .get("markets", {})
        .items()
    ):
        move = market.get("actual_move_pp")
        change = f"{move:+.2f} 个百分点" if move is not None else "未知"
        lines.append(
            f"- {name}首选{OUTCOME[market['top']]}，实际赛果去水概率 {market['actual_probability']:.2%}，较初始变化 {change}。"
        )
    for k, v in {
        **(p.get("stats") or r.get("stats") or {}),
        "控球率（%）": p.get("possession"),
        "阵型": p.get("formations"),
    }.items():
        if v:
            lines.append(
                f"- {k}（主 / 客）　"
                + join([v.get(s) if v.get(s) is not None else "未知" for s in SIDE])
            )
    for e in p.get("events", []):
        kind = {
            "Goal": "进球",
            "Goal - Header": "头球进球",
            "Penalty - Scored": "点球进球",
            "Red Card": "红牌",
        }.get(e["kind"], e["kind"])
        lines.append(
            f"- {e['time']}　{SIDE.get(e['side'], '未知方')}{e.get('pattern') or kind}，比分 {join(e.get('score'), '比')}"
        )
    lines.append("**偏差与复查**　" + join(p.get("diagnosis"), "。"))
    lines.append(p.get("limit", "缺少过程资料，不推断原因。"))


def render(data, code="", names=None):
    if not data.get("early"):
        return f"# 比赛 {data['fixture_id']}\n\n缺已保存预测，无法还原原判断。\n"
    a = data["early"]
    comparisons = data["comparison"]
    order = sorted(comparisons, key=lambda k: comparisons[k]["context"]["cutoff"])
    b = (
        comparisons[order[-1]]
        if data.get("live")
        else comparisons[
            "latest"
            if "latest" in comparisons
            else "lineup"
            if "lineup" in comparisons
            else "early"
        ]
    )
    c = b["context"]
    d = b["decision"]
    m = b["market_analysis"]
    h, g = [c.get(s + "_name") or (names or {}).get(a[s]) or f"球队 {a[s]}" for s in SIDE]
    league = {"eng.1": "英超", "eng.2": "英冠", "eng.3": "英甲", "eng.4": "英乙"}.get(
        a.get("league"), a.get("league", "赛事待核")
    )
    replay = "latest" not in comparisons or data["review"]["status"] == "matched"
    mode = "历史回放" if replay else "赛前复核"
    live = data.get("live")
    if live:
        mode = "真实赛前存档"
    lines = [
        f"# {code} {h} vs {g}" if code else f"# {h} vs {g}",
        f"{league} · 北京时间 {a['kickoff'].replace('T', ' ')} · 比赛 {data['fixture_id']} · **{mode}**",
        f"**综合倾向 {d['outcome']}　｜　体彩{'模拟建议购买' if d['purchase'] else '不购买'}**　{d['purchase_reason']}。",
        "独立模型列仅引用开球前保存的版本。市场按截止时间重建，综合和购买列为"
        + (
            "赛后规则回放，不计入真实赛前成绩。"
            if replay
            else "本次赛前规则复核。当前复核沿用最近模型，不新增预测。"
        ),
        "## 判断时间线",
        "概率均按主胜 / 平局 / 客胜排列。时间为北京时间，方向按90分钟计算。",
        "|阶段|截止时间|原概率|原方向|体彩去水概率|综合|购买|",
        "|---|---|---|---|---|---|---|",
    ]
    if a.get("mode") == "simulation":
        lines[3] = "赛后按开球前已完赛记录回放，未保存真实独立赛前判断，不计实盘。"
        if data.get("baseline"):
            original = data["baseline"]
            lines[3] += (
                f" 真实市场基线 {original['at'][:19]} 胜平负 {prob(original['probabilities'])}。"
            )
    if live:
        lines[3] = (
            "仅展示当时保存的判断。原模型生成于 "
            + a["cutoff"][:19]
            + "，综合判断以各阶段截止时间为准。"
        )
    threshold = d.get("spf_break_even")
    probability = b.get("football", {}).get(d.get("pick"))
    value = "缺少可比报价或概率，暂不能判断价格优势"
    if threshold and probability is not None:
        gap = probability - threshold
        value = (
            f"{d['outcome']}模型概率 {probability:.2%}，盈亏平衡点 {threshold:.2%}，"
            f"相差 {gap * 100:+.2f} 个百分点，"
            + ("有账面优势，未校准" if gap > 0 else "未超过门槛")
        )
    eligibility = "单关资格未确认"
    if c.get("selling_spf") or c.get("actionable"):
        if d.get("single_spf") is not None:
            eligibility = "可单关" if d["single_spf"] else "不支持单关"
    else:
        eligibility += "，未确认在售"
    lines.insert(4, f"购买价值 · {value}。当时体彩资格 · {eligibility}。")
    lead = []
    for name, p in zip((h, g), (d["profiles"]["3"], d["profiles"]["0"]), strict=True):
        if p["season"] and p["net_target"] is not None:
            lead.append(f"{name}本季场均失{p['season'][2]}球，近期场均净射正{p['net_target']:+.1f}")
    if lead:
        lines.insert(3, "。".join(lead) + "。")
    for k in order:
        row = comparisons[k]
        q = row["decision"]
        p = row["football"] if live or k not in data else data[k]["probabilities"]
        lines.append(
            f"|{data.get('labels', STAGE)[k]} {'' if k == 'judgment' else data.get('stage_models', {}).get(k, data['model']).upper()}|{row['context']['cutoff'][:19].replace('T', ' ')}|{prob(p)}|{OUTCOME[max(OUTCOME, key=p.get)]}|{prob(row['prices'].get('last'))}|{q['outcome']}|{'是' if q['purchase'] else '否'}|"
        )
    if any(
        list(r["football"].values()).count(max(r["football"].values())) > 1
        for r in comparisons.values()
        if r.get("football")
    ):
        lines.append(
            "存在最高概率并列，首选与复盘按主胜、平局、客胜顺序取首项，并列项之间没有概率优势。"
        )
    minutes = (
        datetime.fromisoformat(a["kickoff"]) - datetime.fromisoformat(a["cutoff"])
    ).total_seconds() / 60
    lines.append(
        f"原版距开球约 {minutes:.0f} 分钟。"
        + ("原版已进入临场时段，无法代表提前一天预测。" if minutes <= 90 else "")
    )
    if a.get("official_id") and "samples" in a:
        lines.append(
            "近况基础版，沿用近五场泊松估计，双方各加两场1比1先验。缺首发、伤停及对手强度修正。"
        )
        for side, name in zip(SIDE, (h, g), strict=True):
            games = a["samples"][side]
            lines.append(
                f"- {name} 近{len(games)}场（本队进球在前） "
                + ("、".join(f"{x}比{y}" for _, x, y in games) or "无样本，仅先验")
            )
    note = data.get("judgment")
    if note:
        lines.append(
            f"人工记录（{note.get('source', '来源未知')}）　参考比分 "
            + join([join(x, "比") for x in note.get("scores", [])])
            + f"，信心{note.get('confidence', '未知')}。复查 "
            + join(note.get("checks"), "、")
        )
    lines += [
        "## 1　赛事环境",
        f"{league}，{h}主场。联赛成绩和跨赛事近况分开比较，杯赛对手强弱可能放大近况。",
    ]
    profiles = [d["profiles"][k] for k in ("3", "0")]
    teams = [c.get(s) or {} for s in SIDE]
    for key, title in [("prior", "2　长期实力"), ("season", "3　本赛季")]:
        lines += [
            "## " + title,
            "上赛季作为长期参照，单季样本有限。"
            if key == "prior"
            else "积分效率与攻防分开看，暂不推断赛季最终排名。",
        ]
        for name, t, p in zip((h, g), teams, profiles, strict=True):
            lines.append(f"- {name}　{record(t.get(key))}。场均积分 / 进球 / 失球　{join(p[key])}")
    lines.append("## 4　近期比赛质量")
    for name, t, p in zip((h, g), teams, profiles, strict=True):
        net = p["net_target"]
        lines.append(
            f"- {name}　{record(t.get('recent'))}。场均净射正 "
            + (f"{net:+.1f}（覆盖{p['coverage']}场）" if net is not None else "未知")
        )
        x = p["concentration"]
        if x:
            lines.append(
                f"  - 对{x['opponent']}一场进{x['goals']}球，其余合计{x['remaining']}球，留意大胜放大进攻表现。"
            )
    lines.append("## 5　阵容及伤停")
    for name, p in zip((h, g), profiles, strict=True):
        lines.append(f"- {name}　停赛提示 {join(p['suspended'])}，出场存疑 {join(p['doubtful'])}。")
    for side in SIDE:
        depth = (c.get("fundamentals") or {}).get(side, {}).get("depth") or {}
        resolved = ((d.get("late") or {}).get("teams", {}).get(side) or {}).get(
            "resolved_names", []
        )
        if depth:
            lines.append(
                f"- {c.get(side + '_name') or SIDE[side]} · FPL 消息（{depth['observed'][:16].replace('T', ' ')}），同位置人选可能已在首发，分钟仅表示使用经验。"
            )
        for risk in depth.get("risks", []):
            if risk["name"] in resolved:
                continue
            status = {"s": "停赛提示", "i": "伤病提示", "d": "出场存疑"}[risk["status"]]
            role = (
                "常用首发"
                if (risk.get("starts") or 0) * 2
                > ((c.get(side) or {}).get("season") or {}).get("n", 999)
                else "球员"
            )
            lines.append(
                f"  - {role} {risk['name']}（{risk['starts']}次首发，{risk['minutes']}分钟）{status}。{risk['news']}"
            )
            if role == "常用首发" and not resolved and not d.get("late"):
                impact = {
                    1: "出球与禁区保护",
                    2: "防线协防与回追",
                    3: "中场接应与丢球反抢",
                    4: "禁区跑位与前场压迫",
                }.get(risk["position"], "同位置衔接")
                lines.append(f"  - 若缺席，重点观察{impact}。")
            if (
                role == "常用首发"
                and not d.get("late")
                and not risk.get("observed_cover")
                and risk.get("options")
            ):
                q = next(
                    (
                        x
                        for x in risk["options"]
                        if x.get("starts") is not None and x["starts"] * 2 <= c[side]["season"]["n"]
                    ),
                    None,
                )
                if not q:
                    continue
                lines.append(
                    f"  - 同位置可用人选 {q['name']}（{q['minutes']}分钟），缺直接替换证据。"
                )
            for change in risk.get("observed_cover", []):
                player = change["option"]
                lines.append(
                    f"- 过往替换　{risk['name']}（{risk['minutes']}分钟）曾由{player['name']}（{player['minutes']}分钟）换下。两人赛季出场相差{abs(player['minutes'] - risk['minutes'])}分钟，不能直接换算为实力差。"
                )
    late = d.get("late")
    if late:
        squad(lines, late)
    else:
        lines.append(
            {
                "pending": "尚未确认完整首发，待核实替代人选及首发后报价。",
                "conflict": "首发记录冲突，沿用原版。",
            }.get(data["lineup_status"], "缺有效临场版，沿用原版。")
        )
    lines += [
        "## 6　教练与战术",
        f"{h}　{profiles[0]['tactics'] or '未知'}。{g}　{profiles[1]['tactics'] or '未知'}。阵型仅作线索，无法确认教练意图。",
        "## 7　双方对抗",
        "主队过往交锋　" + record(c.get("meetings")),
        join(d["matchup"], "。").replace("home", h).replace("away", g),
        "## 8　本场背景",
    ]
    for name, t in zip((h, g), teams, strict=True):
        lines.append(
            f"- {name}　同主客场表现 {record(t.get('venue'))}。距上场 "
            + (f"{t['intervalHours']} 小时" if t.get("intervalHours") is not None else "未知")
        )
    lines += ["休息间隔只提示赛程压力，个人疲劳需结合出场时间。", "## 9　赔率与综合判断"]
    lines.append("以下按本节可用的首末报价对比。各来源更新时间不同，变价记录无法证明当时已采集。")
    for q in c.get("official", []):
        if q["market"] in ("spf", "rqspf"):
            title = "胜平负" if q["market"] == "spf" else f"让球胜平负（主队 {q['company']}）"
            lines.append(
                f"- 体彩{title}　{join(q['first'])} → {join(q['last'])}（{q['until'][:16].replace('T', ' ')}）"
            )
    for name, v in m["markets"].items():
        lines.append(f"- {name}去水概率（{v['n']}家）　{prob(v['first'])} → {prob(v['last'])}")
    for q in m["lines"]:
        lines.append(
            f"- {MARKET.get(q['market'], q['market'])}（公司 {q['company']}）　{join(q['first'])} → {join(q['last'])}，{q['direction']}（{q['until'][:16].replace('T', ' ')}）"
        )
    if b.get("supplement"):
        info = b["supplement"]
        lines.append(
            "按需补抓 · 球探、ESPN、英超 FPL 缓存。"
            + (
                "未取得 " + join(list(info["issues"]))
                if info["issues"]
                else "各来源已读取，覆盖以实际匹配为准。"
            )
        )
    if m["missing"]:
        lines.append("缺少 " + join([MARKET.get(k, k) for k in m["missing"]]))
    lines += ["**判断依据**"] + ["- " + x for x in d["reasons"]]
    lines += ["**可能情景**"] + [f"- {OUTCOME[k]}　{x}" for k, x in d["scenarios"].items()]
    if d["spf_break_even"]:
        lines.append(f"体彩首选盈亏平衡概率 {d['spf_break_even']:.2%}。")
    lines.append(d["limit"])
    if note and note.get("purchase") is not None:
        lines.append("原人工购买意见　" + ("购买" if note["purchase"] else "不购买"))
    recap(lines, data["review"], data.get("labels", STAGE))
    if a.get("mode") == "simulation":
        lines = [
            line.replace("赛前原版", "赛后回放")
            for line in lines
            if not line.startswith("原版距开球")
        ]
    blocks = []
    for line in lines:
        if blocks and (
            line.startswith("|")
            and blocks[-1].startswith("|")
            or line.startswith(("- ", "  - "))
            and blocks[-1].startswith("- ")
        ):
            blocks[-1] += "\n" + line
        else:
            blocks.append(line)
    return "\n\n".join(blocks) + "\n"

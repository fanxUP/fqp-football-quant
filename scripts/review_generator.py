"""Compact factual summaries for archived reviews."""


def daily_summary(data: dict) -> str:
    return (
        f"{data['review_date']} 购入实票 {data['real_ticket_count']} 张，"
        f"投入 {data['actual_stake']:.2f} 元。"
        f"当日结算实票盈亏 {data['real_profit_loss']:+.2f} 元，"
        f"Agent 模拟票盈亏 {data['simulation_profit_loss']:+.2f} 元。"
    )


def monthly_summary(data: dict) -> str:
    score = data.get("model_calibration_score")
    calibration = "暂无" if score is None else f" {score:.3f}"
    return (
        f"实票结算盈亏 {data['profit_loss']:+.2f} 元，"
        f"最大回撤 {data['max_drawdown']:.2f} 元。模型校准分{calibration}。"
    )

"""回测引擎 — Walk-forward 验证、资金曲线、指标聚合。

核心能力：
  1. 从历史预测+赛果数据加载回测样本
  2. 10 维过滤器（时间、联赛、玩法、赔率区间、EV区间、模型、风险等级、资金池等）
  3. Walk-forward 窗口划分（训练/测试滚动）
  4. 投注模拟（固定注额 1 单位）
  5. 10 项指标计算（命中率、ROI、Brier、Log Loss、CLV、
     最大回撤、最长连亏、平均赔率、Sharpe、Profit Factor）
  6. 资金曲线生成
  7. 结果聚合与存储

使用方式：
  from scripts.backtest_engine import BacktestEngine
  engine = BacktestEngine(conn, config)
  result = engine.run()
"""

from __future__ import annotations

import json
import logging
import math
import os
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from scripts.closing_market import live_quote_sql
from scripts.market_metric_validation import (
    PROBABILITY_SUM_TOLERANCE,
    finite_number,
    probability_value,
)
from scripts.result_codes import (
    odds_option_sql,
    prediction_handicap_quote_join_sql,
    rqspf_result_sql,
    score_result_sql,
    total_goals_result_sql,
)

_LOG = logging.getLogger(__name__)

# Ensure project root on sys.path
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)


# —— 数据结构 ——

CURRENT_METHODOLOGY_VERSION = 6
MAX_BACKTEST_DAYS = 36500
MAX_BACKTEST_WINDOWS = 1000


@dataclass
class BacktestConfig:
    """回测配置 — 对应设计文档的 10 个维度。"""

    # 过滤器维度
    name: str = ""
    description: str = ""
    time_start: str | None = None  # ISO date, e.g. "2025-01-01"
    time_end: str | None = None  # ISO date
    league_ids: list[int] | None = None  # NULL = 全部联赛
    play_types: list[str] | None = None  # NULL = 全部玩法, e.g. ["spf"]
    odds_min: float | None = None  # 最低赔率
    odds_max: float | None = None  # 最高赔率
    ev_min: float | None = None  # 最低 EV
    ev_max: float | None = None  # 最高 EV
    model_ids: list[int] | None = None  # NULL = 全部活跃模型
    model_names: list[str] | None = None  # 按名称筛选
    risk_levels: list[str] | None = None  # e.g. ["low", "medium"]
    confidence_min: float | None = None  # 最低置信度
    vote_directions: list[str] | None = None  # e.g. ["strong_h", "weak_h"]

    # Walk-forward 配置
    walk_forward: bool = True
    train_window_days: int = 365  # 训练窗口长度（天）
    test_window_days: int = 90  # 测试窗口长度（天）
    step_days: int = 90  # 每次滚动的步长（天）

    # 投注模拟
    stake_per_bet: float = 1.0  # 每注固定金额
    min_model_prob: float = 0.35  # 最低模型概率阈值（低于此值不下注）
    signal_strength: str = "strong"  # "strong" | "weak" | "all" — 只下注此强度的信号

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        """One contract for API, CLI, replay and mutable legacy callers."""
        for key in ("train_window_days", "test_window_days", "step_days"):
            value = getattr(self, key)
            if type(value) is not int or not 1 <= value <= MAX_BACKTEST_DAYS:
                raise ValueError(f"{key} 必须是 1–{MAX_BACKTEST_DAYS} 的整数")
        if type(self.walk_forward) is not bool:
            raise ValueError("walk_forward 必须是布尔值")
        dates: dict[str, date] = {}
        for key in ("time_start", "time_end"):
            value = getattr(self, key)
            if value is None:
                continue
            try:
                parsed = date.fromisoformat(value)
                if parsed.isoformat() != value:
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} 必须是有效的 YYYY-MM-DD 日期") from exc
            dates[key] = parsed
        if len(dates) == 2:
            span = (dates["time_end"] - dates["time_start"]).days
            if not 0 <= span <= MAX_BACKTEST_DAYS:
                raise ValueError(f"time_start/time_end 必须有序且跨度不超过 {MAX_BACKTEST_DAYS} 天")
            if self.walk_forward:
                count = max(0, (span - self.train_window_days - 1) // self.step_days + 1)
                if count > MAX_BACKTEST_WINDOWS:
                    raise ValueError(f"回测窗口超过 {MAX_BACKTEST_WINDOWS}，请增大 step_days")
        for key in ("league_ids", "risk_levels"):
            value = getattr(self, key)
            if value is not None and (not isinstance(value, list) or value):
                raise ValueError(f"{key} 暂不支持非空筛选，不能静默使用全量数据")
        for key in ("model_names", "play_types", "vote_directions", "model_ids"):
            value = getattr(self, key)
            if value is None:
                continue
            if not isinstance(value, list) or len(value) > 100:
                raise ValueError(f"{key} 必须是最多 100 项的列表")
            if key == "model_ids":
                valid = all(type(item) is int and item > 0 for item in value)
            else:
                valid = all(
                    isinstance(item, str) and item.strip() and len(item) <= 200 for item in value
                )
            if not valid:
                raise ValueError(f"{key} 包含无效项")
        if self.signal_strength not in ("strong", "weak", "all"):
            raise ValueError("signal_strength 必须是 strong、weak 或 all")
        for key, lower, upper, inclusive in (
            ("stake_per_bet", 0, 1e9, False),
            ("min_model_prob", 0, 1, True),
            ("confidence_min", 0, 1, True),
            ("odds_min", 1, 1e6, False),
            ("odds_max", 1, 1e6, False),
            ("ev_min", -1, 1e6, True),
            ("ev_max", -1, 1e6, True),
        ):
            value = getattr(self, key)
            if value is None and key not in ("stake_per_bet", "min_model_prob"):
                continue
            number = None if isinstance(value, str) else finite_number(value)
            if (
                number is None
                or number > upper
                or (number < lower if inclusive else number <= lower)
            ):
                raise ValueError(f"{key} 必须是合法范围内的有限数值")
        for lower_field, upper_field in (
            ("odds_min", "odds_max"),
            ("ev_min", "ev_max"),
        ):
            if getattr(self, lower_field) is not None and getattr(self, upper_field) is not None:
                if getattr(self, lower_field) > getattr(self, upper_field):
                    raise ValueError(f"{lower_field} 不能大于 {upper_field}")
        for key in ("name", "description"):
            limit = 255 if key == "name" else 5000
            if not isinstance(getattr(self, key), str) or len(getattr(self, key)) > limit:
                raise ValueError(f"{key} 必须是最多 {limit} 字符的文本")

    def to_dict(self) -> dict:
        return {
            # v5 排除不完整/负比分、矛盾SPF及非法数值；缺市场概率不补0。
            # 继续按玩法匹配官方赛果，
            # 采用同版本/时刻的赛前最新组与预测时点赔率；稀疏组不补齐。
            # 版本由执行代码决定；旧配置重跑时自动升级，不能由请求覆盖。
            "methodology_version": CURRENT_METHODOLOGY_VERSION,
            "name": self.name,
            "description": self.description,
            "time_start": self.time_start,
            "time_end": self.time_end,
            "league_ids": self.league_ids,
            "play_types": self.play_types,
            "odds_min": self.odds_min,
            "odds_max": self.odds_max,
            "ev_min": self.ev_min,
            "ev_max": self.ev_max,
            "model_ids": self.model_ids,
            "model_names": self.model_names,
            "risk_levels": self.risk_levels,
            "confidence_min": self.confidence_min,
            "vote_directions": self.vote_directions,
            "walk_forward": self.walk_forward,
            "train_window_days": self.train_window_days,
            "test_window_days": self.test_window_days,
            "step_days": self.step_days,
            "stake_per_bet": self.stake_per_bet,
            "min_model_prob": self.min_model_prob,
            "signal_strength": self.signal_strength,
        }

    @classmethod
    def from_dict(cls, d: dict) -> BacktestConfig:
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class BetRecord:
    """单笔投注记录。"""

    match_id: int
    match_date: str
    model_name: str
    option_code: str  # "3" / "1" / "0"
    model_prob: float
    market_prob: float | None
    odds: float  # 赔率 (sp_value)
    stake: float
    actual_result: str  # "3" / "1" / "0"
    profit: float  # 盈亏 (正=赢, 负=输)
    ev: float
    confidence: float | None
    play_type: str = "spf"
    league_name: str | None = None


def _paired_scores(bets: list[BetRecord]) -> dict:
    matches = set()
    count = 0
    model = market = 0.0
    for bet in bets:
        prob = probability_value(bet.market_prob)
        if prob is None:
            continue
        hit = int(bet.option_code == bet.actual_result)
        model += (bet.model_prob - hit) ** 2
        market += (prob - hit) ** 2
        count += 1
        matches.add(bet.match_id)
    return {
        "count": count,
        "matches": len(matches),
        "model_brier": round(model / count, 6) if count else None,
        "market_brier": round(market / count, 6) if count else None,
    }


def _backtest_segments(bets: list[BetRecord]) -> dict:
    groups: dict[str, defaultdict[str, list[BetRecord]]] = {
        "league": defaultdict(list),
        "odds": defaultdict(list),
        "option": defaultdict(list),
    }
    for bet in bets:
        groups["league"][(bet.league_name or "").strip() or "联赛未知"].append(bet)
        band = "lt2" if bet.odds < 2 else "lt3" if bet.odds < 3 else "gte3"
        groups["odds"][band].append(bet)
        if bet.play_type == "spf":
            groups["option"][bet.option_code].append(bet)

    def summarize(dimension, key, records):
        summary = {
            "key": key,
            "n_bets": len(records),
            "n_matches": len({b.match_id for b in records}),
            "n_hits": sum(b.option_code == b.actual_result for b in records),
            "roi": round(sum(b.profit for b in records) / sum(b.stake for b in records), 6),
            **_paired_scores(records),
        }

        if dimension == "option":
            summary["outcomes"] = {
                code: sum(b.actual_result == code for b in records) for code in ("3", "1", "0")
            }
            summary["mean_probability"] = round(
                sum(b.model_prob for b in records) / len(records), 6
            )
        return summary

    return {
        dimension: [summarize(dimension, key, records) for key, records in buckets.items()]
        for dimension, buckets in groups.items()
        if buckets
    }


# —— 引擎核心 ——


def supports_market_comparison(cur: Any) -> bool:
    """Allow old databases to keep reading and writing results before migration 143."""
    cur.execute(
        """SELECT EXISTS (
            SELECT 1 FROM pg_attribute WHERE attrelid = 'backtest_run_results'::regclass
              AND attname = 'market_comparison' AND NOT attisdropped
        )"""
    )
    return cur.fetchone()[0]


class BacktestEngine:
    """回测引擎。

    使用方式：
        config = BacktestConfig(name="SPF回测", time_start="2025-01-01")
        engine = BacktestEngine(conn, config)
        result = engine.run()
        # result = {"windows": [...], "aggregate": {...}, "equity_curve": [...]}
    """

    def __init__(self, conn: Any, config: BacktestConfig):
        config.validate()
        self.conn = conn
        self.config = config

    # ------------------------------------------------------------------
    # 数据加载
    # ------------------------------------------------------------------

    def _build_query(self) -> tuple[str, list]:
        """构建回测数据查询 SQL。

        JOIN: model_predictions → model_versions → official_matches → official_results → official_odds_snapshots
        """
        self.config.validate()
        from scripts.model_evaluation_scope import (
            EVALUATION_PREDICTION_ROWS_CTES,
            SETTLED_SPF_RESULTS_CTE,
        )

        where = [
            "mp.prediction_rank = 1",
            "m.match_status = 'Settled'",
            "r.full_home_goals >= 0",
            "r.full_away_goals >= 0",
            "(mp.play_type <> 'spf' OR "
            "(spf.match_id IS NOT NULL AND mp.option_code IN ('3', '1', '0')))",
            "mp.model_probability > 0",
        ]
        params: list = []

        if self.config.time_start:
            where.append("m.business_date >= %s")
            params.append(self.config.time_start)
        if self.config.time_end:
            where.append("m.business_date <= %s")
            params.append(self.config.time_end)
        if self.config.play_types:
            placeholders = ",".join(["%s"] * len(self.config.play_types))
            where.append(f"mp.play_type IN ({placeholders})")
            params.extend(self.config.play_types)
        if self.config.model_names:
            placeholders = ",".join(["%s"] * len(self.config.model_names))
            where.append(f"mv.model_name IN ({placeholders})")
            params.extend(self.config.model_names)
        if self.config.model_ids:
            placeholders = ",".join(["%s"] * len(self.config.model_ids))
            where.append(f"mp.model_version_id IN ({placeholders})")
            params.extend(self.config.model_ids)
        if self.config.confidence_min is not None:
            where.append("mp.confidence_score >= %s")
            params.append(self.config.confidence_min)

        where_clause = " AND ".join(where)

        sql = f"""{EVALUATION_PREDICTION_ROWS_CTES}{SETTLED_SPF_RESULTS_CTE}
            , eligible_predictions AS (
                SELECT
                    source_mp.*,
                    source_mv.model_name AS canonical_model_name
                FROM evaluation_prediction_rows source_mp
                JOIN official_matches source_m ON source_m.id = source_mp.match_id
                JOIN model_versions source_mv ON source_mv.id = source_mp.model_version_id
                WHERE source_mp.predict_time < source_m.kickoff_time
                  AND source_mp.predict_time < source_m.sale_stop_time
                  AND source_mp.validation_status = 'valid'
                  AND (source_mp.play_type <> 'spf' OR source_mp.option_code IN ('3', '1', '0'))
                  AND COALESCE(
                      (source_mp.uncertainty_reason->>'model_independent')::boolean,
                      false
                  ) = true
            ), prediction_groups AS (
                -- Inspect every present option before numeric/confidence/EV
                -- filters can disguise a malformed full group as a sparse one.
                SELECT match_id, canonical_model_name, model_version_id, play_type, predict_time,
                       MAX(id) AS latest_prediction_id,
                       BOOL_AND(COALESCE(model_probability BETWEEN 0 AND 1, false))
                           AND CASE WHEN COUNT(*) = 3
                               THEN ABS(SUM(model_probability) - 1) <= {PROBABILITY_SUM_TOLERANCE}
                               ELSE SUM(model_probability) <= 1 + {PROBABILITY_SUM_TOLERANCE}
                           END AS model_group_valid,
                       BOOL_AND(COALESCE(market_probability BETWEEN 0 AND 1, false))
                           AND CASE WHEN COUNT(*) = 3
                               THEN ABS(SUM(market_probability) - 1) <= {PROBABILITY_SUM_TOLERANCE}
                               ELSE SUM(market_probability) <= 1 + {PROBABILITY_SUM_TOLERANCE}
                           END AS market_group_valid
                FROM eligible_predictions
                GROUP BY match_id, canonical_model_name, model_version_id, play_type, predict_time
            ), ranked_prediction_groups AS (
                -- Select the newest version/time as one unit. Never borrow
                -- older-version peers or fall back after rejecting its values.
                SELECT prediction_groups.*,
                       DENSE_RANK() OVER (
                           PARTITION BY match_id, canonical_model_name, play_type
                           ORDER BY predict_time DESC, latest_prediction_id DESC
                       ) AS prediction_rank
                FROM prediction_groups
            ), ranked_predictions AS (
                SELECT source_mp.*, groups.prediction_rank, groups.market_group_valid
                FROM eligible_predictions source_mp
                JOIN ranked_prediction_groups groups
                  ON groups.match_id = source_mp.match_id
                 AND groups.model_version_id = source_mp.model_version_id
                 AND groups.play_type = source_mp.play_type
                 AND groups.predict_time = source_mp.predict_time
                WHERE source_mp.play_type <> 'spf' OR groups.model_group_valid
            )
            SELECT
                mp.match_id,
                m.business_date AS match_date,
                m.league_name,
                mv.model_name,
                mp.play_type,
                mp.option_code,
                mp.model_probability,
                CASE WHEN mp.play_type = 'spf' AND NOT mp.market_group_valid THEN NULL
                     ELSE mp.market_probability END AS market_probability,
                mp.ev,
                mp.confidence_score,
                mp.predict_time,
                CASE
                    WHEN mp.play_type = 'spf' THEN spf.actual_result
                    WHEN mp.play_type = 'rqspf' THEN {
            rqspf_result_sql(
                "r.full_home_goals",
                "r.full_away_goals",
                "COALESCE(bound_rq.handicap, legacy_rq.handicap)",
            )
        }
                    WHEN mp.play_type IN ('zjq', 'total_goals')
                        THEN {total_goals_result_sql("r.total_goals_result")}
                    WHEN mp.play_type IN ('bf', 'score') THEN {score_result_sql("r.score_result")}
                    WHEN mp.play_type IN ('bqc', 'half_full')
                        THEN REPLACE(r.half_full_result, '-', '')
                END AS actual_result,
                -- RQSPF truth and price must use the same prediction-time quote.
                CASE WHEN mp.play_type = 'rqspf'
                     THEN COALESCE(bound_rq.sp_value, legacy_rq.sp_value, 0)
                     ELSE COALESCE((SELECT oos.sp_value
                     FROM official_odds_snapshots oos
                     WHERE oos.match_id = mp.match_id
                       AND oos.play_type = mp.play_type
                       AND oos.snapshot_time <= mp.predict_time
                       AND {live_quote_sql("oos", "mp")}
                       AND oos.option_code = {odds_option_sql("mp.play_type", "mp.option_code")}
                     ORDER BY oos.snapshot_time DESC, oos.id DESC
                     LIMIT 1), 0)
                END AS sp_value
            FROM ranked_predictions mp
            JOIN model_versions mv ON mv.id = mp.model_version_id
            JOIN official_matches m ON m.id = mp.match_id
            JOIN official_results r ON r.match_id = mp.match_id
            LEFT JOIN settled_spf_results spf ON spf.match_id = mp.match_id
            {prediction_handicap_quote_join_sql("mp", strict=True)}
            WHERE {where_clause}
              AND r.result_status IN ('final', 'confirmed')
              AND (mp.play_type <> 'rqspf' OR COALESCE(bound_rq.handicap, legacy_rq.handicap) IS NOT NULL)
            ORDER BY m.business_date ASC, mp.predict_time ASC
        """

        return sql, params

    def load_data(self) -> list[dict]:
        """加载回测数据，返回原始行列表。"""
        sql, params = self._build_query()
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            columns = [desc[0] for desc in cur.description]
            rows = [dict(zip(columns, row, strict=False)) for row in cur.fetchall()]
        return rows

    # ------------------------------------------------------------------
    # Walk-forward 窗口划分
    # ------------------------------------------------------------------

    def _build_windows(
        self,
        match_dates: list[date],
    ) -> list[dict]:
        """根据 match_dates 构建 walk-forward 窗口。

        如果没有足够的日期范围，回退到单窗口模式。
        """
        self.config.validate()
        if not match_dates:
            return []

        min_date = min(match_dates)
        max_date = max(match_dates)

        cfg = self.config
        if not cfg.walk_forward:
            return [
                {
                    "window_index": 0,
                    "train_start": None,
                    "train_end": None,
                    "test_start": min_date.isoformat(),
                    "test_end": max_date.isoformat(),
                }
            ]

        # Bound work before allocating windows. Ordinals avoid date.max overflow.
        last_start = max_date.toordinal() - cfg.train_window_days - 1
        count = max(0, (last_start - min_date.toordinal()) // cfg.step_days + 1)
        if count > MAX_BACKTEST_WINDOWS:
            raise ValueError(
                f"回测窗口超过 {MAX_BACKTEST_WINDOWS}，请增大 step_days 或缩小日期范围"
            )
        windows = []
        current = min_date
        idx = 0

        while current < max_date:
            train_start = current
            test_ordinal = current.toordinal() + cfg.train_window_days + 1
            if test_ordinal > max_date.toordinal():
                break
            train_end = date.fromordinal(test_ordinal - 1)
            test_start = date.fromordinal(test_ordinal)
            test_end = date.fromordinal(
                min(test_ordinal + cfg.test_window_days, max_date.toordinal())
            )

            windows.append(
                {
                    "window_index": idx,
                    "train_start": train_start.isoformat(),
                    "train_end": min(train_end, max_date).isoformat(),
                    "test_start": test_start.isoformat(),
                    "test_end": test_end.isoformat(),
                }
            )
            idx += 1
            next_ordinal = current.toordinal() + cfg.step_days
            if next_ordinal >= max_date.toordinal():
                break
            current = date.fromordinal(next_ordinal)

        # Fallback: single window if no windows generated
        if not windows:
            windows = [
                {
                    "window_index": 0,
                    "train_start": None,
                    "train_end": None,
                    "test_start": min_date.isoformat(),
                    "test_end": max_date.isoformat(),
                }
            ]

        return windows

    # ------------------------------------------------------------------
    # 投注模拟
    # ------------------------------------------------------------------

    def _should_bet(self, row: dict) -> bool:
        """判断是否对某条预测下注。"""
        cfg = self.config

        # 概率阈值
        mp = probability_value(row.get("model_probability"))
        if mp is None or mp <= 0 or mp < cfg.min_model_prob:
            return False

        # Explicit confidence filters must also hold for in-memory/replayed rows.
        # PostgreSQL NUMERIC NaN sorts above finite values and can pass SQL >=.
        if cfg.confidence_min is not None:
            confidence = probability_value(row.get("confidence_score"))
            if confidence is None or confidence < cfg.confidence_min:
                return False

        # 信号强度过滤
        if cfg.signal_strength != "all":
            direction = "strong" if mp > 0.40 else ("weak" if mp > 0.30 else "against")
            if direction != cfg.signal_strength:
                return False

        # 赔率过滤
        sp = finite_number(row.get("sp_value"))
        if sp is None or sp <= 1:
            return False
        if cfg.odds_min is not None and sp < cfg.odds_min:
            return False
        if cfg.odds_max is not None and sp > cfg.odds_max:
            return False

        # EV 过滤
        ev = finite_number(row.get("ev"))
        if ev is None:
            return False
        if cfg.ev_min is not None and ev < cfg.ev_min:
            return False
        if cfg.ev_max is not None and ev > cfg.ev_max:
            return False

        # 投票方向过滤
        if cfg.vote_directions:
            if mp > 0.40:
                direction_label = f"strong_{row['option_code']}"
            elif mp > 0.30:
                direction_label = f"weak_{row['option_code']}"
            else:
                direction_label = f"against_{row['option_code']}"
            if direction_label not in cfg.vote_directions:
                return False

        return True

    def _simulate_bets(
        self,
        rows: list[dict],
        test_start: str,
        test_end: str,
    ) -> list[BetRecord]:
        """在测试窗口内模拟投注。"""
        candidates: dict[tuple[int, str, str], list[dict]] = defaultdict(list)

        for row in rows:
            match_date = str(row["match_date"])[:10]
            if match_date < test_start or match_date > test_end:
                continue

            if not self._should_bet(row):
                continue

            if not row.get("actual_result"):
                continue

            key = (
                int(row["match_id"]),
                str(row["model_name"]),
                str(row.get("play_type") or "spf"),
            )
            candidates[key].append(row)

        bets: list[BetRecord] = []
        for candidate_rows in candidates.values():
            row = max(
                candidate_rows,
                key=lambda item: (
                    float(item.get("ev", 0)),
                    float(item.get("model_probability", 0)),
                ),
            )
            match_date = str(row["match_date"])[:10]

            sp = float(row.get("sp_value", 0))
            if sp <= 0:
                continue

            actual = row["actual_result"]
            opt = row["option_code"]
            stake = self.config.stake_per_bet

            # 计算盈亏
            if opt == actual:
                profit = stake * (sp - 1.0)
            else:
                profit = -stake

            bets.append(
                BetRecord(
                    match_id=row["match_id"],
                    match_date=match_date,
                    league_name=row.get("league_name"),
                    model_name=row["model_name"],
                    option_code=opt,
                    model_prob=float(row["model_probability"]),
                    market_prob=probability_value(row.get("market_probability")),
                    odds=sp,
                    stake=stake,
                    actual_result=actual,
                    profit=profit,
                    ev=float(row.get("ev", 0)),
                    confidence=finite_number(row.get("confidence_score")),
                    play_type=str(row.get("play_type") or "spf"),
                )
            )

        return bets

    # ------------------------------------------------------------------
    # 指标计算
    # ------------------------------------------------------------------

    @staticmethod
    def compute_metrics(
        bets: list[BetRecord],
    ) -> dict[str, Any]:
        """从投注列表计算所有指标。"""
        n = len(bets)
        if n == 0:
            return {
                "n_bets": 0,
                "n_wins": 0,
                "hit_rate": None,
                "roi": None,
                "total_profit": 0.0,
                "avg_odds": None,
                "brier_score": None,
                "log_loss": None,
                "clv": None,
                "probability_edge": None,
                "odds_clv": None,
                "clv_semantics": "probability_edge_legacy_alias",
                "max_drawdown": 0.0,
                "max_drawdown_pct": 0.0,
                "longest_losing_streak": 0,
                "sharpe_ratio": None,
                "profit_factor": None,
                "equity_curve": [],
            }

        n_wins = sum(1 for b in bets if b.profit > 0)
        hit_rate = n_wins / n
        total_profit = sum(b.profit for b in bets)
        roi = total_profit / (n * bets[0].stake) if n > 0 else None
        avg_odds = sum(b.odds for b in bets) / n

        # Brier Score: average over all bets
        brier_total = 0.0
        log_loss_total = 0.0
        probability_edge_total = 0.0
        complete_market = True
        for b in bets:
            # Brier: (p - o)^2 where o=1 if correct
            o = 1.0 if b.option_code == b.actual_result else 0.0
            brier_total += (b.model_prob - o) ** 2
            # Log loss
            eps = 1e-15
            p_clamped = max(eps, min(1.0 - eps, b.model_prob))
            if o > 0:
                log_loss_total -= math.log(p_clamped)
            else:
                log_loss_total -= math.log(1.0 - p_clamped)
            # Probability edge at prediction time; closing odds are not available.
            market_probability = probability_value(b.market_prob)
            if market_probability is None:
                complete_market = False
            else:
                probability_edge_total += b.model_prob - market_probability

        brier_score = brier_total / n
        log_loss = log_loss_total / n
        # Do not turn missing market evidence into zero or silently change
        # the aggregate denominator. Profit and quality remain independent.
        probability_edge = probability_edge_total / n if complete_market else None

        # 资金曲线 + 最大回撤 + 最长连亏
        equity_curve: list[dict] = []
        initial_bankroll = 100.0
        bankroll = initial_bankroll
        peak = initial_bankroll
        max_drawdown = 0.0
        max_drawdown_pct = 0.0
        current_losing_streak = 0
        longest_losing_streak = 0
        daily_profits: dict[str, float] = defaultdict(float)

        for b in bets:
            bankroll += b.profit
            daily_profits[b.match_date] += b.profit
            if bankroll > peak:
                peak = bankroll
            drawdown = peak - bankroll
            drawdown_pct = (drawdown / peak * 100.0) if peak > 0 else 0.0
            if drawdown > max_drawdown:
                max_drawdown = drawdown
            if drawdown_pct > max_drawdown_pct:
                max_drawdown_pct = drawdown_pct

            if b.profit < 0:
                current_losing_streak += 1
                if current_losing_streak > longest_losing_streak:
                    longest_losing_streak = current_losing_streak
            else:
                current_losing_streak = 0

            equity_curve.append(
                {
                    "date": b.match_date,
                    "bankroll": round(bankroll, 4),
                    "drawdown_pct": round(drawdown_pct, 2),
                }
            )

        # Sharpe ratio uses daily returns against a fixed starting bankroll.
        daily_returns = [profit / initial_bankroll for profit in daily_profits.values()]
        sharpe = None
        if len(daily_returns) > 1:
            mean_ret = sum(daily_returns) / len(daily_returns)
            if mean_ret != 0:
                var = sum((r - mean_ret) ** 2 for r in daily_returns) / len(daily_returns)
                std_ret = math.sqrt(var)
                if std_ret > 0:
                    sharpe = (mean_ret / std_ret) * math.sqrt(252)  # annualized

        # Profit factor
        gross_profit = sum(b.profit for b in bets if b.profit > 0)
        gross_loss = abs(sum(b.profit for b in bets if b.profit < 0))
        profit_factor = (
            gross_profit / gross_loss
            if gross_loss > 0
            else (None if gross_loss == 0 else float("inf"))
        )

        return {
            "n_bets": n,
            "n_wins": n_wins,
            "hit_rate": round(hit_rate, 4),
            "roi": round(roi, 4) if roi is not None else None,
            "total_profit": round(total_profit, 4),
            "avg_odds": round(avg_odds, 4),
            "market_comparison": _paired_scores(bets),
            "brier_score": round(brier_score, 4),
            "log_loss": round(log_loss, 4),
            "clv": round(probability_edge, 4) if probability_edge is not None else None,
            "probability_edge": round(probability_edge, 4)
            if probability_edge is not None
            else None,
            "odds_clv": None,
            "clv_semantics": "probability_edge_legacy_alias",
            "max_drawdown": round(max_drawdown, 4),
            "max_drawdown_pct": round(max_drawdown_pct, 2),
            "longest_losing_streak": longest_losing_streak,
            "sharpe_ratio": round(sharpe, 4) if sharpe is not None else None,
            "profit_factor": round(profit_factor, 4) if profit_factor is not None else None,
            "equity_curve": equity_curve,
        }

    # ------------------------------------------------------------------
    # 主运行流程
    # ------------------------------------------------------------------

    def run(self) -> dict[str, Any]:
        """按滚动窗口评估留存预测。窗口场次只统计，并不重新拟合模型。"""
        # 1. 加载数据
        rows = self.load_data()
        if not rows:
            return {
                "status": "no_data",
                "config": self.config.to_dict(),
                "windows": [],
                "aggregate": {},
            }

        matches_by_date: dict[str, set[int]] = defaultdict(set)
        for row in rows:
            if row.get("match_date"):
                matches_by_date[str(row["match_date"])[:10]].add(row["match_id"])

        def match_count(start: str, end: str) -> int:
            return len(
                {mid for day, ids in matches_by_date.items() if start <= day <= end for mid in ids}
            )

        windows_cfg = self._build_windows(sorted(map(date.fromisoformat, matches_by_date)))

        # 3. 逐窗口模拟
        window_results: list[dict] = []
        all_bets_by_key: dict[tuple[int, str, str, str], BetRecord] = {}

        for wcfg in windows_cfg:
            bets = self._simulate_bets(rows, wcfg["test_start"], wcfg["test_end"])
            for bet in bets:
                all_bets_by_key[
                    (
                        bet.match_id,
                        bet.model_name,
                        bet.play_type,
                        bet.match_date,
                    )
                ] = bet

            # 按模型分组计算指标
            model_bets: dict[str, list[BetRecord]] = defaultdict(list)
            for b in bets:
                model_bets[b.model_name].append(b)

            model_metrics = {}
            for mname, mbets in model_bets.items():
                model_metrics[mname] = self.compute_metrics(mbets)

            start, end = wcfg.get("train_start") or "", wcfg.get("train_end") or ""
            window_results.append(
                {
                    "window_index": wcfg["window_index"],
                    "train_start": start,
                    "train_end": end,
                    "test_start": wcfg["test_start"],
                    "test_end": wcfg["test_end"],
                    "n_train_matches": match_count(start, end) if start else 0,
                    "n_test_matches": match_count(wcfg["test_start"], wcfg["test_end"]),
                    "n_bets": len(bets),
                    "model_metrics": model_metrics,
                }
            )

        # 4. 聚合所有窗口
        all_bets = list(all_bets_by_key.values())
        all_model_bets: dict[str, list[BetRecord]] = defaultdict(list)
        for b in all_bets:
            all_model_bets[b.model_name].append(b)

        aggregate = {}
        for mname, mbets in all_model_bets.items():
            aggregate[mname] = self.compute_metrics(mbets)
            aggregate[mname]["market_comparison"]["segments"] = _backtest_segments(mbets)

        # 全局资金曲线（跨窗口）
        global_equity = self._build_global_equity(all_bets)

        return {
            "status": "ok",
            "config": self.config.to_dict(),
            "windows": window_results,
            "aggregate": aggregate,
            "equity_curve": global_equity,
            "total_bets": len(all_bets),
            "total_windows": len(window_results),
        }

    def _build_global_equity(self, bets: list[BetRecord]) -> list[dict]:
        """构建全局资金曲线（所有窗口合并）。"""
        if not bets:
            return []

        curve: list[dict] = []
        bankroll = 0.0
        peak = 0.0

        for b in sorted(bets, key=lambda x: x.match_date):
            bankroll += b.profit
            if bankroll > peak:
                peak = bankroll
            drawdown_pct = ((peak - bankroll) / peak * 100.0) if peak > 0 else 0.0
            curve.append(
                {
                    "date": b.match_date,
                    "bankroll": round(bankroll, 4),
                    "drawdown_pct": round(drawdown_pct, 2),
                }
            )

        return curve

    # ------------------------------------------------------------------
    # 结果存储
    # ------------------------------------------------------------------

    def store_results(
        self,
        run_id: int,
        result: dict[str, Any],
    ) -> int:
        """将回测结果写入 backtest_run_* 表。"""
        stored = 0

        with self.conn.cursor() as cur:
            has_comparison = supports_market_comparison(cur)
            # Store windows
            for w in result.get("windows", []):
                cur.execute(
                    """INSERT INTO backtest_run_windows
                       (run_id, window_index, train_start_date, train_end_date,
                        test_start_date, test_end_date, n_train_matches,
                        n_test_matches, n_bets)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        run_id,
                        w["window_index"],
                        w["train_start"] or None,
                        w["train_end"] or None,
                        w["test_start"],
                        w["test_end"],
                        w["n_train_matches"],
                        w["n_test_matches"],
                        w["n_bets"],
                    ),
                )

                # Store per-model per-window metrics
                for model_name, metrics in w.get("model_metrics", {}).items():
                    self._insert_metrics_row(
                        cur,
                        run_id,
                        w["window_index"],
                        model_name,
                        metrics,
                    )
                    stored += 1

            # Store aggregate metrics
            for model_name, metrics in result.get("aggregate", {}).items():
                self._insert_metrics_row(
                    cur,
                    run_id,
                    None,
                    model_name,
                    metrics,
                    save_comparison=has_comparison,
                )
                stored += 1

            # Update run status
            cur.execute(
                """UPDATE backtest_runs
                   SET status = 'completed', finished_at = NOW()
                   WHERE id = %s AND status = 'running'""",
                (run_id,),
            )
            if cur.rowcount != 1:
                raise RuntimeError("backtest run is no longer running")

        self.conn.commit()
        return stored

    @staticmethod
    def _insert_metrics_row(
        cur: Any,
        run_id: int,
        window_index: int | None,
        model_name: str,
        metrics: dict,
        *,
        save_comparison: bool = False,
    ) -> None:
        """插入单行 metrics。"""
        column = ", market_comparison" if save_comparison else ""
        placeholder = ", %s" if save_comparison else ""
        comparison = metrics.get("market_comparison")
        extra = (json.dumps(comparison) if comparison else None,) if save_comparison else ()
        cur.execute(
            f"""INSERT INTO backtest_run_results
               (run_id, window_index, model_name,
                n_bets, n_wins, hit_rate, roi, total_profit, avg_odds,
                brier_score, log_loss, clv,
                max_drawdown, max_drawdown_pct, longest_losing_streak,
                sharpe_ratio, profit_factor, equity_curve{column})
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                       %s, %s, %s, %s, %s, %s{placeholder})""",
            (
                run_id,
                window_index,
                model_name,
                metrics.get("n_bets", 0),
                metrics.get("n_wins", 0),
                metrics.get("hit_rate"),
                round(float(metrics.get("roi") or 0), 4),
                round(float(metrics.get("total_profit", 0)), 2),
                round(float(metrics.get("avg_odds") or 0), 2),
                round(float(metrics.get("brier_score") or 0), 4),
                round(float(metrics.get("log_loss") or 0), 4),
                round(float(metrics.get("clv") or 0), 4),
                round(float(metrics.get("max_drawdown", 0)), 2),
                min(999.9999, round(float(metrics.get("max_drawdown_pct", 0)), 4)),
                metrics.get("longest_losing_streak", 0),
                round(float(metrics.get("sharpe_ratio") or 0), 4),
                round(float(metrics.get("profit_factor") or 0), 4),
                json.dumps(metrics.get("equity_curve", []), ensure_ascii=False),
                *extra,
            ),
        )


# —— 快速运行入口（不依赖 DB 连接） ——


def _record_backtest_failure(conn: Any, run_id: int, error: Exception) -> bool:
    """Discard aborted/partial result writes; never overwrite a committed success."""
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE backtest_runs
               SET status = 'failed', error_message = %s, finished_at = clock_timestamp()
               WHERE id = %s AND status = 'running' RETURNING id""",
            (str(error)[:1000], run_id),
        )
        changed = cur.fetchone() is not None
    conn.commit()
    return changed


def run_backtest_from_config(
    conn: Any,
    config: BacktestConfig,
    store: bool = True,
    *,
    ai_job_run_id: int | None = None,
) -> dict[str, Any]:
    """便捷函数：创建回测 run → 执行 → 存储。

    Args:
        conn: DB 连接
        config: 回测配置
        store: 是否写入 DB

    Returns:
        回测结果 dict
    """
    config.validate()  # Reject invalid mutable configurations before any business write.
    # 创建 run 记录
    run_id = None
    if store:
        with conn.cursor() as cur:
            values = (
                config.name or f"backtest_{datetime.now().isoformat(timespec='seconds')}",
                config.description or "",
                json.dumps(config.to_dict(), ensure_ascii=False),
            )
            if ai_job_run_id is None:
                # Isolated research/legacy callers retain their unlinked schema
                # contract. Scheduler/manual API always pass an explicit owner.
                cur.execute(
                    """INSERT INTO backtest_runs (name, description, config, status, started_at)
                       VALUES (%s, %s, %s, 'running', NOW()) RETURNING id""",
                    values,
                )
            else:
                from scripts.backtest_job_execution import EXECUTION_PROTOCOL

                cur.execute(
                    """INSERT INTO backtest_runs
                         (name, description, config, status, started_at, ai_job_run_id)
                       SELECT %s, %s, %s, 'running', NOW(), id FROM ai_job_runs
                       WHERE id=%s AND job_code='backtest' AND status='running'
                         AND input_snapshot_refs->>'execution_protocol'=%s RETURNING id""",
                    (*values, ai_job_run_id, EXECUTION_PROTOCOL),
                )
            row = cur.fetchone()
            if not row:
                raise RuntimeError("backtest run could not be created for its audit owner")
            run_id = row[0]
        conn.commit()

    # 执行回测。计算异常也必须收口运行状态，避免永久停在 running。
    engine = BacktestEngine(conn, config)
    try:
        result = engine.run()
    except Exception as e:
        if store and run_id:
            try:
                _record_backtest_failure(conn, run_id, e)
            except Exception:
                _LOG.exception("Failed to persist backtest computation failure")
        raise

    # 存储结果
    if store and run_id:
        result["run_id"] = run_id
        try:
            engine.store_results(run_id, result)
        except Exception as e:
            try:
                changed = _record_backtest_failure(conn, run_id, e)
            except Exception as cleanup_error:
                _LOG.exception("Failed to reconcile backtest result storage")
                raise e from cleanup_error
            if not changed:
                # COMMIT may have succeeded despite a lost acknowledgement.
                # Let the owner read the durable completed fact; do not claim a
                # storage failure or reclassify the already committed output.
                raise
            result["status"] = "store_failed"
            result["store_error"] = str(e)

    return result

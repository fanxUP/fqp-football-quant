"""Run one explicitly selected offline task in a low-priority process."""

import argparse
import os
from importlib import import_module

from scripts.incremental import maintenance_slot

# Retain the original audit owner and lazy imports. Never offer a batch default.
TASKS = {
    "mle_train_models": ("scripts.mle_trainer", "MLE模型训练", "model_agent"),
    "compute_evaluation_metrics": (
        "scripts.evaluation_metrics",
        "模型评估指标计算",
        "review_agent",
    ),
    "train_probability_calibration": (
        "scripts.jobs.train_probability_calibration",
        "概率校准影子评估",
        "model_agent",
    ),
    "train_feature_explanation": (
        "scripts.jobs.train_feature_explanation",
        "特征解释模型训练",
        "model_agent",
    ),
    "validate_evidence_chain": ("scripts.jobs.validate_evidence_chain", "证据链校验", "qa_agent"),
    "audit_data_contamination": (
        "scripts.jobs.audit_data_contamination",
        "数据污染审计",
        "ops_agent",
    ),
    "snapshot_runtime": ("scripts.local.snapshot_runtime", "运行时环境快照", "ops_agent"),
    "run_backtest": ("scripts.jobs.run_backtest", "全量回测执行", "backtest_agent"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=TASKS)
    code = parser.parse_args().task
    with maintenance_slot() as available:
        if not available:
            raise SystemExit("预测或维护任务运行中，本次未启动")
        os.nice(10)
        for key in (
            "OPENBLAS_NUM_THREADS",
            "OMP_NUM_THREADS",
            "MKL_NUM_THREADS",
            "VECLIB_MAXIMUM_THREADS",
        ):
            os.environ[key] = "1"
        from scripts.jobs.run_scheduler import _audited_job

        module, name, owner = TASKS[code]
        result = _audited_job(
            code, name, owner, import_module(module).run, schedule_type="manual"
        )()
        if isinstance(result, dict) and result.get("status") in {"failed", "error", "partial"}:
            raise SystemExit(f"{code} failed")
        print(code, result.get("status") if isinstance(result, dict) else "completed")


if __name__ == "__main__":
    main()

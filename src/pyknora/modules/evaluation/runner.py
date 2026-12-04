"""评测运行入口（占位）。

不调用任何模型、不访问数据库：占位阶段只回一份「未实现」的报告，真实指标在后续评测轮补齐。
"""

from __future__ import annotations

import uuid

from pyknora.modules.evaluation.schemas import EvalRunReport, EvalSet


def run_evaluation(eval_set: EvalSet) -> EvalRunReport:
    """对一份评测集跑一次评测（占位）。"""
    return EvalRunReport(
        run_id=uuid.uuid4(),
        eval_set_name=eval_set.name,
        total_cases=len(eval_set.cases),
    )

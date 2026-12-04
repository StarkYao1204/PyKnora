"""命令行入口：校验评测集文件。

    uv run python -m pyknora.modules.evaluation --set eval/rag_eval_set.json

占位阶段只做结构与约束校验，不调用模型。
"""

from __future__ import annotations

import argparse
import sys

from pyknora.modules.evaluation.loader import EvalSetError, load_eval_set
from pyknora.modules.evaluation.runner import run_evaluation


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pyknora.evaluation", description="评测工具（占位）")
    parser.add_argument("--set", dest="eval_set", required=True, help="评测集 JSON 文件路径")
    args = parser.parse_args(argv)
    try:
        eval_set = load_eval_set(args.eval_set)
    except EvalSetError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    behaviors: dict[str, int] = {}
    for case in eval_set.cases:
        behaviors[case.expected_behavior] = behaviors.get(case.expected_behavior, 0) + 1
    report = run_evaluation(eval_set)
    print(
        f"评测集「{eval_set.name}」校验通过：{report.total_cases} 题，"
        + "，".join(f"{name} {count}" for name, count in sorted(behaviors.items()))
        + f"。运行状态：{report.status}（{report.message}）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

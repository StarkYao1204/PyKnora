"""评测集加载：从 JSON 文件读入并校验。"""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError

from pyknora.modules.evaluation.schemas import EvalSet


class EvalSetError(ValueError):
    """评测集文件不存在或内容不合法；消息可直接展示给使用者。"""


def load_eval_set(path: str | Path) -> EvalSet:
    """读取并校验评测集。

    Args:
        path: JSON 文件路径，顶层形如 ``{"name": ..., "cases": [...]}``。

    Returns:
        校验通过的评测集。

    Raises:
        EvalSetError: 文件不存在、不是合法 JSON，或字段不满足约束。
    """
    file = Path(path)
    try:
        text = file.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise EvalSetError(f"评测集文件不存在：{file}") from exc
    except UnicodeDecodeError as exc:
        raise EvalSetError(f"评测集文件不是合法 UTF-8 编码：{file}") from exc
    try:
        return EvalSet.model_validate_json(text)
    except ValidationError as exc:
        # pydantic 的错误文本逐条列出字段与原因，直接带上，便于使用者定位。
        raise EvalSetError(f"评测集内容不合法：{exc}") from exc

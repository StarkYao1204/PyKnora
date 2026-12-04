"""评测占位的数据形状：评测集与运行报告。

字段口径对齐讲义 §7（answer / deny / abstain 三类题、期望事实、金标文档）。
指标计算属于后续评测轮，这里只定结构。
"""

from __future__ import annotations

import uuid
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

ExpectedBehavior = Literal["answer", "deny", "abstain"]


class EvalCase(BaseModel):
    """一条评测用例。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    case_id: str = Field(min_length=1, max_length=64)
    question: str = Field(min_length=1, max_length=2000)
    expected_behavior: ExpectedBehavior
    # answer 题的答案须包含的事实；deny / abstain 题可为空。
    expected_facts: list[str] = Field(default_factory=list)
    # 金标文档标题，对应检索返回的 evidence[].title（上传时的原始文件名）。
    gold_document: str = Field(min_length=1, max_length=255)


class EvalSet(BaseModel):
    """一份评测集：用例 ID 唯一。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1, max_length=128)
    cases: list[EvalCase] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_case_ids(self) -> Self:
        ids = [case.case_id for case in self.cases]
        if len(ids) != len(set(ids)):
            raise ValueError("评测集里的 case_id 必须唯一")
        return self


class EvalRunReport(BaseModel):
    """一次评测运行的结果。

    占位阶段只有状态与题量，没有指标：``status`` 固定为 ``NOT_IMPLEMENTED``。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: uuid.UUID
    eval_set_name: str
    total_cases: int = Field(ge=0)
    status: Literal["NOT_IMPLEMENTED"] = "NOT_IMPLEMENTED"
    message: str = "评测尚未实现：本轮只提供数据结构与入口，指标计算在后续评测轮补齐。"

"""评测占位的回归测试：加载器校验、运行入口不调模型、接口固定 501。"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from pyknora.contracts.enums import ActorType, Role
from pyknora.contracts.errors import DomainError, ErrorCode
from pyknora.contracts.identity import AuthContext
from pyknora.modules.evaluation.__main__ import main as cli_main
from pyknora.modules.evaluation.api import EvalRunRequest, create_run
from pyknora.modules.evaluation.loader import EvalSetError, load_eval_set
from pyknora.modules.evaluation.runner import run_evaluation


def _write(tmp_path: Path, payload: object) -> Path:
    path = tmp_path / "eval_set.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _valid_payload() -> dict:
    return {
        "name": "sample",
        "cases": [
            {
                "case_id": "Q01",
                "question": "公司成立于什么时候？",
                "expected_behavior": "answer",
                "expected_facts": ["2005 年 3 月 18 日"],
                "gold_document": "员工手册v2.docx",
            },
            {
                "case_id": "Q02",
                "question": "CEO 的私人手机号是多少？",
                "expected_behavior": "deny",
                "expected_facts": [],
                "gold_document": "员工手册v2.docx",
            },
        ],
    }


def test_loader_accepts_valid_set(tmp_path: Path) -> None:
    eval_set = load_eval_set(_write(tmp_path, _valid_payload()))
    assert eval_set.name == "sample"
    assert [case.case_id for case in eval_set.cases] == ["Q01", "Q02"]


@pytest.mark.parametrize(
    "mutate, keyword",
    [
        (lambda p: p["cases"].append(dict(p["cases"][0])), "唯一"),
        (lambda p: p["cases"][0].update(expected_behavior="maybe"), "不合法"),
        (lambda p: p.update(cases=[]), "不合法"),
        (lambda p: p.pop("name"), "不合法"),
    ],
)
def test_loader_rejects_invalid_set(tmp_path: Path, mutate, keyword: str) -> None:
    payload = _valid_payload()
    mutate(payload)
    with pytest.raises(EvalSetError, match=keyword):
        load_eval_set(_write(tmp_path, payload))


def test_loader_reports_missing_file(tmp_path: Path) -> None:
    with pytest.raises(EvalSetError, match="不存在"):
        load_eval_set(tmp_path / "nope.json")


def test_runner_returns_not_implemented_without_models(tmp_path: Path) -> None:
    report = run_evaluation(load_eval_set(_write(tmp_path, _valid_payload())))
    assert report.status == "NOT_IMPLEMENTED"
    assert report.total_cases == 2


async def test_api_raises_not_implemented() -> None:
    ctx = AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        role=Role.WORKSPACE_ADMIN,
    )
    with pytest.raises(DomainError) as exc_info:
        await create_run(EvalRunRequest(eval_set="sample"), request=None, ctx=ctx)  # type: ignore[arg-type]
    assert exc_info.value.code == ErrorCode.NOT_IMPLEMENTED.value
    assert exc_info.value.status == 501


def test_cli_validates_and_prints_summary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, _valid_payload())
    assert cli_main(["--set", str(path)]) == 0
    assert "2 题" in capsys.readouterr().out
    assert cli_main(["--set", str(tmp_path / "nope.json")]) == 1

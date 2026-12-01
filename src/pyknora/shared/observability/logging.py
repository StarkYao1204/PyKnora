"""request_id/run_id 字段化日志。

用 structlog 结构化输出；日志字段限定为请求、运行、租户、任务、阶段、结果
及安全原因（00 §4），凭据与正文走 redaction 处理器。
"""

from __future__ import annotations

import logging
import sys

import structlog

from pyknora.shared.observability.redaction import redact_record


def configure_logging(*, level: int = logging.INFO) -> None:
    """装配 structlog：字段化 + 脱敏 + JSON 输出。"""
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=level)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            redact_record,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)

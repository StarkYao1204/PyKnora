"""本地 OCR：RapidOCR 引擎（进程内单例），供扫描件与图片识别。

为什么单例：RapidOCR 初始化要加载检测 / 识别模型，每页重建代价极高；Worker 是
常驻进程，初始化一次后复用。识别本身是 CPU 密集的同步调用，放进线程执行，
并用进程级互斥锁串行化引擎访问（避免并发任务同时调用同一引擎）。

质量信号：
- 有效字符数由解析链判断（是否够进入索引）；
- 平均置信度在这里计算，``min_confidence > 0`` 且低于阈值时返回空串，
  让解析链降级到多模态；``0`` 表示不启用（只按有效字符数判断）。
"""

from __future__ import annotations

import asyncio
import logging
import threading
from statistics import mean
from typing import Any

from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import RecognitionUnavailable

logger = logging.getLogger(__name__)

# 离线替身 / 测试用：不加载模型，返回确定性文本。
_MOCK_TEXT = "OCR识别正文：本页为扫描件，包含差旅住宿报销标准与费用上限说明。"

_ENGINE: Any = None
_ENGINE_LOCK = threading.Lock()


def _load_engine() -> Any:
    """懒加载 RapidOCR；依赖缺失时转成中文可读异常。"""
    global _ENGINE
    if _ENGINE is None:
        try:
            from rapidocr import RapidOCR
        except ImportError as exc:
            raise RecognitionUnavailable(
                "未安装 rapidocr：请执行 uv sync（rapidocr>=3 已在 pyproject.toml 中声明）"
            ) from exc
        _ENGINE = RapidOCR()
    return _ENGINE


class RapidOcrPort:
    """``OcrPort`` 的本地实现：RapidOCR 单例 + 置信度信号。"""

    def __init__(
        self,
        *,
        backend: str = "rapidocr",
        min_confidence: float = 0.0,
        engine: Any | None = None,
    ) -> None:
        self._backend = backend
        self._min_confidence = min_confidence
        self._engine = engine

    async def recognize(self, ctx: AuthContext, image: bytes) -> str:
        del ctx
        if self._backend == "disabled":
            raise RecognitionUnavailable("OCR 已禁用（OCR_BACKEND=disabled）")
        if self._backend == "mock":
            return _MOCK_TEXT
        try:
            output = await asyncio.to_thread(self._run, image)
        except RecognitionUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - 引擎异常统一转成可读原因
            raise RecognitionUnavailable(
                f"RapidOCR 识别失败（{type(exc).__name__}: {exc}）"
            ) from exc

        lines = [str(text) for text in (getattr(output, "txts", None) or [])]
        scores = [float(score) for score in (getattr(output, "scores", None) or [])]
        text = "\n".join(lines).strip()
        average = mean(scores) if scores else None
        if average is not None:
            logger.debug(
                "rapidocr_result",
                extra={"lines": len(lines), "average_score": round(average, 4)},
            )
        if self._min_confidence > 0 and average is not None and average < self._min_confidence:
            logger.info(
                "rapidocr_low_confidence",
                extra={"average_score": round(average, 4), "threshold": self._min_confidence},
            )
            return ""
        return text

    def _run(self, image: bytes) -> Any:
        engine = self._engine if self._engine is not None else _load_engine()
        # 引擎为进程级共享对象：串行调用，避免并发任务互相踩状态。
        with _ENGINE_LOCK:
            return engine(image)


__all__ = ["RapidOcrPort"]

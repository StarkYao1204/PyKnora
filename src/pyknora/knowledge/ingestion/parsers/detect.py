"""扩展名 / 文本类型检测（本期仅 TXT / MD）。

精简方案 P0 只做 TXT 与 MD 的文本解析；PDF / DOCX / HTML 解析与 OCR 不在本期。
对不支持的类型抛 `UnsupportedFileTypeError`，由上层映射为 415 `UNSUPPORTED_FILE_TYPE`。

状态：dataclass 先行（可运行）。
"""

from __future__ import annotations

from enum import Enum


class TextKind(str, Enum):
    """本期支持的文本类型。"""

    TXT = "TXT"
    MD = "MD"


class UnsupportedFileTypeError(Exception):
    """不支持的文件类型（对应 415 UNSUPPORTED_FILE_TYPE）。"""

    def __init__(self, filename: str) -> None:
        super().__init__(f"unsupported file type: {filename}")
        self.filename = filename


_SUPPORTED = {
    ".txt": TextKind.TXT,
    ".md": TextKind.MD,
    ".markdown": TextKind.MD,
}


def detect_kind(filename: str) -> TextKind:
    """按扩展名识别文本类型。

    - .txt -> TXT
    - .md / .markdown -> MD
    - 其他 -> 抛 UnsupportedFileTypeError
    """
    lowered = filename.lower()
    for ext, kind in _SUPPORTED.items():
        if lowered.endswith(ext):
            return kind
    raise UnsupportedFileTypeError(filename)

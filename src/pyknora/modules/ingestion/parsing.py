"""多格式解析：PDF / DOCX / HTML / TXT / MD → ``ParsedContent``（含页级锚点）。

为什么靠文件头而不是后缀：``DocumentParser.parse`` 的契约签名只有
``(ctx, raw, source_type)``，拿不到文件名；要在不改契约、不改其他模块 Fake 的
前提下支持多格式，只能对内容本身做嗅探。判定顺序是「越独特越先判」：
PDF 魔数 → DOCX 压缩包成员 → HTML 标签特征 → 其余按 UTF-8 文本。

单文件上限由构造参数注入（装配层传 ``settings.max_upload_bytes``），不在本模块
硬编码 —— 否则 `.env` 改了大小限制，parser 仍按老值放行/拒绝，会出现
「接口放过但解析报错」的诡异现象。默认值保留 30MB，供不经装配层直接调用的场景兜底。
"""

from __future__ import annotations

import io
import re
import zipfile
from typing import Literal

from pyknora.contracts.enums import SourceType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import DocumentParser, ParsedContent, ParsedPage

# 默认单文件上限（30MB）。真正的值由装配层从 settings.max_upload_bytes 注入；
# 这个常量只是"没人注入时"的兜底，保证 FileParser() 仍能独立使用。
MAX_FILE_BYTES = 30 * 1024 * 1024

FileFormat = Literal["pdf", "docx", "html", "text"]

_PDF_MAGIC = b"%PDF-"
_ZIP_MAGIC = b"PK\x03\x04"
_DOCX_MEMBER = "word/document.xml"
_HTML_HINTS = ("<!doctype html", "<html", "<body", "<p>", "<div", "<span")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")

# 页间分隔：PDF 各页文本用两个换行拼接，保证「上一页末行」与「下一页首行」不会被
# 拼成同一行，否则行号锚点会跨页错位。
_PAGE_SEPARATOR = "\n\n"


class ParseError(ValueError):
    """解析失败：空文件、超上限、编码非法、格式损坏或依赖缺失。

    所有消息都是中文，并按「缺什么 / 什么错误类型 / 出错在哪」三段式描述，
    前端可以直接把 message 透给用户，不用再翻译英文堆栈。
    """


def detect_format(raw: bytes) -> FileFormat:
    """按文件头判定格式；判定不出来按纯文本处理。

    判定顺序不能调换：先看 PDF 魔数（最独特），再看 ZIP 里有没有 Word 的主文档，
    最后才看 HTML 标签 —— HTML 标签的误判率最高，放最后才安全。
    """
    if raw.startswith(_PDF_MAGIC):
        return "pdf"
    if raw.startswith(_ZIP_MAGIC):
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                if _DOCX_MEMBER in archive.namelist():
                    return "docx"
        except zipfile.BadZipFile as exc:
            # 有 ZIP 魔数却打不开：文件损坏，或分片上传没有拼完整。
            raise ParseError(
                f"解析失败：文件头是 ZIP 但不是合法压缩包（BadZipFile：{exc}）"
            ) from exc
    head = raw[:2048].decode("utf-8", errors="ignore").lower()
    if any(hint in head for hint in _HTML_HINTS):
        return "html"
    return "text"


def _decode_text(raw: bytes) -> str:
    """UTF-8 解码；失败时给出明确的中文错误类型与出错字节位置。"""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ParseError(
            f"解析失败：文件不是合法 UTF-8 编码（UnicodeDecodeError：字节 {exc.start} 处解码失败）"
        ) from exc


def _parse_pdf(raw: bytes) -> tuple[str, list[ParsedPage]]:
    """PDF：逐页抽取文字层，记录每页首字符在全文中的偏移。

    偏移计算必须与本函数最终的 ``join`` 方式严格一致（都使用 ``_PAGE_SEPARATOR``），
    否则第二页之后的 ``char_start`` 全部偏移，页码反推会算错页。
    """
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:  # 依赖缺失要指名道姓，而不是抛裸 ImportError
        raise ParseError(
            "解析 PDF 失败：缺少依赖 pypdfium2（ImportError）。"
            "请确认已执行 uv sync（pypdfium2>=4 已在 pyproject.toml 中声明）"
        ) from exc

    try:
        document = pdfium.PdfDocument(raw)
    except Exception as exc:  # noqa: BLE001 - pdfium 的异常类型不稳定，统一转中文
        raise ParseError(
            f"解析 PDF 失败：文件无法被 PDFium 打开（{type(exc).__name__}：{exc}）"
        ) from exc

    pages: list[ParsedPage] = []
    parts: list[str] = []
    cursor = 0
    try:
        for index in range(len(document)):
            try:
                text = document[index].get_textpage().get_text_bounded().strip()
            except Exception as exc:  # noqa: BLE001
                raise ParseError(
                    f"解析 PDF 失败：第 {index + 1} 页文字层提取出错"
                    f"（{type(exc).__name__}：{exc}）"
                ) from exc
            if not text:
                # 空白页（多为扫描页）跳过但不报错：20 页里只有 1 页扫描时，
                # 整份文档仍应正常入库；全篇都空才由外层判"无文字层"。
                continue
            pages.append(ParsedPage(page_no=index + 1, text=text, char_start=cursor))
            parts.append(text)
            cursor += len(text) + len(_PAGE_SEPARATOR)
    finally:
        # pdfium 文档对象持有 native 内存，不关会在常驻 Worker 里持续泄漏。
        document.close()

    return _PAGE_SEPARATOR.join(parts), pages


def _parse_docx(raw: bytes) -> str:
    """DOCX：按段落顺序取文字，表格按行用制表符拼接。"""
    try:
        import docx
    except ImportError as exc:
        raise ParseError(
            "解析 DOCX 失败：缺少依赖 python-docx（ImportError）。"
            "请确认已执行 uv sync（python-docx>=1.1 已在 pyproject.toml 中声明）"
        ) from exc

    try:
        document = docx.Document(io.BytesIO(raw))
    except Exception as exc:  # noqa: BLE001
        raise ParseError(
            f"解析 DOCX 失败：压缩包内缺少 {_DOCX_MEMBER} 或文档结构损坏"
            f"（{type(exc).__name__}：{exc}）"
        ) from exc

    lines = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                lines.append("\t".join(cells))
    return "\n".join(lines)


def _parse_html(raw: bytes) -> str:
    """HTML：优先 trafilatura 提正文，失败退回去标签。"""
    decoded = raw.decode("utf-8", errors="replace")
    extracted: str | None = None
    try:
        import trafilatura

        extracted = trafilatura.extract(
            decoded, include_comments=False, include_tables=True, favor_recall=True
        )
    except ImportError:
        # trafilatura 缺失不算致命：下面的去标签兜底仍能拿到正文。
        extracted = None
    if extracted and extracted.strip():
        return extracted
    # 兜底：trafilatura 对碎片化 HTML 常返回 None，直接去标签保证有内容可用。
    stripped = re.sub(r"<script.*?</script>|<style.*?</style>", "", decoded, flags=re.S | re.I)
    return re.sub(r"<[^>]+>", "", stripped).strip()


class FileParser(DocumentParser):
    """多格式解析器；TXT/MD 走纯文本分支。

    Args:
        max_bytes: 单文件上限（字节）。装配层应注入 ``settings.max_upload_bytes``；
            不注入时用 ``MAX_FILE_BYTES``（30MB）兜底。
    """

    def __init__(self, max_bytes: int = MAX_FILE_BYTES) -> None:
        if max_bytes <= 0:
            raise ValueError(f"单文件上限必须为正数，当前传入 {max_bytes}（配置错误）")
        self._max_bytes = max_bytes

    async def parse(self, ctx: AuthContext, raw: bytes, source_type: SourceType) -> ParsedContent:
        if source_type is not SourceType.FILE:
            raise ParseError(f"暂不支持的来源类型：{source_type!r}（当前仅支持 FILE 上传）")
        if not raw:
            raise ParseError("解析失败：空文件不予处理（上传内容 0 字节）")
        if len(raw) > self._max_bytes:
            raise ParseError(f"解析失败：文件大小 {len(raw)} 字节超过上限 {self._max_bytes} 字节")

        file_format = detect_format(raw)
        pages: list[ParsedPage] = []
        if file_format == "pdf":
            text, pages = _parse_pdf(raw)
            if not pages:
                raise ParseError(
                    "解析 PDF 失败：整篇没有可提取的文字层（疑似扫描件，本期不支持 OCR）"
                )
        elif file_format == "docx":
            text = _parse_docx(raw)
        elif file_format == "html":
            text = _parse_html(raw)
        else:
            text = _decode_text(raw)

        if not text.strip():
            # 空正文会一路走到切片得到 0 条，最终发布"READY 但检索不到"的版本，
            # 问题更难排查，所以在这里提前拦掉。
            raise ParseError(f"解析失败：{file_format.upper()} 文件中没有可用的正文内容")
        return ParsedContent(
            text=text,
            source_type=source_type,
            line_count=len(text.splitlines()),
            pages=pages,
        )


# 兼容旧名：装配层（assembly / ingest_runtime）与既有测试引用的是 TextParser，
# 保留别名可以让本轮改动不扩散到那些文件。
TextParser = FileParser


def headings_of(text: str) -> list[tuple[int, int, str]]:
    """返回 [(行号, 层级, 标题文字)]，供 Chunker 拼 section_path。

    行号从 1 开始；层级是 # 的个数（1~6）。
    """
    result: list[tuple[int, int, str]] = []
    for line_no, raw in enumerate(text.splitlines(), start=1):
        match = _HEADING.match(raw)
        if match:
            result.append((line_no, len(match.group(1)), match.group(2).strip()))
    return result

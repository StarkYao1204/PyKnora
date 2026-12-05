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
import logging
import re
import zipfile
from collections.abc import Awaitable, Callable
from typing import Literal

from pyknora.contracts.enums import IngestStage, RecognitionSource, SourceType
from pyknora.contracts.identity import AuthContext
from pyknora.contracts.ingestion import (
    DocumentParser,
    OcrPort,
    ParsedContent,
    ParsedPage,
    RecognitionUnavailable,
    VisionPort,
)

# 默认单文件上限（30MB）。真正的值由装配层从 settings.max_upload_bytes 注入；
# 这个常量只是"没人注入时"的兜底，保证 FileParser() 仍能独立使用。
MAX_FILE_BYTES = 30 * 1024 * 1024

FileFormat = Literal["pdf", "docx", "html", "text", "image"]

_PDF_MAGIC = b"%PDF-"
_ZIP_MAGIC = b"PK\x03\x04"
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_DOCX_MEMBER = "word/document.xml"
_HTML_HINTS = ("<!doctype html", "<html", "<body", "<p>", "<div", "<span")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")

# 图片按魔数识别（扩展名只在上传接口做第一道过滤）。
_IMAGE_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpeg"),
    (b"BM", "bmp"),
    (b"II*\x00", "tiff"),
    (b"MM\x00*", "tiff"),
    (b"RIFF", "webp"),  # 还需第 8~12 字节是 WEBP，见 _image_format
)

# 页间分隔：PDF 各页文本用两个换行拼接，保证「上一页末行」与「下一页首行」不会被
# 拼成同一行，否则行号锚点会跨页错位。
_PAGE_SEPARATOR = "\n\n"

logger = logging.getLogger(__name__)


class ParseError(ValueError):
    """解析失败：空文件、超上限、编码非法、格式损坏或依赖缺失。

    所有消息都是中文，并按「缺什么 / 什么错误类型 / 出错在哪」三段式描述，
    前端可以直接把 message 透给用户，不用再翻译英文堆栈。
    """


def _image_format(raw: bytes) -> str | None:
    """按魔数识别图片格式；不是图片返回 None。"""
    if raw.startswith(b"RIFF"):
        return "webp" if raw[8:12] == b"WEBP" else None
    for magic, name in _IMAGE_MAGIC:
        if name == "webp":
            continue
        if raw.startswith(magic):
            return name
    return None


def is_legacy_doc(raw: bytes) -> bool:
    """OLE 复合文档魔数：`.doc` / `.xls` / `.ppt` 共用；本系统只对 .doc 给出提示。"""
    return raw.startswith(_OLE_MAGIC)


def valid_char_count(text: str) -> int:
    """有效字符数：中文、字母、数字计入，空白与标点不计。"""
    return sum(1 for char in text if char.isalnum())


def detect_format(raw: bytes) -> FileFormat:
    """按文件头判定格式；判定不出来按纯文本处理。

    判定顺序不能调换：先看 PDF 魔数（最独特），再看 ZIP 里有没有 Word 的主文档，
    图片与 `.doc` 次之，最后才看 HTML 标签 —— HTML 标签的误判率最高，放最后才安全。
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
    if is_legacy_doc(raw):
        raise ParseError("暂不支持 .doc 格式：请另存为 .docx 后重新上传（415）。")
    if _image_format(raw) is not None:
        return "image"
    head = raw[:2048].decode("utf-8", errors="ignore").lower()
    if any(hint in head for hint in _HTML_HINTS):
        return "html"
    return "text"


def _decode_text(raw: bytes) -> str:
    """UTF-8 解码（自动去掉 BOM）；失败时给出明确的中文错误类型与出错字节位置。

    Windows 记事本保存的「UTF-8 含 BOM」文件首字符是 U+FEFF：不去掉的话它会混进
    正文与向量，第一行的 Markdown 标题也会因为前面多了这个字符而识别不到。
    """
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParseError(
            f"解析失败：文件不是合法 UTF-8 编码（UnicodeDecodeError：字节 {exc.start} 处解码失败）"
        ) from exc


def _open_pdf(raw: bytes):
    """打开 PDF；依赖缺失或文件损坏都转成带中文原因的错误。"""
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:  # 依赖缺失要指名道姓，而不是抛裸 ImportError
        raise ParseError(
            "解析 PDF 失败：缺少依赖 pypdfium2（ImportError）。"
            "请确认已执行 uv sync（pypdfium2>=4 已在 pyproject.toml 中声明）"
        ) from exc
    try:
        return pdfium.PdfDocument(raw)
    except Exception as exc:  # noqa: BLE001 - pdfium 的异常类型不稳定，统一转中文
        raise ParseError(
            f"解析 PDF 失败：文件无法被 PDFium 打开（{type(exc).__name__}：{exc}）"
        ) from exc


def _pdf_native_text(page: object, page_no: int) -> str:
    try:
        return page.get_textpage().get_text_bounded().strip()  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001
        raise ParseError(
            f"解析 PDF 失败：第 {page_no} 页文字层提取出错（{type(exc).__name__}：{exc}）"
        ) from exc


def _render_pdf_page(page: object, page_no: int) -> bytes:
    """把 PDF 页渲染成 PNG（scale=2，约 144 DPI），供 OCR / 多模态识别。"""
    try:
        image = page.render(scale=2.0).to_pil()  # type: ignore[attr-defined]
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()
    except Exception as exc:  # noqa: BLE001
        raise ParseError(
            f"解析 PDF 失败：第 {page_no} 页渲染成图片出错"
            f"（{type(exc).__name__}：{exc}；请确认已安装 pillow）"
        ) from exc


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
    decoded = raw.decode("utf-8-sig", errors="replace")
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
    """多格式解析器；TXT/MD 走纯文本分支，扫描件与图片走识别降级。

    Args:
        max_bytes: 单文件上限（字节）。装配层应注入 ``settings.max_upload_bytes``；
            不注入时用 ``MAX_FILE_BYTES``（30MB）兜底。
        ocr: OCR 识别端口；未配置时传 None。
        vision: 多模态识别端口；未配置时传 None。
        min_valid_chars: 有效字符阈值，同时决定「要不要识别」与「识别够不够」。
    """

    def __init__(
        self,
        max_bytes: int = MAX_FILE_BYTES,
        *,
        ocr: OcrPort | None = None,
        vision: VisionPort | None = None,
        min_valid_chars: int = 20,
    ) -> None:
        if max_bytes <= 0:
            raise ValueError(f"单文件上限必须为正数，当前传入 {max_bytes}（配置错误）")
        if min_valid_chars < 0:
            raise ValueError(f"识别阈值必须是非负整数，当前传入 {min_valid_chars}（配置错误）")
        self._max_bytes = max_bytes
        self._ocr = ocr
        self._vision = vision
        self._min_valid_chars = min_valid_chars

    async def parse(
        self,
        ctx: AuthContext,
        raw: bytes,
        source_type: SourceType,
        *,
        report: Callable[[IngestStage], Awaitable[None]] | None = None,
    ) -> ParsedContent:
        if source_type is not SourceType.FILE:
            raise ParseError(f"暂不支持的来源类型：{source_type!r}（当前仅支持 FILE 上传）")
        if not raw:
            raise ParseError("解析失败：空文件不予处理（上传内容 0 字节）")
        if len(raw) > self._max_bytes:
            raise ParseError(f"解析失败：文件大小 {len(raw)} 字节超过上限 {self._max_bytes} 字节")

        file_format = detect_format(raw)
        pages: list[ParsedPage] = []
        notes: list[str] = []
        if file_format == "pdf":
            text, pages, notes = await self._parse_pdf(ctx, raw, report)
        elif file_format == "image":
            text, source = await self._recognize(ctx, raw, page_no=1, report=report)
            pages = [ParsedPage(page_no=1, text=text, char_start=0, recognition=source)]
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
            notes=notes,
        )

    async def _parse_pdf(
        self,
        ctx: AuthContext,
        raw: bytes,
        report: Callable[[IngestStage], Awaitable[None]] | None,
    ) -> tuple[str, list[ParsedPage], list[str]]:
        """PDF 逐页解析：文字层足够就用原生，否则渲染成图片走识别降级。

        识别不可用或没有结果时保留已有的原生文字——一句话的短页（结尾页、分隔页、
        版权页）不该因为没配 OCR 就整页丢失。整页没有任何文字的（空白页，或没配识别的
        扫描页）只能跳过，但会把页号记进提示，随任务详情告诉用户，而不是只在日志里留一行。
        """
        document = _open_pdf(raw)
        total = len(document)
        pages: list[ParsedPage] = []
        parts: list[str] = []
        skipped: list[int] = []
        cursor = 0
        try:
            for index in range(total):
                page_no = index + 1
                page = None
                native = ""
                try:
                    page = document[index]
                    native = _pdf_native_text(page, page_no)
                except Exception as exc:  # noqa: BLE001 - 文字层读不出就走识别
                    logger.warning("PDF 第 %s 页文字层提取失败，改为识别：%s", page_no, exc)

                if valid_char_count(native) >= self._min_valid_chars:
                    text, source = native, RecognitionSource.NATIVE
                elif page is None:
                    skipped.append(page_no)
                    continue
                else:
                    try:
                        image = _render_pdf_page(page, page_no)
                        text, source = await self._recognize(
                            ctx, image, page_no=page_no, report=report
                        )
                    except Exception as exc:  # noqa: BLE001 - 识别不了：有原生文字就留着
                        if native.strip():
                            logger.warning("PDF 第 %s 页识别失败，保留原生文字：%s", page_no, exc)
                            text, source = native.strip(), RecognitionSource.NATIVE
                        else:
                            logger.warning(
                                "PDF 第 %s 页没有任何可提取的文字，已跳过：%s", page_no, exc
                            )
                            skipped.append(page_no)
                            continue
                if not text:
                    skipped.append(page_no)
                    continue
                pages.append(
                    ParsedPage(page_no=page_no, text=text, char_start=cursor, recognition=source)
                )
                parts.append(text)
                cursor += len(text) + len(_PAGE_SEPARATOR)
        finally:
            # pdfium 文档对象持有 native 内存，不关会在常驻 Worker 里持续泄漏。
            document.close()

        if not pages:
            raise ParseError(
                "解析 PDF 失败：整篇没有可提取的文字层；扫描页需要 OCR 或多模态模型，请先配置后重试"
            )
        notes: list[str] = []
        if skipped:
            notes.append(
                f"PDF 共 {total} 页，第 {'、'.join(str(no) for no in skipped)} 页"
                "没有可提取的文字（空白页，或未配置 OCR / 多模态的扫描页），已跳过。"
            )
        return _PAGE_SEPARATOR.join(parts), pages, notes

    async def _recognize(
        self,
        ctx: AuthContext,
        image: bytes,
        *,
        page_no: int,
        report: Callable[[IngestStage], Awaitable[None]] | None,
    ) -> tuple[str, RecognitionSource]:
        """OCR → 多模态降级；两者都不可用时给出明确配置提示。"""

        async def report_stage(stage: IngestStage) -> None:
            if report is not None:
                await report(stage)

        reasons: list[str] = []
        if self._ocr is not None:
            await report_stage(IngestStage.OCR)
            ocr_text: str | None = None
            try:
                ocr_text = await self._ocr.recognize(ctx, image)
            except RecognitionUnavailable as exc:
                reasons.append(str(exc))
            except Exception as exc:  # noqa: BLE001 - 识别失败按「不足」处理，继续降级
                reasons.append(f"OCR 调用失败（{type(exc).__name__}: {exc}）")
            await report_stage(IngestStage.OCR_REVIEW)
            if ocr_text and valid_char_count(ocr_text) >= self._min_valid_chars:
                return ocr_text.strip(), RecognitionSource.OCR

        if self._vision is not None:
            await report_stage(IngestStage.VISION)
            vision_text: str | None = None
            try:
                vision_text = await self._vision.recognize(ctx, image)
            except RecognitionUnavailable as exc:
                reasons.append(str(exc))
            except Exception as exc:  # noqa: BLE001 - 最后一档，失败后统一报配置提示
                reasons.append(f"多模态调用失败（{type(exc).__name__}: {exc}）")
            await report_stage(IngestStage.VISION_REVIEW)
            if vision_text and vision_text.strip():
                return vision_text.strip(), RecognitionSource.VISION

        detail = "；".join(reasons) if reasons else "未配置 OCR / 多模态模型"
        raise ParseError(
            f"解析失败：第 {page_no} 页识别结果为空，需要 OCR 或多模态模型；"
            f"请先在模型配置中启用 OCR / VISION 或填写环境变量（{detail}）"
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

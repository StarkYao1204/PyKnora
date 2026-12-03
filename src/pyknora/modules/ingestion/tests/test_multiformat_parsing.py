"""多格式解析测试：格式嗅探、DOCX/HTML/TXT 正常路径、PDF 与超限的中文报错。"""

from __future__ import annotations

import io
import uuid

import docx
import pytest

from pyknora.contracts.enums import ActorType, SourceType
from pyknora.contracts.identity import AuthContext
from pyknora.modules.ingestion.parsing import FileParser, ParseError, detect_format


def _ctx() -> AuthContext:
    return AuthContext(
        request_id=uuid.uuid4(),
        actor_type=ActorType.USER,
        actor_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
    )


def _docx_bytes() -> bytes:
    """用 python-docx 现造一份含段落与表格的 DOCX。"""
    document = docx.Document()
    document.add_paragraph("第一段：设备巡检记录")
    document.add_paragraph("第二段：编号 GH-27-W")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "字段"
    table.rows[0].cells[1].text = "值"
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_detect_format_by_magic_bytes() -> None:
    """格式判定只看内容：PDF 魔数、DOCX 压缩包成员、HTML 标签、其余按文本。"""
    assert detect_format(b"%PDF-1.7\n...") == "pdf"
    assert detect_format(_docx_bytes()) == "docx"
    assert detect_format(b"<!DOCTYPE html><html><body>x</body></html>") == "html"
    assert detect_format("普通中文文本".encode()) == "text"


def test_detect_format_rejects_broken_zip() -> None:
    """有 ZIP 魔数却打不开：明确报 BadZipFile，而不是静默当文本。"""
    with pytest.raises(ParseError, match="BadZipFile"):
        detect_format(b"PK\x03\x04" + b"garbage")


async def test_parse_docx_keeps_paragraphs_and_tables() -> None:
    parsed = await FileParser().parse(_ctx(), _docx_bytes(), SourceType.FILE)
    assert "设备巡检记录" in parsed.text
    assert "GH-27-W" in parsed.text
    # 表格单元格用制表符拼接，同在一行。
    assert "字段\t值" in parsed.text
    assert parsed.line_count == len(parsed.text.splitlines())
    # DOCX 没有页结构，pages 必须为空列表（否则会被误判成 PDF 锚点）。
    assert parsed.pages == []


async def test_parse_html_extracts_body_text() -> None:
    raw = "<html><body><p>合规声明正文</p></body></html>".encode()
    parsed = await FileParser().parse(_ctx(), raw, SourceType.FILE)
    assert "合规声明正文" in parsed.text


async def test_parse_plain_text_line_count() -> None:
    parsed = await FileParser().parse(_ctx(), "第一行\n第二行".encode(), SourceType.FILE)
    assert parsed.line_count == 2
    assert parsed.pages == []


async def test_parse_rejects_empty_file_with_chinese_message() -> None:
    with pytest.raises(ParseError, match="空文件"):
        await FileParser().parse(_ctx(), b"", SourceType.FILE)


async def test_parse_rejects_non_utf8_with_error_type() -> None:
    """报错要写清「不是合法 UTF-8」以及 UnicodeDecodeError 的出错字节位置。"""
    with pytest.raises(ParseError, match="UnicodeDecodeError"):
        await FileParser().parse(_ctx(), b"\xff\xfe\x00\x00", SourceType.FILE)


async def test_parse_broken_pdf_reports_pdf_error() -> None:
    """PDF 打不开时必须是中文提示，并点名 PdfiumError 这类具体错误类型。"""
    with pytest.raises(ParseError) as caught:
        await FileParser().parse(_ctx(), b"%PDF-1.4 broken-content", SourceType.FILE)
    message = str(caught.value)
    assert "解析 PDF 失败" in message
    assert "PDFium" in message


async def test_parse_rejects_other_source_type() -> None:
    with pytest.raises(ParseError, match="来源类型"):
        await FileParser().parse(_ctx(), b"x", SourceType.URL)


async def test_max_bytes_is_injectable() -> None:
    """上限由构造参数注入（装配层传 settings.max_upload_bytes），不是硬编码。"""
    parser = FileParser(max_bytes=10)
    with pytest.raises(ParseError, match="超过上限 10 字节"):
        await parser.parse(_ctx(), b"x" * 20, SourceType.FILE)
    # 同一份内容在默认上限下应能正常通过。
    assert (await FileParser().parse(_ctx(), b"x" * 20, SourceType.FILE)).text == "x" * 20


def test_max_bytes_must_be_positive() -> None:
    with pytest.raises(ValueError, match="单文件上限必须为正数"):
        FileParser(max_bytes=0)


def test_text_parser_alias_still_available() -> None:
    """装配层与旧测试引用的是 TextParser，别名必须保留。"""
    from pyknora.modules.ingestion.parsing import TextParser

    assert TextParser is FileParser

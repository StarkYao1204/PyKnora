"""日志脱敏规则。"""

from __future__ import annotations

from pyknora.shared.observability.redaction import redact_record, redact_value


def test_sensitive_value_redacted() -> None:
    assert redact_value("api_key", "sk-secret") == "<redacted>"
    assert redact_value("password", "p@ss") == "<redacted>"
    assert redact_value("set-cookie", "session=abc") == "<redacted>"


def test_content_value_length_masked() -> None:
    assert redact_value("text", "hello world") == "<content:11>"


def test_normal_value_untouched() -> None:
    assert redact_value("workspace_id", "ws-1") == "ws-1"
    assert redact_value("status", "RUNNING") == "RUNNING"


def test_record_processor_redacts_all_fields() -> None:
    event = {"event": "login", "api_key": "sk-x", "workspace_id": "ws-1"}
    result = redact_record(event)
    assert result["api_key"] == "<redacted>"
    assert result["workspace_id"] == "ws-1"

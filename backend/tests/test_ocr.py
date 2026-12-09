from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pypdf import PdfWriter

from app.attachments.extraction import ExtractionResult
from app.attachments.ocr import extract_pdf_with_qwen_ocr
from app.attachments.service import AttachmentService
from app.attachments.tools import create_attachment_tool_bundle
from app.store import Store


def pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def attachment_context(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    attachments = AttachmentService(store, tmp_path / "state" / "runtime")
    return store, conversation, attachments


def test_default_qwen_ocr_profile_uses_qianwen_cloud_endpoint_and_key(tmp_path):
    store = Store(tmp_path / "state.sqlite3")

    store.ensure_default_ocr_profiles()

    profile = store.ocr_profile("ocr-qwen-35")
    assert profile["base_url"] == "https://maas.qianwenaiapi.com/compatible-mode/v1"
    assert profile["model"] == "qwen3.5-ocr"
    assert profile["api_key_env"] == "DASHSCOPE_API_KEY"


def test_default_qwen_ocr_profile_migrates_legacy_qwen_long_only(tmp_path):
    store = Store(tmp_path / "state.sqlite3")
    store.save_ocr_profile({
        "id": "ocr-qwen-35", "name": "Qwen Long PDF",
        "base_url": "https://maas.qianwenaiapi.com/compatible-mode/v1",
        "model": "qwen-long", "api_key_env": "DASHSCOPE_API_KEY", "is_active": True,
    })
    store.save_ocr_profile({
        "id": "custom-ocr", "name": "Custom OCR",
        "base_url": "https://custom.example/v1", "model": "custom-model",
        "api_key_env": "CUSTOM_OCR_KEY", "is_active": False,
    })

    store.ensure_default_ocr_profiles()

    migrated = store.ocr_profile("ocr-qwen-35")
    assert migrated["model"] == "qwen3.5-ocr"
    assert migrated["name"] == "Qwen3.5 OCR"
    assert migrated["is_active"] == 1
    assert store.ocr_profile("custom-ocr")["model"] == "custom-model"
    assert store.ocr_profile("custom-ocr")["base_url"] == "https://custom.example/v1"


def test_qwen_ocr_posts_pdf_as_file_data_to_responses_and_parses_layouts(monkeypatch):
    content = pdf_bytes()
    captured = {}

    def post(url, *, headers, json, timeout):
        captured.update(url=url, headers=headers, json=json, timeout=timeout)
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"usage": {"input_tokens": 1200, "output_tokens": 300}, "output": [{"content": [{"ocr_result": {"layouts": [
                {"pageNum": 1, "index": 0, "markdownContent": "扫描页一", "text": "扫描页一"},
                {"pageNum": 1, "index": 1, "blocks": [{"text": "页一补充文字"}]},
                {"pageNum": 2, "index": 0, "markdownContent": "扫描页二"},
            ]}}]}]},
        )

    monkeypatch.setattr("app.attachments.ocr.httpx.post", post)

    text, page_count, token_usage = extract_pdf_with_qwen_ocr(
        base_url="https://maas.qianwenaiapi.com/compatible-mode/v1/",
        model="qwen3.5-ocr",
        api_key="secret",
        filename="folder/scan.pdf",
        content=content,
    )

    assert captured["url"] == "https://maas.qianwenaiapi.com/compatible-mode/v1/responses"
    assert captured["headers"]["Authorization"] == "Bearer secret"
    assert captured["json"]["model"] == "qwen3.5-ocr"
    assert captured["json"]["ocr_options"] == {"task": "document_parsing"}
    file_input = captured["json"]["input"][0]["content"][0]
    assert file_input["type"] == "input_file"
    assert file_input["filename"] == "scan.pdf"
    prefix = "data:application/pdf;base64,"
    assert file_input["file_data"].startswith(prefix)
    assert base64.b64decode(file_input["file_data"][len(prefix):]) == content
    assert page_count == 2
    assert token_usage == (1200, 300)
    assert text == "[page 1]\n扫描页一\n页一补充文字\n\n[page 2]\n扫描页二"


def test_qwen_ocr_preserves_safe_provider_code_for_auth_failure(monkeypatch):
    response = httpx.Response(
        401,
        json={"error": {"code": "InvalidApiKey", "message": "Invalid API-key provided."}},
        request=httpx.Request("POST", "https://maas.qianwenaiapi.com/compatible-mode/v1/responses"),
    )
    monkeypatch.setattr("app.attachments.ocr.httpx.post", lambda *_args, **_kwargs: response)

    with pytest.raises(RuntimeError, match="ocr_response_http_401_InvalidApiKey") as exc_info:
        extract_pdf_with_qwen_ocr(
            base_url="https://maas.qianwenaiapi.com/compatible-mode/v1",
            model="qwen3.5-ocr",
            api_key="secret",
            filename="scan.pdf",
            content=pdf_bytes(),
        )

    assert "Invalid API-key provided" not in str(exc_info.value)


def test_active_qwen_ocr_result_is_cached_and_scanned_pdf_is_readable(tmp_path, monkeypatch):
    store, conversation, attachments = attachment_context(tmp_path)
    source = tmp_path / "scan.pdf"
    source.write_bytes(pdf_bytes())
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    attachment = attachments.create_file_draft_from_path(conversation.id, source.name, source)
    profile = store.save_ocr_profile({
        "name": "Qwen3.5 OCR", "base_url": "https://maas.qianwenaiapi.com/compatible-mode/v1",
        "model": "qwen3.5-ocr", "api_key_env": "TEST_QWEN_OCR_KEY", "is_active": True,
    })
    monkeypatch.setenv(profile["api_key_env"], "secret")
    calls = []

    def parse(**_kwargs):
        calls.append(True)
        return "[page 1]\n识别出的扫描页", 1, None

    monkeypatch.setattr("app.attachments.service.extract_pdf_with_qwen_ocr", parse)

    assert attachments.ensure_text_extraction(attachment) == "[page 1]\n识别出的扫描页"
    assert attachments.ensure_text_extraction(attachment) == "[page 1]\n识别出的扫描页"
    assert len(calls) == 1
    record = store.latest_attachment_extraction(attachment.id, "text", attachment.sha256)
    assert record["extractor_id"] == "qwen3.5-ocr"


def test_unavailable_qwen_ocr_falls_back_to_builtin_pdf_extractor(tmp_path, monkeypatch):
    store, conversation, attachments = attachment_context(tmp_path)
    source = tmp_path / "scan.pdf"
    source.write_bytes(pdf_bytes())
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    attachment = attachments.create_file_draft_from_path(conversation.id, source.name, source)
    profile = store.save_ocr_profile({
        "name": "Qwen3.5 OCR", "base_url": "https://maas.qianwenaiapi.com/compatible-mode/v1",
        "model": "qwen3.5-ocr", "api_key_env": "TEST_QWEN_OCR_KEY", "is_active": True,
    })
    monkeypatch.setenv(profile["api_key_env"], "secret")
    calls = []

    def unavailable_then_recovered(**_kwargs):
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError("ocr_provider_unavailable")
        return "[page 1]\nOCR recovered", 1, None

    monkeypatch.setattr("app.attachments.service.extract_pdf_with_qwen_ocr", unavailable_then_recovered)
    monkeypatch.setattr(
        "app.attachments.service.DEFAULT_EXTRACTOR_REGISTRY.extract",
        lambda *_args, **_kwargs: ExtractionResult("builtin fallback", 1),
    )

    assert attachments.ensure_text_extraction(attachment) == "builtin fallback"
    record = store.latest_attachment_extraction(attachment.id, "text", attachment.sha256)
    assert record["status"] == "succeeded"
    assert record["extractor_id"] == "builtin-text"
    assert record["error_code"] == "ocr_provider_unavailable"

    assert attachments.ensure_text_extraction(attachment) == "[page 1]\nOCR recovered"
    assert len(calls) == 2
    record = store.latest_attachment_extraction(attachment.id, "text", attachment.sha256)
    assert record["extractor_id"] == "qwen3.5-ocr"
    assert record["error_code"] is None


def test_failed_qwen_ocr_error_is_preserved_for_attachment_tool(tmp_path, monkeypatch):
    store, conversation, attachments = attachment_context(tmp_path)
    source = tmp_path / "scan.pdf"
    source.write_bytes(pdf_bytes())
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    attachment = attachments.create_file_draft_from_path(conversation.id, source.name, source)
    profile = store.save_ocr_profile({
        "name": "Qwen3.5 OCR", "base_url": "https://maas.qianwenaiapi.com/compatible-mode/v1",
        "model": "qwen3.5-ocr", "api_key_env": "TEST_QWEN_OCR_KEY", "is_active": True,
    })
    monkeypatch.setenv(profile["api_key_env"], "secret")
    monkeypatch.setattr(
        "app.attachments.service.extract_pdf_with_qwen_ocr",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("ocr_response_http_400_InvalidParameter")),
    )
    monkeypatch.setattr(
        "app.attachments.service.DEFAULT_EXTRACTOR_REGISTRY.extract",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("no_text_layer")),
    )

    bundle = create_attachment_tool_bundle(attachment_service=attachments, attachments=[attachment])
    summary = next(item for item in bundle.tools if item.name == "get_attachment_summary")
    result = summary.invoke({"attachment_id": attachment.id})

    assert result["error"]["cause"] == "ocr_response_http_400_InvalidParameter"
    assert result["error"]["extractor_id"] == "builtin-text"
    record = store.latest_attachment_extraction_attempt(attachment.id, "text", attachment.sha256)
    assert record["error_code"] == "ocr_response_http_400_InvalidParameter"

from __future__ import annotations

import base64
import re
from typing import Any

import httpx

from .provider_usage import token_usage_from_payload


MAX_OCR_PDF_BYTES = 20 * 1024 * 1024
OCR_TIMEOUT_SECONDS = 120.0


def extract_pdf_with_qwen_ocr(
    *, base_url: str, model: str, api_key: str, filename: str, content: bytes,
) -> tuple[str, int, tuple[int, int] | None]:
    if len(content) > MAX_OCR_PDF_BYTES:
        raise ValueError("ocr_file_too_large")
    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/responses"):
        endpoint = f"{endpoint}/responses"
    safe_filename = filename.replace("\\", "/").rsplit("/", 1)[-1] or "document.pdf"
    payload = {
        "model": model,
        "input": [{
            "role": "user",
            "content": [{
                "type": "input_file",
                "filename": safe_filename,
                "file_data": "data:application/pdf;base64," + base64.b64encode(content).decode("ascii"),
            }],
        }],
        "ocr_options": {"task": "document_parsing"},
    }
    try:
        response = httpx.post(
            endpoint,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
            timeout=OCR_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        response_payload = response.json()
    except httpx.TimeoutException as exc:
        raise RuntimeError("ocr_provider_timeout") from exc
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(_ocr_http_error_code("response", exc.response)) from exc
    except httpx.HTTPError as exc:
        raise RuntimeError("ocr_provider_unavailable") from exc
    except ValueError as exc:
        raise RuntimeError("ocr_invalid_response") from exc

    text, page_count = _qwen_ocr_response_text(response_payload)
    if not text.strip():
        raise RuntimeError("ocr_empty_result")
    return text, page_count, token_usage_from_payload(response_payload)


def _ocr_http_error_code(stage: str, response: httpx.Response) -> str:
    code = ""
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        error = payload.get("error")
        candidate = payload.get("code") or payload.get("error_code")
        if not isinstance(candidate, str) and isinstance(error, dict):
            candidate = error.get("code") or error.get("type")
        if isinstance(candidate, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", candidate):
            code = f"_{candidate}"
    return f"ocr_{stage}_http_{response.status_code}{code}"


def _qwen_ocr_response_text(payload: Any) -> tuple[str, int]:
    output = payload.get("output") if isinstance(payload, dict) else None
    if not isinstance(output, list):
        return "", 0

    pages: dict[int, list[tuple[int, str]]] = {}
    fallback_text: list[str] = []
    for output_item in output:
        content = output_item.get("content") if isinstance(output_item, dict) else None
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            result = block.get("ocr_result")
            if not isinstance(result, dict):
                continue
            layouts = result.get("layouts")
            if isinstance(layouts, list):
                for order, layout in enumerate(layouts):
                    if not isinstance(layout, dict):
                        continue
                    text = _layout_text(layout)
                    if not text:
                        continue
                    page_number = _positive_int(layout.get("pageNum"), _positive_int(layout.get("page_number"), 1))
                    index = _positive_int(layout.get("index"), order)
                    pages.setdefault(page_number, []).append((index, text))
            else:
                text_value = result.get("text") or result.get("markdownContent")
                if isinstance(text_value, str) and text_value.strip():
                    fallback_text.append(text_value.strip())

    if not pages:
        return "\n\n".join(fallback_text), 0

    rendered: list[str] = []
    for page_number in sorted(pages):
        segments: list[str] = []
        seen: set[str] = set()
        for _index, text in sorted(pages[page_number], key=lambda item: item[0]):
            if text not in seen:
                seen.add(text)
                segments.append(text)
        if segments:
            rendered.append(f"[page {page_number}]\n" + "\n".join(segments))
    return "\n\n".join(rendered), len(pages)


def _layout_text(layout: dict[str, Any]) -> str:
    for key in ("markdownContent", "text", "markdown", "content"):
        value = layout.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    blocks = layout.get("blocks")
    if isinstance(blocks, list):
        parts = [
            block["text"].strip()
            for block in blocks
            if isinstance(block, dict) and isinstance(block.get("text"), str) and block["text"].strip()
        ]
        return "\n".join(parts)
    return ""


def _positive_int(value: Any, fallback: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return max(1, fallback)
    return number if number > 0 else max(1, fallback)

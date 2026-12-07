from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from ..qianwen_cloud import normalize_qianwen_cloud_api_base_url

from .provider_usage import token_usage_from_payload


TRANSCRIBER_ID = "remote-openai-compatible"
TRANSCRIBER_VERSION = "1"
TRANSCRIPTION_TIMEOUT_SECONDS = 120.0
MAX_TRANSCRIPT_CHARS = 2_000_000
MAX_TRANSCRIPT_SEGMENTS = 10_000
MAX_TRANSCRIPT_SEGMENT_TEXT_CHARS = 4_000
MAX_TRANSCRIPT_SEGMENTS_BYTES = 1_000_000
QIANWEN_POLL_INTERVAL_SECONDS = 2.0
TRANSCRIPTION_PROTOCOL_AUTO = "auto"
TRANSCRIPTION_PROTOCOL_OPENAI = "openai_compatible"
TRANSCRIPTION_PROTOCOL_QIANWEN = "qianwen_filetrans"


@dataclass(frozen=True)
class TranscriptionResult:
    text: str
    segments: list[dict[str, Any]]
    model: str | None
    token_usage: tuple[int, int] | None = None


def transcribe_audio(
    *,
    base_url: str,
    model: str,
    api_key: str,
    filename: str,
    media_type: str,
    content: bytes,
    language: str = "",
    protocol: str = TRANSCRIPTION_PROTOCOL_AUTO,
) -> TranscriptionResult:
    """Call a configured remote transcription endpoint without local media dependencies.

    QwenCloud's file-transcription models use its DashScope-compatible asynchronous
    protocol rather than the OpenAI multipart protocol. The provider is detected from
    the endpoint hostname and model suffix so existing OpenAI-compatible profiles keep
    their original behavior.
    """

    if not api_key:
        raise RuntimeError("provider_credentials_missing")
    endpoint = base_url.rstrip("/")
    if protocol not in {
        TRANSCRIPTION_PROTOCOL_AUTO,
        TRANSCRIPTION_PROTOCOL_OPENAI,
        TRANSCRIPTION_PROTOCOL_QIANWEN,
    }:
        raise RuntimeError("unsupported_transcription_protocol")
    use_qianwen = protocol == TRANSCRIPTION_PROTOCOL_QIANWEN or (
        protocol == TRANSCRIPTION_PROTOCOL_AUTO and _is_qianwen_filetrans(endpoint, model)
    )
    if use_qianwen:
        return _transcribe_qianwen_filetrans(
            base_url=endpoint,
            model=model,
            api_key=api_key,
            filename=filename,
            media_type=media_type,
            content=content,
            language=language,
        )
    if not endpoint.endswith("/audio/transcriptions"):
        endpoint = f"{endpoint}/audio/transcriptions"
    data: dict[str, str] = {"model": model, "response_format": "verbose_json"}
    if language:
        data["language"] = language
    try:
        response = httpx.post(
            endpoint,
            headers={"Authorization": f"Bearer {api_key}"},
            data=data,
            files={"file": (Path(filename).name, content, media_type or "application/octet-stream")},
            timeout=TRANSCRIPTION_TIMEOUT_SECONDS,
        )
    except httpx.TimeoutException as exc:
        raise RuntimeError("provider_timeout") from exc
    except httpx.HTTPError as exc:
        raise RuntimeError("provider_unavailable") from exc
    if response.status_code >= 400:
        raise RuntimeError(_provider_error_code(response))
    try:
        payload = response.json()
    except (ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("provider_invalid_response") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("provider_invalid_response")
    text = payload.get("text")
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError("provider_empty_transcript")
    text = text.strip()
    if len(text) > MAX_TRANSCRIPT_CHARS:
        text = text[:MAX_TRANSCRIPT_CHARS].rstrip() + "\n[转写结果已截断]"
    segments = _bounded_segments(payload.get("segments"))
    return TranscriptionResult(
        text=text, segments=segments,
        model=payload.get("model") if isinstance(payload.get("model"), str) else None,
        token_usage=token_usage_from_payload(payload),
    )


def _is_qianwen_filetrans(base_url: str, model: str) -> bool:
    host = (urlsplit(base_url).hostname or "").lower().rstrip(".")
    return host.endswith("qianwenaiapi.com") and "filetrans" in model.lower()


def _provider_error_code(response: httpx.Response) -> str:
    """Keep provider status/error code useful without exposing response contents."""
    try:
        payload = response.json()
    except (ValueError, json.JSONDecodeError):
        payload = {}
    if isinstance(payload, dict):
        code = payload.get("code") or payload.get("error_code")
        if isinstance(code, str) and code and len(code) <= 120:
            return f"provider_http_error:{code}"
    return f"provider_http_error:{response.status_code}"


def _bounded_segments(raw_segments: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_segments, list):
        return []
    segments: list[dict[str, Any]] = []
    total_bytes = 0
    allowed_keys = {"id", "start", "end", "begin_time", "end_time", "text", "speaker", "channel"}
    for item in raw_segments:
        if not isinstance(item, dict) or len(segments) >= MAX_TRANSCRIPT_SEGMENTS:
            break
        segment = {key: value for key, value in item.items() if key in allowed_keys and isinstance(key, str)}
        if isinstance(segment.get("text"), str) and len(segment["text"]) > MAX_TRANSCRIPT_SEGMENT_TEXT_CHARS:
            segment["text"] = segment["text"][:MAX_TRANSCRIPT_SEGMENT_TEXT_CHARS].rstrip() + "..."
        encoded_size = len(json.dumps(segment, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if total_bytes + encoded_size > MAX_TRANSCRIPT_SEGMENTS_BYTES:
            break
        segments.append(segment)
        total_bytes += encoded_size
    return segments


def _qianwen_api_root(base_url: str) -> str:
    normalized = normalize_qianwen_cloud_api_base_url(base_url)
    if normalized != base_url.rstrip("/"):
        return normalized
    base_url = base_url.rstrip("/")
    marker = "/api/v1/"
    if marker in base_url:
        return base_url.split(marker, 1)[0] + "/api/v1"
    if base_url.endswith("/api/v1"):
        return base_url
    return base_url + "/api/v1"


def _transcribe_qianwen_filetrans(
    *,
    base_url: str,
    model: str,
    api_key: str,
    filename: str,
    media_type: str,
    content: bytes,
    language: str,
) -> TranscriptionResult:
    """Submit, poll, and download QwenCloud's asynchronous file transcription result."""
    api_root = _qianwen_api_root(base_url)
    deadline = time.monotonic() + TRANSCRIPTION_TIMEOUT_SECONDS
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        policy_response = httpx.get(
            f"{api_root}/uploads",
            params={"action": "getPolicy", "model": model},
            headers=headers,
            timeout=_remaining_timeout(deadline),
        )
        if policy_response.status_code >= 400:
            raise RuntimeError(_provider_error_code(policy_response))
        policy_payload = policy_response.json()
        policy = policy_payload.get("data") if isinstance(policy_payload, dict) else None
        if not isinstance(policy, dict):
            raise RuntimeError("provider_invalid_response")
        file_name = Path(filename).name
        key = f"{policy['upload_dir'].rstrip('/')}/{file_name}"
        form_fields = {
            "OSSAccessKeyId": str(policy["oss_access_key_id"]),
            "Signature": str(policy["signature"]),
            "policy": str(policy["policy"]),
            "x-oss-object-acl": str(policy["x_oss_object_acl"]),
            "x-oss-forbid-overwrite": str(policy["x_oss_forbid_overwrite"]),
            "key": key,
            "success_action_status": "200",
        }
        upload_response = httpx.post(
            str(policy["upload_host"]),
            data=form_fields,
            files={"file": (file_name, content, media_type or "application/octet-stream")},
            timeout=_remaining_timeout(deadline),
        )
        if upload_response.status_code >= 400:
            raise RuntimeError(_provider_error_code(upload_response))
        submit_headers = {
            **headers,
            "Content-Type": "application/json",
            "X-DashScope-Async": "enable",
            # The REST API accepts the temporary oss:// URL when this header is set.
            "X-DashScope-OssResourceResolve": "enable",
        }
        submit_payload = {
            "model": model,
            "input": {"file_urls": [f"oss://{key}"]},
            "parameters": {"channel_id": [0]},
        }
        if language:
            submit_payload["parameters"]["language_hints"] = [language]
        submit_response = httpx.post(
            f"{api_root}/services/audio/asr/transcription",
            headers=submit_headers,
            json=submit_payload,
            timeout=_remaining_timeout(deadline),
        )
        if submit_response.status_code >= 400:
            raise RuntimeError(_provider_error_code(submit_response))
        submit_body = submit_response.json()
        task_id = ((submit_body.get("output") or {}).get("task_id") if isinstance(submit_body, dict) else None)
        if not isinstance(task_id, str) or not task_id:
            raise RuntimeError("provider_invalid_response")
        while time.monotonic() < deadline:
            task_response = httpx.get(
                f"{api_root}/tasks/{task_id}",
                headers=headers,
                timeout=_remaining_timeout(deadline),
            )
            if task_response.status_code >= 400:
                raise RuntimeError(_provider_error_code(task_response))
            task_body = task_response.json()
            output = task_body.get("output") if isinstance(task_body, dict) else None
            status = output.get("task_status") if isinstance(output, dict) else None
            if status == "SUCCEEDED":
                results = output.get("results") if isinstance(output, dict) else None
                result = results[0] if isinstance(results, list) and results else None
                if not isinstance(result, dict) or result.get("subtask_status") != "SUCCEEDED":
                    raise RuntimeError("provider_transcription_failed")
                transcription_url = result.get("transcription_url")
                if not isinstance(transcription_url, str) or not transcription_url:
                    raise RuntimeError("provider_invalid_response")
                result_response = httpx.get(transcription_url, timeout=_remaining_timeout(deadline))
                if result_response.status_code >= 400:
                    raise RuntimeError(_provider_error_code(result_response))
                return _parse_qianwen_result(result_response.json(), model)
            if status in {"FAILED", "CANCELED", "UNKNOWN"}:
                raise RuntimeError("provider_transcription_failed")
            time.sleep(min(QIANWEN_POLL_INTERVAL_SECONDS, max(0.0, deadline - time.monotonic())))
        raise RuntimeError("provider_timeout")
    except httpx.TimeoutException as exc:
        raise RuntimeError("provider_timeout") from exc
    except httpx.HTTPError as exc:
        raise RuntimeError("provider_unavailable") from exc
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("provider_invalid_response") from exc


def _parse_qianwen_result(payload: Any, model: str) -> TranscriptionResult:
    if not isinstance(payload, dict):
        raise RuntimeError("provider_invalid_response")
    transcripts = payload.get("transcripts")
    if not isinstance(transcripts, list):
        raise RuntimeError("provider_invalid_response")
    text_parts: list[str] = []
    segments: list[dict[str, Any]] = []
    for transcript in transcripts:
        if not isinstance(transcript, dict):
            continue
        text = transcript.get("text") or transcript.get("transcript")
        if isinstance(text, str) and text.strip():
            text_parts.append(text.strip())
        segments.extend(_bounded_segments(transcript.get("sentences")))
    text = "\n".join(text_parts).strip()
    if not text:
        raise RuntimeError("provider_empty_transcript")
    if len(text) > MAX_TRANSCRIPT_CHARS:
        text = text[:MAX_TRANSCRIPT_CHARS].rstrip() + "\n[转写结果已截断]"
    return TranscriptionResult(
        text=text, segments=_bounded_segments(segments), model=model,
        token_usage=token_usage_from_payload(payload),
    )


def _remaining_timeout(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RuntimeError("provider_timeout")
    return min(TRANSCRIPTION_TIMEOUT_SECONDS, remaining)

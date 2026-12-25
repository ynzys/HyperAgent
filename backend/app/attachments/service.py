from __future__ import annotations

import hashlib
import io
import json
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import uuid4

from .image_validation import normalize_image
from .file_validation import (
    MAX_CONVERSATION_ATTACHMENT_BYTES,
    MAX_GLOBAL_ATTACHMENT_BYTES,
    InvalidFile,
    scan_file,
    validate_file,
)
from .audio_video_validation import validate_audio_video, media_kind_for_name, media_duration_milliseconds
from .models import StoredAttachment
from .extraction import DEFAULT_EXTRACTOR_REGISTRY, EXTRACTOR_ID, EXTRACTOR_VERSION, ExtractionResult
from .extraction import PdfReader
from .ocr import extract_pdf_with_qwen_ocr
from .transcription import TRANSCRIBER_ID, TRANSCRIBER_VERSION, TranscriptionResult, transcribe_audio
from .video import extract_video_audio, understand_video, validate_video_time_range
from .storage import AttachmentStorage
from ..store import Store
from ..resource_limits import KeyedLockPool


_DRAFT_CLEANUP_INTERVAL_SECONDS = 60 * 60


class AttachmentService:
    """Attachment lifecycle orchestration, kept separate from the agent runtime."""

    def __init__(self, store: Store, runtime_dir: Path) -> None:
        self.store = store
        self.storage = AttachmentStorage(runtime_dir / "message-attachments")
        self.extraction_storage = AttachmentStorage(runtime_dir / "message-extractions")
        self.project_file_extraction_storage = AttachmentStorage(runtime_dir / "project-file-extractions")
        self._draft_cleanup_lock = Lock()
        self._project_file_extraction_locks = KeyedLockPool()
        self._transcription_locks = KeyedLockPool()
        self._text_extraction_locks = KeyedLockPool()
        self._video_locks = KeyedLockPool()
        self._cleanup_project_file_extractions()
        self._last_draft_cleanup = float("-inf")
        self._cleanup_orphan_uploads()
        self.cleanup_drafts_if_due()

    def _cleanup_orphan_uploads(self) -> None:
        cutoff = time.time() - 24 * 60 * 60
        for candidate in self.storage.root.glob(".incoming-*.upload"):
            try:
                if candidate.stat().st_mtime < cutoff:
                    candidate.unlink(missing_ok=True)
            except OSError:
                continue

    def create_image_draft(self, conversation_id: str, original_name: str, content: bytes) -> StoredAttachment:
        self.cleanup_drafts_if_due()
        self.store.conversation_summary(conversation_id)
        image = normalize_image(content)
        attachment_id = str(uuid4())
        storage_key = self.storage.write(attachment_id, image.extension, image.content)
        try:
            return self.store.create_attachment(
                attachment_id=attachment_id,
                conversation_id=conversation_id,
                original_name=(original_name or f"image{image.extension}").strip()[:255],
                media_type=image.media_type,
                byte_size=len(image.content),
                width=image.width,
                height=image.height,
                sha256=hashlib.sha256(image.content).hexdigest(),
                storage_key=storage_key,
            )
        except Exception:
            self.storage.delete(storage_key)
            raise

    def snapshot_project_image(self, conversation_id: str, project_id: str, source: Path) -> StoredAttachment:
        conversation = self.store.conversation_summary(conversation_id)
        if conversation.project_id != project_id:
            raise ValueError("The selected image must belong to this conversation's project")
        return self.create_image_draft(conversation_id, source.name, source.read_bytes())

    def create_file_draft_from_path(
        self,
        conversation_id: str,
        original_name: str,
        source: Path,
    ) -> StoredAttachment:
        self.cleanup_drafts_if_due()
        self.store.conversation_summary(conversation_id)
        safe_name = Path(original_name.replace("\\", "/")).name.strip()[:255]
        if not safe_name:
            raise InvalidFile("The file name is empty")
        media_type, byte_size = validate_file(source, safe_name)
        scan_file(source)
        if self.store.attachment_bytes_for_conversation(conversation_id) + byte_size > MAX_CONVERSATION_ATTACHMENT_BYTES:
            raise InvalidFile("This conversation has reached its 2 GiB attachment limit")
        if self.store.total_attachment_bytes() + byte_size > MAX_GLOBAL_ATTACHMENT_BYTES:
            raise InvalidFile("HyperAgent storage has reached its 10 GiB attachment limit")
        attachment_id = str(uuid4())
        extension = Path(safe_name).suffix.lower()
        storage_key = self.storage.write_file(attachment_id, extension, source)
        try:
            return self.store.create_attachment(
                attachment_id=attachment_id,
                conversation_id=conversation_id,
                original_name=safe_name,
                media_type=media_type,
                byte_size=byte_size,
                width=0,
                height=0,
                sha256=self._sha256_file(source),
                storage_key=storage_key,
            )
        except Exception:
            self.storage.delete(storage_key)
            raise

    def create_media_draft_from_path(
        self,
        conversation_id: str,
        original_name: str,
        source: Path,
    ) -> StoredAttachment:
        """Validate and store one bounded audio or video draft."""
        self.cleanup_drafts_if_due()
        self.store.conversation_summary(conversation_id)
        safe_name = Path(original_name.replace("\\", "/")).name.strip()[:255]
        if not safe_name:
            raise InvalidFile("The file name is empty")
        media_type, byte_size = validate_audio_video(source, safe_name)
        scan_file(source)
        if self.store.attachment_bytes_for_conversation(conversation_id) + byte_size > MAX_CONVERSATION_ATTACHMENT_BYTES:
            raise InvalidFile("This conversation has reached its 2 GiB attachment limit")
        if self.store.total_attachment_bytes() + byte_size > MAX_GLOBAL_ATTACHMENT_BYTES:
            raise InvalidFile("HyperAgent storage has reached its 10 GiB attachment limit")
        attachment_id = str(uuid4())
        extension = Path(safe_name).suffix.lower()
        storage_key = self.storage.write_file(attachment_id, extension, source)
        try:
            return self.store.create_attachment(
                attachment_id=attachment_id, conversation_id=conversation_id,
                original_name=safe_name, media_type=media_type, byte_size=byte_size,
                width=0, height=0, sha256=self._sha256_file(source), storage_key=storage_key,
            )
        except Exception:
            self.storage.delete(storage_key)
            raise

    @staticmethod
    def _sha256_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def delete_draft(self, attachment_id: str, conversation_id: str) -> None:
        extraction_keys = [
            key for key in self.store.attachment_extraction_storage_keys_for_conversation(conversation_id)
            if key.startswith(f"{attachment_id}/")
        ]
        stored = self.store.delete_draft_attachment(attachment_id, conversation_id)
        self.storage.delete(stored.storage_key)
        for key in extraction_keys:
            self.extraction_storage.delete(key)

    def delete_attachment(self, attachment_id: str, conversation_id: str) -> StoredAttachment:
        extraction_keys = [
            key for key in self.store.attachment_extraction_storage_keys_for_conversation(conversation_id)
            if key.startswith(f"{attachment_id}/")
        ]
        stored = self.store.delete_attachment(attachment_id, conversation_id)
        self.storage.delete(stored.storage_key)
        for key in extraction_keys:
            self.extraction_storage.delete(key)
        return stored

    def read(self, storage_key: str) -> bytes:
        return self.storage.read(storage_key)

    def _cleanup_project_file_extractions(self, max_age: timedelta = timedelta(days=30)) -> None:
        cutoff = time.time() - max_age.total_seconds()
        for candidate in self.project_file_extraction_storage.root.rglob("*.json"):
            try:
                if candidate.stat().st_mtime < cutoff:
                    candidate.unlink(missing_ok=True)
            except OSError:
                continue

    def cached_project_file_extraction(
        self,
        project_id: str,
        relative_path: str,
        source_sha256: str,
        pipeline_version: str,
        produce: Callable[[], Any],
    ) -> Any:
        """Persist and reuse a successful extraction for one project file version."""
        project_key = hashlib.sha256(project_id.encode("utf-8")).hexdigest()
        path_key = hashlib.sha256(relative_path.encode("utf-8")).hexdigest()
        result_key = hashlib.sha256(f"{source_sha256}\n{pipeline_version}".encode("utf-8")).hexdigest()
        storage_key = f"{project_key}/{path_key}/{result_key}.json"
        lock_key = f"{project_key}/{path_key}"
        with self._project_file_extraction_locks.hold(lock_key):
            try:
                payload = json.loads(self.project_file_extraction_storage.read(storage_key))
                if isinstance(payload, dict) and payload.get("version") == 1:
                    self.project_file_extraction_storage.path_for(storage_key).touch()
                    return payload["result"]
            except (OSError, ValueError, TypeError, KeyError):
                pass

            result = produce()
            successful = isinstance(result, dict) and result.get("ok") is True
            if successful:
                encoded = json.dumps(
                    {"version": 1, "result": result}, ensure_ascii=False,
                ).encode("utf-8")
                self.project_file_extraction_storage.write_key(storage_key, encoded)
                directory = self.project_file_extraction_storage.path_for(f"{project_key}/{path_key}")
                for stale in directory.glob("*.json"):
                    if stale.name != f"{result_key}.json":
                        stale.unlink(missing_ok=True)
            return result

    def supports_text_extraction(self, original_name: str) -> bool:
        return DEFAULT_EXTRACTOR_REGISTRY.supports(original_name)

    def extract_document_content(
        self,
        original_name: str,
        content: bytes,
        ocr_profile: dict[str, object] | None = None,
        *,
        billing_meter: object | None = None,
        office_max_size_mib: int | None = None,
    ) -> tuple[ExtractionResult, str, str | None]:
        """Extract one document using the same parser and optional OCR as attachments."""
        api_key = os.environ.get(str(ocr_profile.get("api_key_env")), "") if ocr_profile else ""
        ocr_error_code = "ocr_credentials_missing" if ocr_profile and not api_key else None
        if original_name.lower().endswith(".pdf") and ocr_profile and api_key:
            reservation = None
            try:
                page_count = len(PdfReader(io.BytesIO(content), strict=False).pages)
                if billing_meter is not None:
                    reservation = billing_meter.reserve_native(
                        "ocr", page_count, provider=str(ocr_profile.get("name") or "configured"),
                        model=str(ocr_profile.get("model") or ""),
                    )
                text, item_count, token_usage = extract_pdf_with_qwen_ocr(
                    base_url=str(ocr_profile["base_url"]),
                    model=str(ocr_profile["model"]),
                    api_key=api_key,
                    filename=original_name,
                    content=content,
                )
                if reservation is not None:
                    if token_usage is None or not reservation.token_pricing_enabled:
                        billing_meter.settle_native(reservation, item_count or page_count, note="PDF OCR 用量")
                    else:
                        billing_meter.settle_tokens(reservation, *token_usage, note="PDF OCR Token 用量")
                    reservation = None
                return ExtractionResult(text=text, item_count=item_count), "qwen3.5-ocr", None
            except Exception as exc:
                if reservation is not None:
                    billing_meter.release(reservation)
                ocr_error_code = str(exc) if str(exc).startswith("ocr_") else "ocr_provider_failed"
        try:
            result = DEFAULT_EXTRACTOR_REGISTRY.extract(
                original_name,
                content,
                office_max_size_mib=(
                    self.store.context_settings().office_document_max_size_mib
                    if office_max_size_mib is None
                    else office_max_size_mib
                ),
            )
        except ValueError as exc:
            if ocr_error_code:
                exc.ocr_error_code = ocr_error_code
            raise
        return result, EXTRACTOR_ID, ocr_error_code

    def transcribe_audio_content(
        self,
        filename: str,
        media_type: str,
        content: bytes,
        profile: dict[str, object],
        api_key: str,
        *,
        source_path: Path | None = None,
        billing_meter: object | None = None,
    ) -> TranscriptionResult:
        """Transcribe audio content with the same provider and billing path as attachments."""
        model = str(profile.get("model") or "")
        reservation = None
        duration_ms = media_duration_milliseconds(source_path) if billing_meter is not None and source_path else 0
        try:
            if billing_meter is not None:
                reservation = billing_meter.reserve_native(
                    "audio", duration_ms, provider=str(profile.get("name") or "configured"), model=model,
                )
            result = transcribe_audio(
                base_url=str(profile.get("base_url") or ""), model=model, api_key=api_key,
                filename=filename, media_type=media_type, content=content,
                language=str(profile.get("language") or ""), protocol=str(profile.get("protocol") or "auto"),
            )
            if reservation is not None:
                if result.token_usage is None or not reservation.token_pricing_enabled:
                    billing_meter.settle_native(reservation, duration_ms, note="语音识别用量")
                else:
                    billing_meter.settle_tokens(reservation, *result.token_usage, note="语音识别 Token 用量")
                reservation = None
            return result
        except Exception:
            if reservation is not None:
                billing_meter.release(reservation)
            raise

    def ensure_text_extraction(
        self,
        attachment: StoredAttachment,
        billing_meter: object | None = None,
        *,
        office_max_size_mib: int | None = None,
    ) -> str | None:
        """Return one persisted extraction, deduplicating concurrent first reads."""

        profile = self.store.active_ocr_profile() if attachment.original_name.lower().endswith(".pdf") else None
        if office_max_size_mib is None:
            office_max_size_mib = self.store.context_settings().office_document_max_size_mib
        profile_key = f":{profile['id']}:{profile['model']}" if profile and os.environ.get(profile["api_key_env"]) else ""
        suffix = Path(attachment.original_name).suffix.lower()
        office_key = f":office-{office_max_size_mib}" if suffix in {".docx", ".xlsx", ".pptx"} else ""
        lock_key = f"{attachment.id}:{attachment.sha256}:{EXTRACTOR_VERSION}{profile_key}{office_key}"
        with self._text_extraction_locks.hold(lock_key):
            return self._ensure_text_extraction(
                attachment, profile, billing_meter=billing_meter,
                office_max_size_mib=office_max_size_mib,
            )

    def _ensure_text_extraction(
        self, attachment: StoredAttachment, ocr_profile: dict[str, object] | None = None,
        *, billing_meter: object | None = None, office_max_size_mib: int,
    ) -> str | None:
        """Return a bounded deterministic extraction, reusing the persisted result."""

        if attachment.media_type.startswith(("image/", "audio/", "video/")):
            return None
        if not DEFAULT_EXTRACTOR_REGISTRY.supports(attachment.original_name):
            return None
        ocr_api_key = os.environ.get(str(ocr_profile.get("api_key_env")), "") if ocr_profile else ""
        ocr_error_code = "ocr_credentials_missing" if ocr_profile and not ocr_api_key else None
        extractor_version = EXTRACTOR_VERSION
        if Path(attachment.original_name).suffix.lower() in {".docx", ".xlsx", ".pptx"}:
            extractor_version = f"{EXTRACTOR_VERSION}-office-{office_max_size_mib}mib"
        if ocr_profile and ocr_api_key:
            config_fingerprint = hashlib.sha256(
                f"qwen3.5-ocr-responses-file-data-v1\n{ocr_profile['id']}\n{ocr_profile['base_url']}\n{ocr_profile['model']}".encode("utf-8")
            ).hexdigest()[:16]
            office_suffix = (
                f"-office-{office_max_size_mib}mib"
                if Path(attachment.original_name).suffix.lower() in {".docx", ".xlsx", ".pptx"}
                else ""
            )
            extractor_version = f"{EXTRACTOR_VERSION}-ocr-{config_fingerprint}{office_suffix}"
        existing = self.store.attachment_extraction(attachment.id, "text", attachment.sha256, extractor_version)
        if existing is not None and existing["status"] == "succeeded" and existing["result_storage_key"]:
            should_retry_ocr = bool(
                ocr_profile
                and ocr_api_key
                and existing["extractor_id"] != "qwen3.5-ocr"
                and str(existing["error_code"] or "").startswith("ocr_")
            )
            if not should_retry_ocr:
                try:
                    payload = json.loads(self.extraction_storage.read(existing["result_storage_key"]))
                    return payload.get("text") if isinstance(payload, dict) else None
                except (OSError, ValueError, TypeError):
                    pass

        timestamp = datetime.now(UTC).isoformat()
        base = {
            "id": existing["id"] if existing else str(uuid4()),
            "attachment_id": attachment.id,
            "conversation_id": attachment.conversation_id,
            "extract_kind": "text",
            "status": "running",
            "input_sha256": attachment.sha256,
            "extractor_id": EXTRACTOR_ID,
            "extractor_version": extractor_version,
            "result_storage_key": None,
            "summary": None,
            "item_count": 0,
            "byte_size": 0,
            "error_code": None,
            "error_message": None,
            "attempt_count": int(existing["attempt_count"] or 0) + 1 if existing else 1,
            "queued_at": existing["queued_at"] if existing else timestamp,
            "started_at": timestamp,
            "finished_at": None,
            "created_at": existing["created_at"] if existing else timestamp,
            "updated_at": timestamp,
        }
        self.store.save_attachment_extraction(base)
        try:
            content = self.read(attachment.storage_key)
            result, extractor_id, ocr_error_code = self.extract_document_content(
                attachment.original_name, content, ocr_profile, billing_meter=billing_meter,
                office_max_size_mib=office_max_size_mib,
            )
            storage_key = f"{attachment.id}/text/{extractor_version}/result.json"
            payload = json.dumps(
                {"text": result.text, "item_count": result.item_count, "source_sha256": attachment.sha256},
                ensure_ascii=False,
            ).encode("utf-8")
            self.extraction_storage.write_key(storage_key, payload)
            base.update(
                status="succeeded", result_storage_key=storage_key, summary=result.text[:1000], extractor_id=extractor_id,
                item_count=result.item_count, byte_size=len(payload), finished_at=datetime.now(UTC).isoformat(),
                updated_at=datetime.now(UTC).isoformat(), error_code=ocr_error_code, error_message=ocr_error_code,
            )
            self.store.save_attachment_extraction(base)
            return result.text
        except ValueError as exc:
            error_code = getattr(exc, "ocr_error_code", None) or ocr_error_code or str(exc)
            base.update(
                status="failed", error_code=error_code, error_message=error_code,
                finished_at=datetime.now(UTC).isoformat(), updated_at=datetime.now(UTC).isoformat(),
            )
            self.store.save_attachment_extraction(base)
            return None
        except Exception as exc:
            base.update(
                status="failed", error_code="result_storage_failed", error_message=type(exc).__name__,
                finished_at=datetime.now(UTC).isoformat(), updated_at=datetime.now(UTC).isoformat(),
            )
            self.store.save_attachment_extraction(base)
            return None

    def ensure_audio_transcription(
        self,
        attachment: StoredAttachment,
        profile: dict[str, object] | None = None,
        api_key: str = "",
        billing_meter: object | None = None,
    ) -> dict[str, object]:
        """Serialize transcription attempts for the same attachment and profile."""

        model = str(profile.get("model") or "").strip() if profile else ""
        fingerprint = hashlib.sha256(
            f"{profile.get('id', '') if profile else 'cached'}\n"
            f"{profile.get('base_url', '') if profile else ''}\n{model}\n"
            f"{profile.get('language', '') if profile else ''}\n"
            f"{profile.get('protocol', 'auto') if profile else 'cached'}".encode("utf-8")
        ).hexdigest()[:20]
        lock_key = f"{attachment.id}:{fingerprint}"
        with self._transcription_locks.hold(lock_key):
            return self._ensure_audio_transcription(attachment, profile, api_key, billing_meter=billing_meter)

    def _ensure_audio_transcription(
        self,
        attachment: StoredAttachment,
        profile: dict[str, object] | None = None,
        api_key: str = "",
        *, billing_meter: object | None = None,
    ) -> dict[str, object]:
        """Read or create a persisted transcript for one audio attachment."""

        if media_kind_for_name(attachment.original_name) != "audio":
            return {"ok": False, "error": {"code": "unsupported_format", "message": "Only audio attachments can be transcribed."}}
        if profile is None:
            saved = self.store.latest_attachment_extraction(attachment.id, "transcript", attachment.sha256)
            if saved is not None:
                try:
                    payload = json.loads(self.extraction_storage.read(saved["result_storage_key"]))
                    if isinstance(payload, dict) and isinstance(payload.get("text"), str):
                        return {"ok": True, "cached": True, **payload}
                except (OSError, ValueError, TypeError):
                    pass
            return {"ok": False, "error": {"code": "no_active_transcription_profile", "message": "No active audio transcription model is configured."}}
        model = str(profile.get("model") or "").strip()
        transcriber_fingerprint = hashlib.sha256(
            f"{profile.get('id', '')}\n{profile.get('base_url', '')}\n{model}\n{profile.get('language', '')}\n{profile.get('protocol', 'auto')}".encode("utf-8")
        ).hexdigest()[:20]
        version = f"{TRANSCRIBER_VERSION}:{transcriber_fingerprint}"
        saved = self.store.attachment_extraction(attachment.id, "transcript", attachment.sha256, version)
        if saved is not None and saved["result_storage_key"]:
            try:
                payload = json.loads(self.extraction_storage.read(saved["result_storage_key"]))
                if isinstance(payload, dict) and isinstance(payload.get("text"), str):
                    return {"ok": True, "cached": True, **payload}
            except (OSError, ValueError, TypeError):
                pass
        existing = saved
        timestamp = datetime.now(UTC).isoformat()
        base = {
            "id": existing["id"] if existing else str(uuid4()),
            "attachment_id": attachment.id,
            "conversation_id": attachment.conversation_id,
            "extract_kind": "transcript",
            "status": "running",
            "input_sha256": attachment.sha256,
            "extractor_id": TRANSCRIBER_ID,
            "extractor_version": version,
            "result_storage_key": None,
            "summary": None,
            "item_count": 0,
            "byte_size": 0,
            "error_code": None,
            "error_message": None,
            "attempt_count": int(existing["attempt_count"] or 0) + 1 if existing else 1,
            "queued_at": existing["queued_at"] if existing else timestamp,
            "started_at": timestamp,
            "finished_at": None,
            "created_at": existing["created_at"] if existing else timestamp,
            "updated_at": timestamp,
        }
        self.store.save_attachment_extraction(base)
        try:
            source_path = self.storage.path_for(attachment.storage_key)
            result = self.transcribe_audio_content(
                attachment.original_name, attachment.media_type, self.read(attachment.storage_key),
                profile, api_key, source_path=source_path, billing_meter=billing_meter,
            )
            payload = {"text": result.text, "segments": result.segments, "model": result.model or model, "source_sha256": attachment.sha256}
            storage_key = f"{attachment.id}/transcript/{version.replace(':', '_')}/result.json"
            encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.extraction_storage.write_key(storage_key, encoded)
            base.update(
                status="succeeded", result_storage_key=storage_key, summary=result.text[:1000],
                item_count=len(result.segments) or 1, byte_size=len(encoded),
                finished_at=datetime.now(UTC).isoformat(), updated_at=datetime.now(UTC).isoformat(),
            )
            self.store.save_attachment_extraction(base)
            return {"ok": True, "cached": False, **payload}
        except RuntimeError as exc:
            base.update(status="failed", error_code=str(exc), error_message=str(exc), finished_at=datetime.now(UTC).isoformat(), updated_at=datetime.now(UTC).isoformat())
            self.store.save_attachment_extraction(base)
            return {"ok": False, "error": {"code": str(exc), "message": "Remote transcription failed."}}
        except Exception as exc:
            base.update(status="failed", error_code="result_storage_failed", error_message=type(exc).__name__, finished_at=datetime.now(UTC).isoformat(), updated_at=datetime.now(UTC).isoformat())
            self.store.save_attachment_extraction(base)
            return {"ok": False, "error": {"code": "result_storage_failed", "message": "Transcript could not be saved."}}

    def ensure_video_audio_transcription(
        self,
        attachment: StoredAttachment,
        profile: dict[str, object] | None = None,
        api_key: str = "",
        *,
        start_seconds: float = 0.0,
        end_seconds: float | None = None,
        billing_meter: object | None = None,
    ) -> dict[str, object]:
        """Extract and persist a video's audio transcript for a bounded time range."""

        if media_kind_for_name(attachment.original_name) != "video":
            return {"ok": False, "error": {"code": "unsupported_format", "message": "Only video attachments have embedded audio."}}
        try:
            start_seconds, end_seconds = validate_video_time_range(start_seconds, end_seconds)
        except ValueError as exc:
            return {"ok": False, "error": {"code": str(exc), "message": "Invalid or excessive video time range."}}
        fingerprint = hashlib.sha256(
            f"{profile.get('id', '') if profile else 'cached'}\n"
            f"{profile.get('base_url', '') if profile else ''}\n"
            f"{profile.get('model', '') if profile else ''}\n"
            f"{profile.get('language', '') if profile else ''}\n"
            f"{profile.get('protocol', 'auto') if profile else 'cached'}\n"
            f"{max(0.0, start_seconds):.3f}\n{end_seconds}\nvideo-audio-1".encode("utf-8")
        ).hexdigest()[:20]
        lock_key = f"{attachment.id}:video-audio:{fingerprint}"
        with self._transcription_locks.hold(lock_key):
            return self._ensure_video_audio_transcription(
                attachment, profile, api_key, start_seconds=start_seconds,
                end_seconds=end_seconds, fingerprint=fingerprint, billing_meter=billing_meter,
            )

    def transcribe_video_audio_content(
        self,
        content: bytes,
        filename: str,
        profile: dict[str, object] | None,
        api_key: str,
        *,
        start_seconds: float = 0.0,
        end_seconds: float | None = None,
        billing_meter: object | None = None,
    ) -> dict[str, object]:
        """Transcribe a video's audio with the shared attachment pipeline."""
        if profile is None:
            return {"ok": False, "error": {"code": "no_active_transcription_profile", "message": "No active audio transcription model is configured."}}
        audio = extract_video_audio(content, filename, start_seconds=start_seconds, end_seconds=end_seconds)
        if audio is None:
            return {"ok": False, "error": {"code": "no_audio_track", "message": "Video has no readable audio track."}}
        model = str(profile.get("model") or "")
        reservation = None
        try:
            if billing_meter is not None:
                import wave
                with wave.open(io.BytesIO(audio), "rb") as audio_file:
                    duration_ms = int(audio_file.getnframes() * 1000 / max(audio_file.getframerate(), 1) + 0.999)
                reservation = billing_meter.reserve_native(
                    "audio", duration_ms, provider=str(profile.get("name") or "configured"), model=model,
                )
            result = transcribe_audio(
                base_url=str(profile.get("base_url") or ""), model=model,
                api_key=api_key, filename=f"{Path(filename).stem}.wav",
                media_type="audio/wav", content=audio,
                language=str(profile.get("language") or ""), protocol=str(profile.get("protocol") or "auto"),
            )
            if reservation is not None:
                if result.token_usage is None or not reservation.token_pricing_enabled:
                    billing_meter.settle_native(reservation, duration_ms, note="视频音轨转写用量")
                else:
                    billing_meter.settle_tokens(reservation, *result.token_usage, note="视频音轨转写 Token 用量")
                reservation = None
            return {
                "ok": True, "text": result.text, "segments": result.segments,
                "model": result.model or model, "start_seconds": start_seconds,
                "end_seconds": end_seconds,
            }
        except Exception:
            if reservation is not None:
                billing_meter.release(reservation)
            raise

    def understand_video_content(
        self,
        content: bytes,
        filename: str,
        profile: dict[str, object] | None,
        api_key: str,
        *,
        prompt: str,
        start_seconds: float = 0.0,
        end_seconds: float | None = None,
        max_frames: int = 24,
        billing_meter: object | None = None,
    ) -> dict[str, object]:
        """Run the shared video-understanding pipeline for any file source."""
        if profile is None:
            return {"ok": False, "error": {"code": "no_active_video_profile", "message": "No active video understanding model is configured."}}
        audio_profile = self.store.active_audio_transcription_profile()
        audio_api_key = os.environ.get(str(audio_profile.get("api_key_env")), "") if audio_profile else ""
        try:
            audio_result = self.transcribe_video_audio_content(
                content, filename, audio_profile, audio_api_key,
                start_seconds=start_seconds, end_seconds=end_seconds, billing_meter=billing_meter,
            )
        except Exception as exc:
            audio_result = {"ok": False, "error": {"code": str(exc) or "video_audio_transcription_failed"}}
        reservation = None
        model = str(profile.get("model") or "").strip()
        try:
            if billing_meter is not None:
                reservation = billing_meter.reserve_native(
                    "video", max_frames, provider=str(profile.get("name") or "configured"), model=model,
                )
            result = understand_video(
                base_url=str(profile.get("base_url") or ""), model=model, api_key=api_key,
                request_protocol=str(profile.get("request_protocol") or "chat_completions"),
                filename=filename, content=content, prompt=prompt,
                start_seconds=start_seconds, end_seconds=end_seconds, max_frames=max_frames,
                audio_transcript=str(audio_result.get("text") or "") if audio_result.get("ok") else "",
            )
            if reservation is not None:
                input_tokens = result.get("input_tokens")
                output_tokens = result.get("output_tokens")
                if isinstance(input_tokens, int) and isinstance(output_tokens, int) and reservation.token_pricing_enabled:
                    billing_meter.settle_tokens(reservation, input_tokens, output_tokens, note="视频理解 Token 用量")
                else:
                    billing_meter.settle_native(reservation, int(result.get("frame_count") or 0), note="视频视觉理解用量")
                reservation = None
            return {
                "ok": True, **result,
                "source_sha256": hashlib.sha256(content).hexdigest(),
                "audio_status": {"ok": True, "cached": False} if audio_result.get("ok") else audio_result.get("error"),
            }
        except Exception:
            if reservation is not None:
                billing_meter.release(reservation)
            raise

    def _ensure_video_audio_transcription(
        self,
        attachment: StoredAttachment,
        profile: dict[str, object] | None,
        api_key: str,
        *,
        start_seconds: float,
        end_seconds: float | None,
        fingerprint: str,
        billing_meter: object | None = None,
    ) -> dict[str, object]:
        version = f"{TRANSCRIBER_VERSION}:video:{fingerprint}"
        if profile is None:
            saved = self.store.latest_attachment_extraction(attachment.id, "video_transcript", attachment.sha256)
            if saved is not None and saved["result_storage_key"]:
                try:
                    payload = json.loads(self.extraction_storage.read(saved["result_storage_key"]))
                    cached_start = payload.get("start_seconds") if isinstance(payload, dict) else None
                    cached_end = payload.get("end_seconds") if isinstance(payload, dict) else None
                    same_start = isinstance(cached_start, (int, float)) and abs(float(cached_start) - max(0.0, start_seconds)) < 0.001
                    same_end = (
                        (cached_end is None and end_seconds is None)
                        or (
                            isinstance(cached_end, (int, float)) and end_seconds is not None
                            and abs(float(cached_end) - float(end_seconds)) < 0.001
                        )
                    )
                    if isinstance(payload, dict) and isinstance(payload.get("text"), str) and same_start and same_end:
                        return {"ok": True, "cached": True, **payload}
                except (OSError, ValueError, TypeError):
                    pass
            return {"ok": False, "error": {"code": "no_active_transcription_profile", "message": "No active audio transcription model is configured."}}

        saved = self.store.attachment_extraction(attachment.id, "video_transcript", attachment.sha256, version)
        if saved is not None and saved["result_storage_key"]:
            try:
                payload = json.loads(self.extraction_storage.read(saved["result_storage_key"])
                )
                if isinstance(payload, dict) and isinstance(payload.get("text"), str):
                    return {"ok": True, "cached": True, **payload}
            except (OSError, ValueError, TypeError):
                pass

        timestamp = datetime.now(UTC).isoformat()
        base = {
            "id": saved["id"] if saved else str(uuid4()), "attachment_id": attachment.id,
            "conversation_id": attachment.conversation_id, "extract_kind": "video_transcript",
            "status": "running", "input_sha256": attachment.sha256,
            "extractor_id": TRANSCRIBER_ID, "extractor_version": version,
            "result_storage_key": None, "summary": None, "item_count": 0,
            "byte_size": 0, "error_code": None, "error_message": None,
            "attempt_count": int(saved["attempt_count"] or 0) + 1 if saved else 1,
            "queued_at": saved["queued_at"] if saved else timestamp, "started_at": timestamp,
            "finished_at": None, "created_at": saved["created_at"] if saved else timestamp,
            "updated_at": timestamp,
        }
        self.store.save_attachment_extraction(base)
        try:
            result = self.transcribe_video_audio_content(
                self.read(attachment.storage_key), attachment.original_name, profile, api_key,
                start_seconds=start_seconds, end_seconds=end_seconds,
                billing_meter=billing_meter,
            )
            if not result.get("ok"):
                error = result.get("error")
                raise RuntimeError(str(error.get("code") if isinstance(error, dict) else "transcription_failed"))
            payload = {
                "text": result["text"], "segments": result["segments"],
                "model": result["model"],
                "source_sha256": attachment.sha256, "start_seconds": start_seconds,
                "end_seconds": end_seconds,
            }
            storage_key = f"{attachment.id}/video-transcript/{fingerprint}/result.json"
            encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.extraction_storage.write_key(storage_key, encoded)
            base.update(
                status="succeeded", result_storage_key=storage_key, summary=str(result["text"])[:1000],
                item_count=len(result["segments"]) or 1, byte_size=len(encoded),
                finished_at=datetime.now(UTC).isoformat(), updated_at=datetime.now(UTC).isoformat(),
            )
            self.store.save_attachment_extraction(base)
            return {"ok": True, "cached": False, **payload}
        except RuntimeError as exc:
            base.update(status="failed", error_code=str(exc), error_message=str(exc),
                        finished_at=datetime.now(UTC).isoformat(), updated_at=datetime.now(UTC).isoformat())
            self.store.save_attachment_extraction(base)
            message = "Video has no readable audio track." if str(exc) == "no_audio_track" else "Remote transcription failed."
            return {"ok": False, "error": {"code": str(exc), "message": message}}
        except Exception as exc:
            base.update(status="failed", error_code="result_storage_failed", error_message=type(exc).__name__,
                        finished_at=datetime.now(UTC).isoformat(), updated_at=datetime.now(UTC).isoformat())
            self.store.save_attachment_extraction(base)
            return {"ok": False, "error": {"code": "result_storage_failed", "message": "Video transcript could not be saved."}}

    def ensure_video_understanding(
        self,
        attachment: StoredAttachment,
        profile: dict[str, object] | None = None,
        api_key: str = "",
        *,
        prompt: str,
        start_seconds: float = 0.0,
        end_seconds: float | None = None,
        max_frames: int = 24,
        billing_meter: object | None = None,
    ) -> dict[str, object]:
        """Read or create a persisted, time-bounded video understanding result."""

        if media_kind_for_name(attachment.original_name) != "video":
            return {"ok": False, "error": {"code": "unsupported_format", "message": "Only video attachments can be understood."}}
        try:
            start_seconds, end_seconds = validate_video_time_range(start_seconds, end_seconds)
        except ValueError as exc:
            return {"ok": False, "error": {"code": str(exc), "message": "Invalid or excessive video time range."}}
        if profile is None:
            saved = self.store.latest_attachment_extraction(attachment.id, "video_understanding", attachment.sha256)
            if saved is not None and saved["result_storage_key"]:
                try:
                    payload = json.loads(self.extraction_storage.read(saved["result_storage_key"]))
                    if isinstance(payload, dict) and isinstance(payload.get("text"), str):
                        return {"ok": True, "cached": True, **payload}
                except (OSError, ValueError, TypeError):
                    pass
            return {"ok": False, "error": {"code": "no_active_video_profile", "message": "No active video understanding model is configured."}}
        model = str(profile.get("model") or "").strip()
        audio_profile = self.store.active_audio_transcription_profile()
        audio_fingerprint = hashlib.sha256(
            f"{audio_profile.get('id', '') if audio_profile else 'none'}\n"
            f"{audio_profile.get('base_url', '') if audio_profile else ''}\n"
            f"{audio_profile.get('model', '') if audio_profile else ''}\n"
            f"{audio_profile.get('language', '') if audio_profile else ''}\n"
            f"{audio_profile.get('protocol', 'auto') if audio_profile else 'none'}".encode("utf-8")
        ).hexdigest()[:16]
        fingerprint = hashlib.sha256(
            (
                f"{profile.get('id', '')}\n{profile.get('base_url', '')}\n{model}\n"
                f"{profile.get('request_protocol', 'chat_completions')}\n"
                f"{start_seconds:.3f}\n{end_seconds}\n{max_frames}\n{prompt}\n{audio_fingerprint}"
            ).encode("utf-8")
        ).hexdigest()[:20]
        version = f"video:{fingerprint}"
        lock_key = f"{attachment.id}:{version}"
        with self._video_locks.hold(lock_key):
            saved = self.store.attachment_extraction(attachment.id, "video_understanding", attachment.sha256, version)
            if saved is not None and saved["result_storage_key"]:
                try:
                    payload = json.loads(self.extraction_storage.read(saved["result_storage_key"]))
                    if isinstance(payload, dict) and isinstance(payload.get("text"), str):
                        return {"ok": True, "cached": True, **payload}
                except (OSError, ValueError, TypeError):
                    pass
            timestamp = datetime.now(UTC).isoformat()
            base = {
                "id": saved["id"] if saved else str(uuid4()), "attachment_id": attachment.id,
                "conversation_id": attachment.conversation_id, "extract_kind": "video_understanding",
                "status": "running", "input_sha256": attachment.sha256, "extractor_id": "remote-video-understanding",
                "extractor_version": version, "result_storage_key": None, "summary": None, "item_count": 0,
                "byte_size": 0, "error_code": None, "error_message": None,
                "attempt_count": int(saved["attempt_count"] or 0) + 1 if saved else 1,
                "queued_at": saved["queued_at"] if saved else timestamp, "started_at": timestamp,
                "finished_at": None, "created_at": saved["created_at"] if saved else timestamp, "updated_at": timestamp,
            }
            self.store.save_attachment_extraction(base)
            try:
                result = self.understand_video_content(
                    self.read(attachment.storage_key), attachment.original_name,
                    profile, api_key, prompt=prompt,
                    start_seconds=start_seconds, end_seconds=end_seconds,
                    max_frames=max_frames, billing_meter=billing_meter,
                )
                payload = {
                    **result,
                    "source_sha256": attachment.sha256,
                    "prompt": prompt,
                }
                storage_key = f"{attachment.id}/video/{fingerprint}/result.json"
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.extraction_storage.write_key(storage_key, encoded)
                base.update(status="succeeded", result_storage_key=storage_key, summary=str(result["text"])[:1000],
                            item_count=int(result.get("frame_count") or 1), byte_size=len(encoded),
                            finished_at=datetime.now(UTC).isoformat(), updated_at=datetime.now(UTC).isoformat())
                self.store.save_attachment_extraction(base)
                return {"ok": True, "cached": False, **payload}
            except RuntimeError as exc:
                base.update(status="failed", error_code=str(exc), error_message=str(exc), finished_at=datetime.now(UTC).isoformat(), updated_at=datetime.now(UTC).isoformat())
                self.store.save_attachment_extraction(base)
                return {"ok": False, "error": {"code": str(exc), "message": "Remote video understanding failed."}}
            except Exception as exc:
                base.update(status="failed", error_code="result_storage_failed", error_message=type(exc).__name__, finished_at=datetime.now(UTC).isoformat(), updated_at=datetime.now(UTC).isoformat())
                self.store.save_attachment_extraction(base)
                return {"ok": False, "error": {"code": "result_storage_failed", "message": "Video understanding result could not be saved."}}

    def remove_conversation_files(self, conversation_id: str) -> None:
        for storage_key in self.store.attachment_storage_keys_for_conversation(conversation_id):
            self.storage.delete(storage_key)
        for storage_key in self.store.attachment_extraction_storage_keys_for_conversation(conversation_id):
            self.extraction_storage.delete(storage_key)

    def remove_project_files(self, project_id: str) -> None:
        for storage_key in self.store.attachment_storage_keys_for_project(project_id):
            self.storage.delete(storage_key)
        for storage_key in self.store.attachment_extraction_storage_keys_for_project(project_id):
            self.extraction_storage.delete(storage_key)

    def cleanup_drafts(self, max_age: timedelta = timedelta(days=1)) -> int:
        with self._draft_cleanup_lock:
            return self._cleanup_drafts(max_age)

    def cleanup_drafts_if_due(
        self,
        max_age: timedelta = timedelta(days=1),
        *,
        interval_seconds: int = _DRAFT_CLEANUP_INTERVAL_SECONDS,
    ) -> int:
        """Clean expired drafts at startup and at most once per Runtime interval."""

        with self._draft_cleanup_lock:
            now = time.monotonic()
            if now - self._last_draft_cleanup < interval_seconds:
                return 0
            count = self._cleanup_drafts(max_age)
            self._last_draft_cleanup = now
            return count

    def _cleanup_drafts(self, max_age: timedelta) -> int:
        cutoff = datetime.now(UTC) - max_age
        expired = self.store.expired_draft_attachments(cutoff)
        for attachment in expired:
            self.storage.delete(attachment.storage_key)
            for key in self.store.attachment_extraction_storage_keys_for_conversation(attachment.conversation_id):
                if key.startswith(f"{attachment.id}/"):
                    self.extraction_storage.delete(key)
        self.store.delete_attachments([attachment.id for attachment in expired])
        return len(expired)

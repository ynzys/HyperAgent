from __future__ import annotations

import csv
import html
import io
import json
import re
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable

from pypdf import PdfReader
from docx import Document
from openpyxl import load_workbook
from pptx import Presentation

from ..models import DEFAULT_OFFICE_DOCUMENT_MAX_SIZE_MIB


EXTRACTOR_ID = "builtin-text"
EXTRACTOR_VERSION = "3"
MAX_INPUT_BYTES = 20 * 1024 * 1024
MAX_OFFICE_DOCUMENT_SIZE_MIB = DEFAULT_OFFICE_DOCUMENT_MAX_SIZE_MIB
MAX_OUTPUT_CHARS = 200_000
MAX_PDF_OUTPUT_CHARS = 2_000_000
MAX_OFFICE_OUTPUT_CHARS = 1_000_000
MAX_CSV_ROWS = 5_000
MAX_OFFICE_ITEMS = 20_000
MAX_PDF_PAGES = 500
MAX_PARSE_SECONDS = 30.0


class _ParseTimeout(ValueError):
    pass

_TEXT_SUFFIXES = {".txt", ".md", ".json", ".csv", ".html", ".htm"}
_PDF_SUFFIXES = {".pdf"}
_OFFICE_SUFFIXES = {".docx", ".xlsx", ".pptx"}
_SUPPORTED_SUFFIXES = _TEXT_SUFFIXES | _PDF_SUFFIXES | _OFFICE_SUFFIXES


@dataclass(frozen=True)
class ExtractionResult:
    text: str
    item_count: int


@dataclass(frozen=True)
class ExtractionDocument:
    """Stable, source-independent representation of one parsed attachment."""

    original_name: str
    extract_kind: str
    extractor_id: str
    extractor_version: str
    text: str
    item_count: int


@dataclass(frozen=True)
class ContextBlock:
    """A bounded block that can be selected for one model request."""

    attachment_id: str
    original_name: str
    media_type: str
    text: str


class ExtractorRegistry:
    def __init__(self) -> None:
        self._extractors: dict[str, Callable[..., ExtractionResult]] = {}

    def register(self, suffixes: set[str], extractor: Callable[..., ExtractionResult]) -> None:
        for suffix in suffixes:
            self._extractors[suffix.lower()] = extractor

    def supports(self, original_name: str) -> bool:
        return Path(original_name).suffix.lower() in self._extractors

    def extract(
        self,
        original_name: str,
        content: bytes,
        *,
        office_max_size_mib: int | None = None,
    ) -> ExtractionDocument:
        suffix = Path(original_name).suffix.lower()
        extractor = self._extractors.get(suffix)
        if extractor is None:
            raise ValueError("unsupported_format")
        if suffix in _OFFICE_SUFFIXES:
            result = extractor(
                original_name,
                content,
                office_max_size_mib=(
                    MAX_OFFICE_DOCUMENT_SIZE_MIB
                    if office_max_size_mib is None
                    else office_max_size_mib
                ),
            )
        else:
            result = extractor(original_name, content)
        return ExtractionDocument(
            original_name=original_name,
            extract_kind="text",
            extractor_id=EXTRACTOR_ID,
            extractor_version=EXTRACTOR_VERSION,
            text=result.text,
            item_count=result.item_count,
        )


class _HTMLTextParser(HTMLParser):
    _HIDDEN_TAGS = {"script", "style", "noscript", "template", "svg"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._hidden_depth = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.lower() in self._HIDDEN_TAGS:
            self._hidden_depth += 1
        elif tag.lower() in {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "section"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in self._HIDDEN_TAGS and self._hidden_depth:
            self._hidden_depth -= 1
        elif tag.lower() in {"p", "div", "li", "tr", "section"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden_depth:
            self.parts.append(data)


def extract_text_attachment(
    original_name: str,
    content: bytes,
    *,
    office_max_size_mib: int = MAX_OFFICE_DOCUMENT_SIZE_MIB,
) -> ExtractionResult:
    deadline = time.monotonic() + MAX_PARSE_SECONDS
    suffix = Path(original_name).suffix.lower()
    if suffix not in _SUPPORTED_SUFFIXES:
        raise ValueError("unsupported_format")
    if suffix in _OFFICE_SUFFIXES and len(content) > office_max_size_mib * 1024 * 1024:
        raise ValueError("resource_limit")
    if suffix not in _OFFICE_SUFFIXES and len(content) > MAX_INPUT_BYTES:
        raise ValueError("resource_limit")
    if suffix in _PDF_SUFFIXES:
        return _extract_pdf(content, deadline)
    if suffix in _OFFICE_SUFFIXES:
        return _extract_office(suffix, content, deadline)
    try:
        source = content.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError("invalid_encoding") from exc
    if "\x00" in source:
        raise ValueError("invalid_encoding")

    if suffix in {".txt", ".md"}:
        _check_parse_deadline(deadline)
        result = source.strip()
        count = len(result.splitlines())
    elif suffix == ".json":
        _check_parse_deadline(deadline)
        try:
            parsed = json.loads(source)
        except (json.JSONDecodeError, RecursionError) as exc:
            raise ValueError("corrupt_document") from exc
        result = json.dumps(parsed, ensure_ascii=False, indent=2)
        count = 1 if not isinstance(parsed, (dict, list)) else len(parsed)
    elif suffix == ".csv":
        result, count = _extract_csv(source, deadline)
    else:
        _check_parse_deadline(deadline)
        parser = _HTMLTextParser()
        try:
            parser.feed(source)
            parser.close()
        except Exception as exc:
            raise ValueError("corrupt_document") from exc
        result = html.unescape("".join(parser.parts))
        result = re.sub(r"[ \t\r\f\v]+", " ", result)
        result = re.sub(r" *\n *", "\n", result).strip()
        count = len(result.splitlines())

    if len(result) > MAX_OUTPUT_CHARS:
        result = result[:MAX_OUTPUT_CHARS].rstrip() + "\n[内容已截断：达到单个附件的读取上限]"
    return ExtractionResult(text=result, item_count=count)


def _check_parse_deadline(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise _ParseTimeout("parse_timeout")


def _extract_pdf(content: bytes, deadline: float) -> ExtractionResult:
    """Extract the PDF text layer while preserving page boundaries."""

    try:
        _check_parse_deadline(deadline)
        reader = PdfReader(io.BytesIO(content), strict=False)
    except _ParseTimeout:
        raise
    except Exception as exc:
        raise ValueError("corrupt_document") from exc
    if reader.is_encrypted:
        raise ValueError("encrypted_document")
    if len(reader.pages) > MAX_PDF_PAGES:
        raise ValueError("resource_limit")

    pages: list[str] = []
    for page_number, page in enumerate(reader.pages, start=1):
        _check_parse_deadline(deadline)
        try:
            page_text = (page.extract_text() or "").replace("\x00", "").strip()
        except Exception as exc:
            raise ValueError("corrupt_document") from exc
        if page_text:
            pages.append(f"[page {page_number}]\n{page_text}")
    if not pages:
        raise ValueError("no_text_layer")

    result = "\n\n".join(pages)
    if len(result) > MAX_PDF_OUTPUT_CHARS:
        result = result[:MAX_PDF_OUTPUT_CHARS].rstrip() + "\n[内容已截断：达到 PDF 提取上限]"
    return ExtractionResult(text=result, item_count=len(reader.pages))


def _extract_office(suffix: str, content: bytes, deadline: float) -> ExtractionResult:
    """Extract OOXML text with bounded, read-only traversal and stable locators."""

    try:
        _check_parse_deadline(deadline)
        if suffix == ".docx":
            document = Document(io.BytesIO(content))
            blocks: list[str] = []
            item_count = 0
            for index, paragraph in enumerate(document.paragraphs, start=1):
                _check_parse_deadline(deadline)
                value = paragraph.text.strip()
                if value:
                    blocks.append(f"[paragraph {index}]\n{value}")
                    item_count += 1
                    if item_count >= MAX_OFFICE_ITEMS:
                        break
            if item_count < MAX_OFFICE_ITEMS:
                for table_index, table in enumerate(document.tables, start=1):
                    rows = []
                    for row in table.rows:
                        _check_parse_deadline(deadline)
                        rows.append("\t".join(cell.text.replace("\n", " ").strip() for cell in row.cells))
                        item_count += 1
                        if item_count >= MAX_OFFICE_ITEMS:
                            break
                    if rows:
                        blocks.append(f"[table {table_index}]\n" + "\n".join(rows))
                    if item_count >= MAX_OFFICE_ITEMS:
                        break
        elif suffix == ".xlsx":
            _check_parse_deadline(deadline)
            workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            blocks = []
            item_count = 0
            try:
                for worksheet in workbook.worksheets:
                    _check_parse_deadline(deadline)
                    rows = []
                    for row_number, row in enumerate(worksheet.iter_rows(values_only=True), start=1):
                        _check_parse_deadline(deadline)
                        values = "\t".join("" if value is None else str(value).replace("\n", " ") for value in row)
                        if values.strip():
                            rows.append(f"row {row_number}: {values}")
                            item_count += 1
                        if item_count >= MAX_OFFICE_ITEMS:
                            break
                    if rows:
                        blocks.append(f"[sheet {worksheet.title}]\n" + "\n".join(rows))
                    if item_count >= MAX_OFFICE_ITEMS:
                        break
            finally:
                workbook.close()
        else:
            _check_parse_deadline(deadline)
            presentation = Presentation(io.BytesIO(content))
            blocks = []
            item_count = 0
            for slide_number, slide in enumerate(presentation.slides, start=1):
                _check_parse_deadline(deadline)
                texts = [shape.text.strip() for shape in slide.shapes if hasattr(shape, "text") and shape.text.strip()]
                if texts:
                    blocks.append(f"[slide {slide_number}]\n" + "\n".join(texts))
                    item_count += len(texts)
                if item_count >= MAX_OFFICE_ITEMS:
                    break
    except _ParseTimeout:
        raise
    except Exception as exc:
        raise ValueError("corrupt_document") from exc

    if not blocks:
        raise ValueError("no_text_layer")
    result = "\n\n".join(blocks)
    if len(result) > MAX_OFFICE_OUTPUT_CHARS:
        result = result[:MAX_OFFICE_OUTPUT_CHARS].rstrip() + "\n[内容已截断：达到 Office 提取上限]"
    return ExtractionResult(text=result, item_count=item_count)


def _extract_csv(source: str, deadline: float) -> tuple[str, int]:
    rows: list[list[str]] = []
    try:
        reader = csv.reader(io.StringIO(source, newline=""), strict=True)
        for row in reader:
            _check_parse_deadline(deadline)
            rows.append(row)
            if len(rows) >= MAX_CSV_ROWS:
                break
    except csv.Error as exc:
        raise ValueError("corrupt_document") from exc
    if not rows:
        return "", 0
    normalized_rows = [
        "\t".join(cell.replace("\r", " ").replace("\n", " ") for cell in row)
        for row in rows
    ]
    result = "columns: " + normalized_rows[0] + "\n" + "\n".join(
        f"row {index}: {row}" for index, row in enumerate(normalized_rows[1:], start=1)
    )
    if len(rows) == MAX_CSV_ROWS:
        result += "\n[后续行已省略：达到单个附件的读取上限]"
    return result, len(rows)


DEFAULT_EXTRACTOR_REGISTRY = ExtractorRegistry()
DEFAULT_EXTRACTOR_REGISTRY.register(_SUPPORTED_SUFFIXES, extract_text_attachment)

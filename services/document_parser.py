"""Unified local document parser for PDF, Office (DOCX/XLSX/PPTX), CSV, text, and code files."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Dict, List


TEXT_AND_CODE_EXTS = {
    ".txt", ".md", ".markdown", ".rst", ".log", ".ini", ".cfg", ".conf", ".toml",
    ".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".html", ".htm", ".css", ".scss", ".json", ".jsonl", ".yaml", ".yml",
    ".xml", ".sql", ".sh", ".bash", ".ps1", ".bat", ".cmd",
    ".c", ".h", ".cpp", ".hpp", ".cc", ".cs", ".java", ".kt", ".go", ".rs",
    ".rb", ".php", ".r", ".swift", ".dart", ".lua",
}

SUPPORTED_DOCUMENT_EXTS = TEXT_AND_CODE_EXTS | {".pdf", ".docx", ".xlsx", ".xlsm", ".pptx", ".csv"}

MAX_INDEXABLE_BYTES = 10 * 1024 * 1024  # 10 MB safety cap


@dataclass
class DocumentSection:
    text: str
    metadata: Dict[str, object] = field(default_factory=dict)


@dataclass
class ParsedDocument:
    path: str
    title: str
    file_type: str
    sections: List[DocumentSection] = field(default_factory=list)
    error: str = ""

    @property
    def full_text(self) -> str:
        return "\n\n".join(s.text for s in self.sections if s.text.strip())


def is_supported_document(path: str) -> bool:
    return Path(path).suffix.lower() in SUPPORTED_DOCUMENT_EXTS


def parse_document(path: str, max_chars: int = 250_000) -> ParsedDocument:
    """
    Extract text and structural metadata (page, sheet, slide) from a local file.
    Never raises on malformed/unreadable files; returns ParsedDocument with `.error`.
    """
    p = Path(path)
    title = p.name
    ext = p.suffix.lower()

    if not p.exists() or not p.is_file():
        return ParsedDocument(path=str(p), title=title, file_type=ext or "unknown", error="File not found.")

    try:
        size = p.stat().st_size
    except OSError as exc:
        return ParsedDocument(path=str(p), title=title, file_type=ext, error=f"Cannot stat file: {exc}")

    if size > MAX_INDEXABLE_BYTES:
        return ParsedDocument(
            path=str(p),
            title=title,
            file_type=ext,
            error=f"File exceeds {MAX_INDEXABLE_BYTES // (1024 * 1024)} MB limit.",
        )

    try:
        if ext == ".pdf":
            return _parse_pdf(p, max_chars)
        if ext == ".docx":
            return _parse_docx(p, max_chars)
        if ext in (".xlsx", ".xlsm"):
            return _parse_xlsx(p, max_chars)
        if ext == ".pptx":
            return _parse_pptx(p, max_chars)
        if ext == ".csv":
            return _parse_csv(p, max_chars)
        if ext in TEXT_AND_CODE_EXTS or ext == "":
            return _parse_text(p, ext or ".txt", max_chars)
        return ParsedDocument(path=str(p), title=title, file_type=ext, error=f"Unsupported file type: {ext}")
    except Exception as exc:
        return ParsedDocument(path=str(p), title=title, file_type=ext, error=f"Failed to parse {title}: {exc}")


def _parse_pdf(p: Path, max_chars: int) -> ParsedDocument:
    from pypdf import PdfReader

    reader = PdfReader(str(p))
    if getattr(reader, "is_encrypted", False):
        try:
            reader.decrypt("")
        except Exception:
            return ParsedDocument(path=str(p), title=p.name, file_type=".pdf", error="PDF is encrypted.")

    sections: List[DocumentSection] = []
    total = 0
    for idx, page in enumerate(reader.pages, start=1):
        txt = (page.extract_text() or "").strip()
        if not txt:
            continue
        remaining = max_chars - total
        if remaining <= 0:
            break
        if len(txt) > remaining:
            txt = txt[:remaining]
        sections.append(DocumentSection(text=f"[Page {idx}]\n{txt}", metadata={"page": idx}))
        total += len(txt)

    if not sections:
        return ParsedDocument(
            path=str(p),
            title=p.name,
            file_type=".pdf",
            error="No extractable text found in PDF (may be scanned images).",
        )
    return ParsedDocument(path=str(p), title=p.name, file_type=".pdf", sections=sections)


def _parse_docx(p: Path, max_chars: int) -> ParsedDocument:
    from docx import Document

    doc = Document(str(p))
    parts: List[str] = []
    total = 0

    for para in doc.paragraphs:
        t = para.text.strip()
        if not t:
            continue
        parts.append(t)
        total += len(t)
        if total >= max_chars:
            break

    if total < max_chars:
        for t_idx, table in enumerate(doc.tables, start=1):
            rows_txt = []
            for row in table.rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                if any(cells):
                    rows_txt.append(" | ".join(cells))
            if rows_txt:
                block = f"[Table {t_idx}]\n" + "\n".join(rows_txt)
                parts.append(block)
                total += len(block)
                if total >= max_chars:
                    break

    text = "\n".join(parts)[:max_chars]
    sections = [DocumentSection(text=text, metadata={})] if text.strip() else []
    return ParsedDocument(path=str(p), title=p.name, file_type=".docx", sections=sections)


def _parse_xlsx(p: Path, max_chars: int) -> ParsedDocument:
    from openpyxl import load_workbook

    wb = load_workbook(filename=str(p), read_only=True, data_only=True)
    sections: List[DocumentSection] = []
    total = 0
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            lines: List[str] = []
            for row in ws.iter_rows(values_only=True):
                vals = ["" if v is None else str(v).strip() for v in row]
                if any(vals):
                    lines.append(" | ".join(vals))
                if total + sum(len(x) for x in lines) >= max_chars:
                    break
            if lines:
                block = f"[Sheet: {sheet_name}]\n" + "\n".join(lines)
                remaining = max_chars - total
                if remaining <= 0:
                    break
                block = block[:remaining]
                sections.append(DocumentSection(text=block, metadata={"sheet": sheet_name}))
                total += len(block)
            if total >= max_chars:
                break
    finally:
        wb.close()

    return ParsedDocument(path=str(p), title=p.name, file_type=p.suffix.lower(), sections=sections)


def _parse_pptx(p: Path, max_chars: int) -> ParsedDocument:
    from pptx import Presentation

    prs = Presentation(str(p))
    sections: List[DocumentSection] = []
    total = 0

    for idx, slide in enumerate(prs.slides, start=1):
        lines: List[str] = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.text_frame:
                for para in shape.text_frame.paragraphs:
                    t = para.text.strip()
                    if t:
                        lines.append(t)
            if getattr(shape, "has_table", False) and shape.table:
                for row in shape.table.rows:
                    cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                    if any(cells):
                        lines.append(" | ".join(cells))
        if getattr(slide, "has_notes_slide", False) and slide.notes_slide and slide.notes_slide.notes_text_frame:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append(f"[Notes] {notes}")

        if lines:
            block = f"[Slide {idx}]\n" + "\n".join(lines)
            remaining = max_chars - total
            if remaining <= 0:
                break
            block = block[:remaining]
            sections.append(DocumentSection(text=block, metadata={"slide": idx}))
            total += len(block)

    return ParsedDocument(path=str(p), title=p.name, file_type=".pptx", sections=sections)


def _parse_csv(p: Path, max_chars: int) -> ParsedDocument:
    lines: List[str] = []
    total = 0
    with open(p, "r", encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.reader(f)
        for row in reader:
            cleaned = [c.strip() for c in row]
            if any(cleaned):
                line = " | ".join(cleaned)
                lines.append(line)
                total += len(line) + 1
                if total >= max_chars:
                    break
    text = "\n".join(lines)[:max_chars]
    sections = [DocumentSection(text=text, metadata={})] if text.strip() else []
    return ParsedDocument(path=str(p), title=p.name, file_type=".csv", sections=sections)


def _parse_text(p: Path, ext: str, max_chars: int) -> ParsedDocument:
    with open(p, "r", encoding="utf-8", errors="replace") as f:
        raw = f.read(max_chars)
    if "\x00" in raw[:1024]:
        return ParsedDocument(path=str(p), title=p.name, file_type=ext, error="Binary file skipped.")
    sections = [DocumentSection(text=raw, metadata={})] if raw.strip() else []
    return ParsedDocument(path=str(p), title=p.name, file_type=ext, sections=sections)

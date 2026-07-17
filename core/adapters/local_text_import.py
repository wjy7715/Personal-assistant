"""Read only a user-supplied upload; never scan local paths or persist bytes."""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePath

from docx import Document
from pypdf import PdfReader

from .local_ocr import read_image_with_local_ocr

MAX_TEXT_UPLOAD_BYTES = 1_000_000
MAX_DOCUMENT_UPLOAD_BYTES = 5_000_000
MAX_PDF_PAGES = 30
SUPPORTED_TEXT_SUFFIXES = {".txt", ".md", ".csv", ".log"}
SUPPORTED_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
SUPPORTED_DOCUMENT_SUFFIXES = SUPPORTED_TEXT_SUFFIXES | SUPPORTED_IMAGE_SUFFIXES | {".pdf", ".docx"}


@dataclass(frozen=True)
class ImportedDocument:
    filename: str
    text: str
    encoding: str
    size_bytes: int
    page_count: int = 1
    ocr_used: bool = False
    ocr_engine: str = ""
    ocr_language: str = ""

    @property
    def evidence(self) -> dict[str, str]:
        return {
            "filename": self.filename,
            "encoding": self.encoding,
            "size_bytes": str(self.size_bytes),
            "bytes_persisted": "false",
            "page_count": str(self.page_count),
            "ocr_used": str(self.ocr_used).lower(),
            "ocr_engine": self.ocr_engine or "none",
            "ocr_language": self.ocr_language or "none",
        }


def _validate_filename(filename: str) -> str:
    safe_name = PurePath(filename).name
    if not filename or safe_name != filename:
        raise ValueError("Only a plain uploaded filename is accepted")
    return safe_name


def _read_text_upload(filename: str, content: bytes) -> ImportedDocument:
    if len(content) > MAX_TEXT_UPLOAD_BYTES:
        raise ValueError(f"Uploaded text file exceeds {MAX_TEXT_UPLOAD_BYTES} bytes")
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return ImportedDocument(filename, content.decode(encoding), encoding, len(content))
        except UnicodeDecodeError:
            continue
    raise ValueError("Unable to decode upload as UTF-8 or GB18030 text")


def read_uploaded_text(filename: str, content: bytes) -> ImportedDocument:
    """Validate and decode a directly uploaded plain-text document."""
    _validate_filename(filename)
    suffix = PurePath(filename).suffix.casefold()
    if suffix not in SUPPORTED_TEXT_SUFFIXES:
        supported = ", ".join(sorted(SUPPORTED_TEXT_SUFFIXES))
        raise ValueError(f"Unsupported file type; supported: {supported}")
    if not content:
        raise ValueError("Uploaded file is empty")
    return _read_text_upload(filename, content)


def read_uploaded_document(filename: str, content: bytes) -> ImportedDocument:
    """Extract text from a user-selected text, PDF, or DOCX upload within hard limits."""
    _validate_filename(filename)
    suffix = PurePath(filename).suffix.casefold()
    if suffix not in SUPPORTED_DOCUMENT_SUFFIXES:
        supported = ", ".join(sorted(SUPPORTED_DOCUMENT_SUFFIXES))
        raise ValueError(f"Unsupported file type; supported: {supported}")
    if not content:
        raise ValueError("Uploaded file is empty")
    if suffix in SUPPORTED_TEXT_SUFFIXES:
        return _read_text_upload(filename, content)
    if len(content) > MAX_DOCUMENT_UPLOAD_BYTES:
        raise ValueError(f"Uploaded document exceeds {MAX_DOCUMENT_UPLOAD_BYTES} bytes")
    if suffix in SUPPORTED_IMAGE_SUFFIXES:
        recognized = read_image_with_local_ocr(content)
        return ImportedDocument(
            filename,
            recognized.text,
            "image_ocr",
            len(content),
            ocr_used=True,
            ocr_engine=recognized.engine,
            ocr_language=recognized.language,
        )
    if suffix == ".pdf":
        reader = PdfReader(BytesIO(content))
        if len(reader.pages) > MAX_PDF_PAGES:
            raise ValueError(f"PDF exceeds {MAX_PDF_PAGES} pages")
        text = "\n".join((page.extract_text() or "").strip() for page in reader.pages).strip()
        if text:
            return ImportedDocument(filename, text, "pdf_text", len(content), page_count=len(reader.pages))
        recognized_pages: list[str] = []
        engines: set[str] = set()
        languages: set[str] = set()
        for page_number, page in enumerate(reader.pages, 1):
            images = list(page.images)
            if not images:
                continue
            image = max(images, key=lambda item: item.image.size[0] * item.image.size[1])
            try:
                recognized = read_image_with_local_ocr(image.data)
            except ValueError:
                continue
            recognized_pages.append(f"[第 {page_number} 页 OCR]\n{recognized.text}")
            engines.add(recognized.engine)
            languages.add(recognized.language)
        text = "\n\n".join(recognized_pages).strip()
        if not text:
            raise ValueError("PDF has no extractable text and local OCR found no readable page image")
        return ImportedDocument(
            filename,
            text,
            "pdf_image_ocr",
            len(content),
            page_count=len(reader.pages),
            ocr_used=True,
            ocr_engine=",".join(sorted(engines)),
            ocr_language=",".join(sorted(languages)),
        )
    document = Document(BytesIO(content))
    paragraphs = [paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip()]
    table_rows = [" | ".join(cell.text.strip() for cell in row.cells) for table in document.tables for row in table.rows]
    text = "\n".join(paragraphs + table_rows).strip()
    if not text:
        raise ValueError("DOCX has no extractable text")
    return ImportedDocument(filename, text, "docx_text", len(content))


ImportedTextDocument = ImportedDocument

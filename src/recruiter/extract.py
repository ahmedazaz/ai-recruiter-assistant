"""Validate an uploaded CV file and extract its text (PDF via pypdf, DOCX via python-docx).

The file type is decided by its first bytes, not its name. No OCR in v1: a PDF without a text layer
(e.g. a scan) is rejected with a clear reason.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from typing import Any, Iterator

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader
from pypdf.errors import PdfReadError

MAX_BYTES = 10 * 1024 * 1024          # uploaded file
MAX_DOCX_UNZIPPED = 50 * 1024 * 1024  # guards against zip bombs
MIN_TEXT_CHARS = 100                  # less than this is treated as "no text layer"

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class ExtractionError(ValueError):
    """The file cannot be used. The message is safe to store and log (it holds no CV text)."""


@dataclass(frozen=True)
class Extracted:
    mime_type: str
    pages: list[str]  # one entry per PDF page; a DOCX has no pages and gives a single entry

    @property
    def text(self) -> str:
        return "\n".join(self.pages)


def sniff(data: bytes) -> str:
    """Return the MIME type from the file's first bytes, or raise ExtractionError."""
    if data.startswith(b"%PDF-"):
        return PDF
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = set(z.namelist())
                unzipped = sum(i.file_size for i in z.infolist())
        except zipfile.BadZipFile:
            raise ExtractionError("corrupt zip container") from None
        if "word/document.xml" not in names:
            raise ExtractionError("zip file is not a Word document")
        if unzipped > MAX_DOCX_UNZIPPED:
            raise ExtractionError("Word document is too large when unzipped")
        return DOCX
    raise ExtractionError("unsupported file type (only PDF and DOCX are accepted)")


def _docx_blocks(doc: Any) -> Iterator[str]:
    """Paragraph and table text in document order (python-docx's .paragraphs skips tables)."""
    for child in doc.element.body.iterchildren():
        if child.tag.endswith("}p"):
            yield Paragraph(child, doc).text
        elif child.tag.endswith("}tbl"):
            for row in Table(child, doc).rows:
                for cell in row.cells:
                    yield from (p.text for p in cell.paragraphs)


def extract(data: bytes) -> Extracted:
    """Validate and extract a CV. Raises ExtractionError with a storable reason."""
    if not data:
        raise ExtractionError("empty file")
    if len(data) > MAX_BYTES:
        raise ExtractionError(f"file is larger than {MAX_BYTES // (1024 * 1024)} MB")
    mime = sniff(data)
    try:
        if mime == PDF:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise ExtractionError("PDF is password-protected")
            pages = [page.extract_text() or "" for page in reader.pages]
        else:
            pages = ["\n".join(_docx_blocks(Document(io.BytesIO(data))))]
    except ExtractionError:
        raise
    except (PdfReadError, KeyError, ValueError, zipfile.BadZipFile, OSError) as e:
        raise ExtractionError(f"could not read the {'PDF' if mime == PDF else 'Word'} file "
                              f"({type(e).__name__})") from None
    if len("".join(pages).strip()) < MIN_TEXT_CHARS:
        raise ExtractionError("no text layer (scanned or image-only file?); OCR is not supported in v1")
    return Extracted(mime, pages)

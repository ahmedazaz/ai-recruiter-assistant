"""Unit tests for file validation and text extraction."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from pypdf import PdfWriter

from recruiter import extract as ex

CVS = Path(__file__).resolve().parents[1] / "data" / "cvs"


@pytest.mark.parametrize("name, mime", [("C002.pdf", ex.PDF), ("C001.docx", ex.DOCX)])
def test_benchmark_files_extract(name: str, mime: str) -> None:
    result = ex.extract((CVS / name).read_bytes())
    assert result.mime_type == mime and len(result.text) > 500 and "@example.com" in result.text


def test_type_comes_from_content_not_name() -> None:
    assert ex.sniff((CVS / "C002.pdf").read_bytes()) == ex.PDF


def blank_pdf(password: str | None = None) -> bytes:
    w = PdfWriter()
    w.add_blank_page(width=595, height=842)
    if password:
        w.encrypt(password, algorithm="RC4-128")
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def zip_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


@pytest.mark.parametrize("data, message", [
    (b"", "empty file"),
    (b"\x89PNG\r\n\x1a\n" + b"0" * 100, "unsupported file type"),
    (b"%PDF-1.7 this is not really a pdf", "could not read the PDF"),
    (b"PK\x03\x04 truncated", "corrupt zip"),
    (zip_bytes({"hello.txt": b"hi"}), "not a Word document"),
    (zip_bytes({"word/document.xml": b"<not-xml"}), "could not read the Word"),
    (blank_pdf(), "no text layer"),
    (blank_pdf(password="secret"), "password-protected"),
    (b"%PDF-" + b"0" * ex.MAX_BYTES, "larger than 10 MB"),
])
def test_bad_files_give_a_storable_reason(data: bytes, message: str) -> None:
    with pytest.raises(ex.ExtractionError, match=message):
        ex.extract(data)


def test_zip_bomb_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ex, "MAX_DOCX_UNZIPPED", 10)
    with pytest.raises(ex.ExtractionError, match="too large when unzipped"):
        ex.sniff(zip_bytes({"word/document.xml": b"x" * 100}))

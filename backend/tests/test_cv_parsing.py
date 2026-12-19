"""File checks in the request, and text extraction in the child process."""

import asyncio
import io
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

from app.core.errors import AppError
from app.profile import parse
from app.profile.files import DOCX, PDF, clean_filename, detect_type
from app.profile.parse import ParseError, extract_text
from tests.cv_files import (
    make_docx,
    make_encrypted_pdf,
    make_owner_only_encrypted_pdf,
    make_pdf,
)


def test_types_are_detected_from_content_not_names() -> None:
    assert detect_type(make_pdf()) == PDF
    assert detect_type(make_docx()) == DOCX


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"", "file_empty"),
        (b"Just some text pretending to be a PDF", "file_type_unsupported"),
        (b"\x89PNG\r\n\x1a\n" + b"0" * 100, "file_type_unsupported"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 100, "file_type_unsupported"),
        (b"PK\x03\x04" + b"not really a zip", "file_corrupted"),
    ],
)
def test_bad_files_are_rejected(data: bytes, code: str) -> None:
    with pytest.raises(AppError) as caught:
        detect_type(data)
    assert caught.value.code == code


def test_a_zip_that_is_not_a_word_document_is_rejected() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("hello.txt", "hi")
    with pytest.raises(AppError) as caught:
        detect_type(out.getvalue())
    assert caught.value.code == "file_type_unsupported"


def test_filenames_are_cleaned() -> None:
    assert clean_filename("C:\\Users\\me\\My CV.pdf") == "My CV.pdf"
    assert clean_filename("../../etc/passwd") == "passwd"
    assert clean_filename("bad\x00name.pdf") == "badname.pdf"
    assert clean_filename(None) == "cv"


async def _extract(tmp_path: Path, data: bytes, file_type: str, limit: float = 30) -> str:
    path = tmp_path / f"cv.{file_type}"
    path.write_bytes(data)
    return (await extract_text(file_type, path, limit)).text


async def test_pdf_text_is_extracted(tmp_path: Path) -> None:
    text = await _extract(tmp_path, make_pdf(), "pdf")
    assert "Senior Data Engineer at Analytical Engines Ltd" in text
    assert "Skills: Python, PostgreSQL, Apache Airflow" in text


async def test_docx_text_including_tables_is_extracted(tmp_path: Path) -> None:
    data = make_docx(table=[["Languages", "Python, Go"], ["Databases", "PostgreSQL"]])
    text = await _extract(tmp_path, data, "docx")
    assert "Built batch pipelines in Python and SQL for 40 analysts." in text
    assert "Languages | Python, Go" in text


async def test_password_protected_pdf_is_rejected_clearly(tmp_path: Path) -> None:
    with pytest.raises(ParseError) as caught:
        await _extract(tmp_path, make_encrypted_pdf(), "pdf")
    assert caught.value.code == "password_protected"
    assert "password" in caught.value.message


async def test_pdf_encrypted_only_against_editing_is_read(tmp_path: Path) -> None:
    text = await _extract(tmp_path, make_owner_only_encrypted_pdf(), "pdf")
    assert "Ada Lovelace" in text


async def test_truncated_pdf_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ParseError) as caught:
        await _extract(tmp_path, b"%PDF-1.4\n1 0 obj\n<< /Type /Catal", "pdf")
    assert caught.value.code in {"file_corrupted", "no_text"}


async def test_corrupted_docx_is_rejected(tmp_path: Path) -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", "<not valid xml")
    with pytest.raises(ParseError) as caught:
        await _extract(tmp_path, out.getvalue(), "docx")
    assert caught.value.code == "file_corrupted"


async def test_pdf_without_text_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ParseError) as caught:
        await _extract(tmp_path, make_pdf([]), "pdf")
    assert caught.value.code == "no_text"


async def test_a_parser_that_hangs_is_killed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = asyncio.create_subprocess_exec

    async def sleeping_child(*_: object, **kwargs: Any) -> asyncio.subprocess.Process:
        return await real(sys.executable, "-c", "import time; time.sleep(30)", **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", sleeping_child)
    with pytest.raises(ParseError) as caught:
        await _extract(tmp_path, make_pdf(), "pdf", limit=1)
    assert caught.value.code == "parse_timeout"


def test_text_is_normalised() -> None:
    raw = "  Ada   Lovelace \n\n\n\nEngineer\x00\n"
    assert parse.normalise_text(raw) == "Ada Lovelace\n\nEngineer"

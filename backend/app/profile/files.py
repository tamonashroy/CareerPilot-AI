"""Cheap checks on an uploaded CV, done in the request. Deep checks (encryption, corruption, no
text) need parsing, which happens in the worker's subprocess."""

import io
import zipfile

from app.core.errors import AppError

PDF = "pdf"
DOCX = "docx"
MAX_FILENAME_LENGTH = 255


def detect_type(data: bytes) -> str:
    """The file type from its content, never its name or the browser's Content-Type."""
    if not data:
        raise AppError(422, "file_empty", "The file is empty.")
    # PDF readers accept a header anywhere in the first 1 KB.
    if b"%PDF-" in data[:1024]:
        return PDF
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = set(archive.namelist())
        except zipfile.BadZipFile as exc:
            raise AppError(
                422, "file_corrupted", "The file looks like a Word document but is damaged."
            ) from exc
        if "word/document.xml" in names:
            return DOCX
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        # The old binary .doc format, and also Office's wrapper for password-protected .docx.
        raise AppError(
            422,
            "file_type_unsupported",
            "This is an old .doc file or a password-protected Word document. Save it as an "
            "unprotected .docx or PDF and upload that.",
        )
    raise AppError(422, "file_type_unsupported", "Upload your CV as a PDF or a .docx file.")


def clean_filename(name: str | None) -> str:
    base = (name or "cv").replace("\\", "/").rsplit("/", 1)[-1].strip()
    cleaned = "".join(ch for ch in base if ch.isprintable())
    return (cleaned or "cv")[:MAX_FILENAME_LENGTH]

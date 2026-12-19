"""Text extraction from a CV, run in a separate process.

Parsing untrusted PDFs is CPU-bound and can hang or use a lot of memory, which an asyncio timeout
can't interrupt (ADR 0001). So the worker runs this module as a child process with a hard timeout
and, on Linux, a memory limit, and kills it if it overruns.

    python -m app.profile.parse <pdf|docx> <path>

prints one JSON object: {"ok": true, "text": "..."}, or
{"ok": false, "code": "...", "message": "..."}.
"""

import asyncio
import json
import sys
from dataclasses import dataclass
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
MEMORY_LIMIT_BYTES = 1024 * 1024 * 1024
MAX_PAGES = 30
MAX_TEXT_CHARS = 100_000
MIN_TEXT_CHARS = 50


class ParseError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ParseResult:
    text: str


# --- Parent side -------------------------------------------------------------------------------


async def extract_text(file_type: str, path: Path, timeout_seconds: float) -> ParseResult:
    """Runs the parser in a child process. Raises ParseError with a user-facing message."""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "app.profile.parse",
        file_type,
        str(path),
        cwd=str(BACKEND_ROOT),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), timeout_seconds)
    except TimeoutError as exc:
        process.kill()
        await process.wait()
        raise ParseError(
            "parse_timeout", "Reading this file took too long. Try saving it again as a PDF."
        ) from exc
    except asyncio.CancelledError:
        process.kill()
        await process.wait()
        raise

    try:
        result = json.loads(stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        # A crash, or the memory limit killing the child.
        raise ParseError(
            "parse_failed", "This file couldn't be read. It may be damaged or too complex."
        ) from exc
    if not result.get("ok"):
        raise ParseError(result.get("code", "parse_failed"), result.get("message", "Unreadable."))
    return ParseResult(text=result["text"])


# --- Child side --------------------------------------------------------------------------------


def _limit_memory() -> None:
    if sys.platform == "win32":
        return  # no rlimits on Windows; the timeout still applies
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT_BYTES, MEMORY_LIMIT_BYTES))


def _pdf_text(path: Path) -> str:
    from pypdf import PdfReader
    from pypdf.errors import FileNotDecryptedError, PdfReadError

    try:
        reader = PdfReader(path)
        if reader.is_encrypted:
            # Many PDFs are "encrypted" only to restrict printing or copying, with an empty
            # password for opening. Those are fine. A real opening password isn't.
            try:
                opened = reader.decrypt("")
            except (FileNotDecryptedError, NotImplementedError) as exc:
                raise _password_protected() from exc
            if not opened:
                raise _password_protected()
        if len(reader.pages) > MAX_PAGES:
            raise ParseError(
                "too_many_pages", f"The CV has more than {MAX_PAGES} pages. Upload a shorter one."
            )
        return "\n\n".join(page.extract_text() or "" for page in reader.pages)
    except ParseError:
        raise
    except FileNotDecryptedError as exc:
        raise _password_protected() from exc
    except (PdfReadError, ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
        raise _corrupted("PDF") from exc


def _docx_text(path: Path) -> str:
    import docx

    try:
        document = docx.Document(str(path))
    except Exception as exc:  # python-docx raises many types for damaged files
        raise _corrupted("Word document") from exc

    parts: list[str] = []
    for section in document.sections:
        parts.extend(p.text for p in section.header.paragraphs)
    parts.extend(p.text for p in document.paragraphs)
    # CV layouts often put whole sections in tables.
    for table in document.tables:
        for row in table.rows:
            cells: list[str] = []
            for cell in row.cells:
                if cell.text not in cells:  # merged cells repeat
                    cells.append(cell.text)
            parts.append(" | ".join(cells))
    return "\n".join(parts)


def _password_protected() -> ParseError:
    return ParseError(
        "password_protected",
        "This PDF is password-protected. Remove the password, or save an unprotected copy, "
        "and upload that.",
    )


def _corrupted(kind: str) -> ParseError:
    return ParseError("file_corrupted", f"This {kind} is damaged and can't be read.")


def normalise_text(text: str) -> str:
    lines = [" ".join(line.split()) for line in text.replace("\x00", "").splitlines()]
    compact: list[str] = []
    for line in lines:
        if line or (compact and compact[-1]):
            compact.append(line)
    return "\n".join(compact).strip()


def parse(file_type: str, path: Path) -> str:
    raw = _pdf_text(path) if file_type == "pdf" else _docx_text(path)
    text = normalise_text(raw)
    if len(text) < MIN_TEXT_CHARS:
        raise ParseError(
            "no_text",
            "No text could be read from this file. If it's a scanned image, upload a PDF "
            "exported from your CV's original document instead.",
        )
    if len(text) > MAX_TEXT_CHARS:
        raise ParseError("too_long", "This file has far more text than a CV. Upload just your CV.")
    return text


def main(argv: list[str]) -> int:
    _limit_memory()
    if len(argv) != 3 or argv[1] not in {"pdf", "docx"}:
        print(json.dumps({"ok": False, "code": "bad_arguments", "message": "Bad arguments."}))
        return 2
    try:
        text = parse(argv[1], Path(argv[2]))
    except ParseError as exc:
        print(json.dumps({"ok": False, "code": exc.code, "message": exc.message}))
        return 0
    except MemoryError:
        print(
            json.dumps(
                {
                    "ok": False,
                    "code": "parse_failed",
                    "message": "This file is too complex to read.",
                }
            )
        )
        return 0
    sys.stdout.write(json.dumps({"ok": True, "text": text}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

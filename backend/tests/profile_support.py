"""Helpers for profile tests: uploads and scripted AI extraction results."""

import json
from typing import Any

from httpx import AsyncClient, Response

from tests.cv_files import make_pdf

PDF_TYPE = "application/pdf"


async def upload(
    client: AsyncClient, data: bytes | None = None, filename: str = "cv.pdf"
) -> Response:
    content = make_pdf() if data is None else data
    return await client.post("/api/v1/profile/cv", files={"file": (filename, content, PDF_TYPE)})


def extraction(**overrides: Any) -> str:
    """An AI reply for tests.cv_files.CV_TEXT, where every source passage is in the CV."""
    result: dict[str, Any] = {
        "summary": None,
        "experience": [
            {
                "title": "Senior Data Engineer",
                "employer": "Analytical Engines Ltd",
                "location": "London",
                "start_date": "2019-03",
                "end_date": None,
                "is_current": True,
                "description": None,
                "highlights": ["Built batch pipelines in Python and SQL for 40 analysts."],
                "source_text": "Senior Data Engineer at Analytical Engines Ltd, London",
            }
        ],
        "skills": [
            {"name": "Python", "proficiency": None, "last_used": None, "source_text": "Python"},
            {
                "name": "PostgreSQL",
                "proficiency": None,
                "last_used": None,
                "source_text": "Skills: Python, PostgreSQL",
            },
        ],
        "projects": [],
        "education": [
            {
                "institution": "University of London",
                "qualification": "BSc",
                "field_of_study": "Mathematics",
                "start_date": None,
                "end_date": "2015",
                "grade": None,
                "source_text": "BSc Mathematics, University of London, 2015",
            }
        ],
        "certifications": [],
    }
    result.update(overrides)
    return json.dumps(result)


async def facts(client: AsyncClient, **params: str) -> list[dict[str, Any]]:
    response = await client.get("/api/v1/profile/facts", params=params)
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items

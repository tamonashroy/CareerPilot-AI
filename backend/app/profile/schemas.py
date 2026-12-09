"""Profile fact data, one Pydantic model per section, and the AI extraction output.

The same section models validate manual entries, edits and AI output, so a fact's `data` always
has one shape whatever its source.
"""

import re
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)


class Section(StrEnum):
    SUMMARY = "summary"
    EXPERIENCE = "experience"
    SKILL = "skill"
    PROJECT = "project"
    EDUCATION = "education"
    CERTIFICATION = "certification"


class FactSource(StrEnum):
    CV = "cv"
    MANUAL = "manual"
    VOICE = "voice"


class FactStatus(StrEnum):
    EXTRACTED = "extracted"
    CONFIRMED = "confirmed"


_PARTIAL_DATE = re.compile(r"^\d{4}(-(0[1-9]|1[0-2]))?$")


def _partial_date(value: str) -> str:
    if not _PARTIAL_DATE.fullmatch(value):
        raise ValueError("must be a year (YYYY) or a year and month (YYYY-MM)")
    return value


PartialDate = Annotated[
    str,
    StringConstraints(strip_whitespace=True),
    AfterValidator(_partial_date),
    Field(description="YYYY or YYYY-MM, exactly as precise as the source"),
]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
Proficiency = Literal["beginner", "intermediate", "advanced", "expert"]


def _check_range(start: str | None, end: str | None) -> None:
    # Partial dates compare correctly as strings: "2020" < "2020-03" < "2021".
    if start and end and end < start:
        raise ValueError("the end date is before the start date")


class _Data(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SummaryData(_Data):
    text: LongText


class ExperienceData(_Data):
    title: ShortText
    employer: ShortText
    location: ShortText | None = None
    start_date: PartialDate | None = None
    end_date: PartialDate | None = None
    is_current: bool = False
    description: LongText | None = None
    highlights: list[LongText] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def _dates(self) -> Self:
        _check_range(self.start_date, self.end_date)
        if self.is_current and self.end_date:
            raise ValueError("a current role has no end date")
        return self


class SkillData(_Data):
    name: ShortText
    proficiency: Proficiency | None = None
    last_used: PartialDate | None = None


class ProjectData(_Data):
    name: ShortText
    role: ShortText | None = None
    description: LongText | None = None
    url: ShortText | None = None
    start_date: PartialDate | None = None
    end_date: PartialDate | None = None
    technologies: list[ShortText] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def _dates(self) -> Self:
        _check_range(self.start_date, self.end_date)
        return self


class EducationData(_Data):
    institution: ShortText
    qualification: ShortText | None = None
    field_of_study: ShortText | None = None
    start_date: PartialDate | None = None
    end_date: PartialDate | None = None
    grade: ShortText | None = None

    @model_validator(mode="after")
    def _dates(self) -> Self:
        _check_range(self.start_date, self.end_date)
        return self


class CertificationData(_Data):
    name: ShortText
    issuer: ShortText | None = None
    issued_date: PartialDate | None = None
    expiry_date: PartialDate | None = None
    credential_id: ShortText | None = None

    @model_validator(mode="after")
    def _dates(self) -> Self:
        _check_range(self.issued_date, self.expiry_date)
        return self


SECTION_MODELS: dict[Section, type[_Data]] = {
    Section.SUMMARY: SummaryData,
    Section.EXPERIENCE: ExperienceData,
    Section.SKILL: SkillData,
    Section.PROJECT: ProjectData,
    Section.EDUCATION: EducationData,
    Section.CERTIFICATION: CertificationData,
}


def validate_section_data(section: Section, data: dict[str, Any]) -> dict[str, Any]:
    """Returns the normalised data, or raises ValidationError."""
    return SECTION_MODELS[section].model_validate(data).model_dump(mode="json")


__all__ = ["ValidationError", "validate_section_data"]


# --- AI extraction output ----------------------------------------------------------------------

SourceText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
    Field(description="A short passage copied word for word from the CV that states this fact"),
]


class ExtractedSummary(SummaryData):
    source_text: SourceText


class ExtractedExperience(ExperienceData):
    source_text: SourceText


class ExtractedSkill(SkillData):
    source_text: SourceText


class ExtractedProject(ProjectData):
    source_text: SourceText


class ExtractedEducation(EducationData):
    source_text: SourceText


class ExtractedCertification(CertificationData):
    source_text: SourceText


class CvExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: ExtractedSummary | None
    experience: list[ExtractedExperience]
    skills: list[ExtractedSkill]
    projects: list[ExtractedProject]
    education: list[ExtractedEducation]
    certifications: list[ExtractedCertification]

    def facts(self) -> list[tuple[Section, dict[str, Any], str]]:
        """Every extracted fact as (section, data without source_text, source_text)."""
        groups: list[tuple[Section, list[Any]]] = [
            (Section.SUMMARY, [self.summary] if self.summary else []),
            (Section.EXPERIENCE, self.experience),
            (Section.SKILL, self.skills),
            (Section.PROJECT, self.projects),
            (Section.EDUCATION, self.education),
            (Section.CERTIFICATION, self.certifications),
        ]
        return [
            (section, item.model_dump(mode="json", exclude={"source_text"}), item.source_text)
            for section, items in groups
            for item in items
        ]

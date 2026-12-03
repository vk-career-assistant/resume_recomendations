from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


def bounded_text(limit):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=limit)]


Short = bounded_text(100)
Title = bounded_text(200)
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MAX_BYTES = 10 * 1024 * 1024


class Work(Contract):
    position: Title | None
    durationMonths: Annotated[int, Field(ge=0, le=960)] | None
    description: bounded_text(2000) | None


class Education(Contract):
    degree: Title | None
    specialization: Title | None


class Language(Contract):
    language: Short
    level: Short | None


class Profile(Contract):
    desiredPosition: Title | None
    experienceYears: Annotated[float, Field(ge=0, le=80)] | None
    skills: Annotated[list[Short], Field(max_length=100)]
    workExperience: Annotated[list[Work], Field(max_length=30)]
    education: Annotated[list[Education], Field(max_length=20)]
    languages: Annotated[list[Language], Field(max_length=20)]
    location: Title | None
    employmentType: Literal["FULL_TIME", "PART_TIME", "INTERNSHIP", "CONTRACT"] | None

    @field_validator("skills")
    @classmethod
    def unique_skills(cls, skills):
        unique = {}
        for skill in skills:
            unique.setdefault(skill.casefold(), skill)
        return list(unique.values())


class Analysis(Contract):
    profile: Profile
    recommendations: Annotated[list[bounded_text(300)], Field(min_length=1, max_length=5)]


class Document(Contract):
    bucket: Title
    objectKey: bounded_text(1024)
    contentType: Literal["application/vnd.openxmlformats-officedocument.wordprocessingml.document"]
    sizeBytes: Annotated[int, Field(ge=1, le=MAX_BYTES)]


class DocumentPayload(Contract):
    document: Document


class Task(Contract):
    schemaVersion: Literal[2]
    messageId: UUID
    taskId: UUID
    runId: UUID
    resumeId: UUID
    taskType: Literal["RESUME_ANALYSIS"]
    attempt: Annotated[int, Field(ge=1, le=3)]
    createdAt: AwareDatetime
    payload: object  # Validate separately so a bad document can still yield a correlated FAILED.

    @field_validator("createdAt")
    @classmethod
    def utc_only(cls, value):
        if value.utcoffset() != timedelta(0):
            raise ValueError("UTC required")
        return value

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PaperAnalysis(StrictModel):
    """Short machine index; the scientific analysis lives in analysis.md."""

    paper_type: Literal["empirical", "theoretical", "survey", "mixed"]
    code_status: Literal["complete", "partial", "empty_repo", "no_repo"]
    hype_flag: bool
    hype_reason: str = Field(max_length=500)
    mathematical_content: Literal["mathematical", "non_mathematical"]
    non_math_reason: str = Field(max_length=300)

    @model_validator(mode="after")
    def validate_evidence(self):
        if self.hype_flag and not self.hype_reason.strip():
            raise ValueError("hype_reason is required when hype_flag is true")
        if (self.mathematical_content == "non_mathematical") != bool(self.non_math_reason.strip()):
            raise ValueError(
                "A non-mathematical classification requires its specific non_math_reason; otherwise leave it empty"
            )
        return self


class PaperMetadata(BaseModel):
    arxiv_id: str
    title: str
    authors: list[str]
    abstract: str
    published: str
    url: str
    pdf_url: str
    doi: str = ""
    source_sha256: str = Field(default="", pattern="^(?:[0-9a-f]{64})?$")
    venue: str = ""

    @property
    def source_id(self) -> str:
        return self.arxiv_id or f"sha256:{self.source_sha256}"


class FetchResult(BaseModel):
    schema_version: Literal[1] = 1
    arxiv_id: str
    source_sha256: str | None = None
    metadata_path: Path | None = None
    pdf_path: Path | None = None
    text_path: Path | None = None
    error_code: str | None = None
    detail: str | None = None

    @computed_field
    @property
    def status(self) -> Literal["fetched", "partial", "failed"]:
        if self.text_path is not None:
            return "fetched"
        if self.metadata_path is not None:
            return "partial"
        return "failed"

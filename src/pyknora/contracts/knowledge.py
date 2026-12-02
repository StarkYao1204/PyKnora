"""Shared document version references and source locations."""

from typing import Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    model_validator,
)


class VersionRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_id: UUID
    kb_id: UUID
    document_id: UUID
    version_id: UUID


class SourceRef(VersionRef):
    chunk_id: UUID


class SourceLocator(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    kind: Literal["PDF_PAGE", "SECTION", "TEXT_LINES", "WEB_SECTION"]
    page_no: StrictInt | None = Field(default=None, ge=1)
    page_end: StrictInt | None = Field(default=None, ge=1)
    bbox: tuple[StrictFloat, StrictFloat, StrictFloat, StrictFloat] | None = None
    section_path: list[str] | None = None
    anchor: str | None = None
    line_start: StrictInt | None = Field(default=None, ge=1)
    line_end: StrictInt | None = Field(default=None, ge=1)
    source_url: str | None = None

    @model_validator(mode="after")
    def check_location(self) -> Self:
        if self.kind == "PDF_PAGE":
            if self.page_no is None:
                raise ValueError("PDF_PAGE requires page_no")
            if self.page_end is not None and self.page_end < self.page_no:
                raise ValueError("page_end must be at or after page_no")
        if self.kind in {"SECTION", "WEB_SECTION"} and not self.section_path:
            raise ValueError("Section locations require section_path")
        if self.kind == "WEB_SECTION" and not self.source_url:
            raise ValueError("WEB_SECTION requires source_url")
        if self.kind == "TEXT_LINES":
            if self.line_start is None or self.line_end is None:
                raise ValueError("TEXT_LINES requires line_start and line_end")
            if self.line_end < self.line_start:
                raise ValueError("line_end must be at or after line_start")
        if self.bbox is not None and any(not 0 <= value <= 1 for value in self.bbox):
            raise ValueError("bbox coordinates must be between 0 and 1")
        return self

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator

ENTITIES = ("purchase_order", "invoice", "payment", "supplier")
ColType = Literal["text", "integer", "decimal", "date", "timestamp", "boolean"]
Transform = Literal["none", "trim", "upper", "unit_map", "status_map", "normalize_name"]


class SourceSpec(BaseModel):
    file_pattern: str = "*"
    sheet: str | None = None
    type: str | None = None  # JSON document type
    header_row: int | Literal["auto"] = "auto"
    header_rows_span: int | Literal["auto"] = "auto"
    data_starts_row: int | None = None
    skip_rows_matching: list[str] = Field(default_factory=lambda: ["^subtotal", "^total", "^grand total"])
    encoding: str | None = None
    delimiter: str | None = None
    include_hidden: bool = False

    def as_sheet_spec(self) -> dict[str, Any]:
        return {
            "sheet": self.sheet,
            "header_row": self.header_row,
            "header_rows_span": self.header_rows_span,
            "data_starts_row": self.data_starts_row,
            "skip_rows_matching": self.skip_rows_matching,
            "include_hidden": self.include_hidden,
        }


class ColumnMap(BaseModel):
    source: str  # header after flattening
    target: str | None = None  # canonical field, or null = not used downstream
    type: ColType = "text"
    format: str | None = None
    required: bool = False
    null_tokens: list[str] | None = None
    transform: Transform = "none"
    confidence: str = "exact"  # exact | fuzzy:<score> | unmapped


class EntityMap(BaseModel):
    name: Literal["purchase_order", "invoice", "payment", "supplier"]
    bronze_table: str
    source: SourceSpec
    columns: list[ColumnMap]
    keys: list[str] = Field(default_factory=list)
    dedupe: Literal["latest_wins", "first_wins"] = "latest_wins"
    status_map: dict[str, str] = Field(default_factory=dict)
    unit_map: dict[str, str] = Field(default_factory=dict)
    lines_from_payload: str | None = None  # nested shape: PO lines live in the payload array with this key
    line_fields: dict[str, str] = Field(default_factory=dict)  # canonical field -> payload key


class ContractColumn(BaseModel):
    type: ColType = "text"
    nullable: bool = True
    allowed_values: list[str] | None = None


class Mapping(BaseModel):
    tenant: str
    version: int = 1
    status: Literal["draft", "approved"] = "draft"
    approved_by: str | None = None
    approved_on: date | None = None
    adr: str | None = None  # change control: reference to the decision record
    entities: list[EntityMap] = Field(default_factory=list)
    contract: dict[str, dict[str, ContractColumn]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _approved_has_names(self) -> Mapping:
        if self.status == "approved" and not (self.approved_by and self.approved_on):
            raise ValueError("an approved mapping needs approved_by and approved_on")
        return self

    def entity(self, name: str) -> EntityMap | None:
        return next((e for e in self.entities if e.name == name), None)

    @property
    def approved(self) -> bool:
        return self.status == "approved"

    @classmethod
    def from_yaml(cls, path: Path) -> Mapping:
        return cls.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))

    def to_yaml(self, path: Path) -> None:
        data = self.model_dump(mode="json", exclude_none=True)
        header = (
            "# Mapping spec. Review every column, then set status: approved with approved_by and approved_on.\n"
            "# Approving the mapping also approves its contract (the `contract` block below).\n"
        )
        Path(path).write_text(
            header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8"
        )

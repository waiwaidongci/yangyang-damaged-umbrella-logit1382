from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


UmbrellaId = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")]
Family = Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")]


class DemandInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    frame_family: Family
    requested: int = Field(ge=1, le=5000)


class ShiftInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    risk_cap: float = Field(ge=0, le=100)
    demands: list[DemandInput] = Field(min_length=1, max_length=64)


class ReadingInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    umbrella_id: UmbrellaId
    broken_ribs: int = Field(ge=0, le=10)
    matching_spares: int = Field(ge=0, le=10)
    latch_fit_pct: float = Field(ge=0, le=100)
    hinge_slack_mm: float = Field(ge=0, le=8)


class MeasurementsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    readings: list[ReadingInput] = Field(min_length=1, max_length=500)


class OrderIdsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    umbrella_ids: list[UmbrellaId] = Field(min_length=1, max_length=500)

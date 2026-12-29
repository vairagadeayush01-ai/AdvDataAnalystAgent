from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field


class MetricDefinition(BaseModel):
    name: str
    label: str
    description: str
    grain: str
    expression: str
    filters: list[str] = Field(default_factory=list)
    time_column: str | None = None
    unit: str
    status: Literal["draft", "approved"] = "draft"
    caveats: list[str] = Field(default_factory=list)


@lru_cache
def load_metrics() -> tuple[MetricDefinition, ...]:
    path = Path(__file__).resolve().parents[2] / "semantic" / "metrics.yml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    return tuple(MetricDefinition.model_validate(item) for item in raw)


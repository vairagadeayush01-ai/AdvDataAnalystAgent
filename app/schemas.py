from typing import Any

from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    sql: str = Field(min_length=1, max_length=20_000)


class QueryResponse(BaseModel):
    columns: list[str]
    rows: list[dict[str, Any]]
    truncated: bool
    duration_ms: int
    estimated_cost: float | None


class QueryPlanResponse(BaseModel):
    id: str | None = None
    status: str
    sql_hash: str
    sql: str
    estimated_cost: float
    expires_at: str | None = None


class QueryApprovalDecision(BaseModel):
    approved: bool
    detail: str | None = Field(default=None, max_length=2_000)


class ContributionSegment(BaseModel):
    segment: str
    baseline: float
    current: float
    contribution: float
    share_of_change_percent: float | None


class ContributionAnalysisResponse(BaseModel):
    verified: bool
    overall_baseline: float
    overall_current: float
    overall_change: float
    segments_returned: int
    segments: list[ContributionSegment]
    sql: str
    duration_ms: int
    estimated_cost: float | None


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=4_000)


class AskResponse(BaseModel):
    status: str
    clarification: str | None = None
    sql: str | None = None
    result: QueryResponse | None = None


class AnalysisResponse(BaseModel):
    id: str
    response: AskResponse
    created_at: str


class AnalysisJobResponse(BaseModel):
    id: str
    status: str
    created_at: str


class CSVColumnProfile(BaseModel):
    name: str
    inferred_type: str
    missing_count: int
    missing_percent: float
    distinct_count: int


class CSVProfileResponse(BaseModel):
    rows_profiled: int
    sampled: bool
    column_count: int
    columns: list[CSVColumnProfile]


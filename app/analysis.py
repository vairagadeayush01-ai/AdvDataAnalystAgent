"""Question to SQL workflow shared by API requests and queue workers."""

from sqlalchemy import text

from app.config import Settings
from app.gateway.executor import QueryGateway
from app.llm.groq_client import GroqAnalyst, ModelUnavailable
from app.schemas import AskResponse, QueryResponse
from app.semantic.metrics import load_metrics


def approved_schema(gateway: QueryGateway, settings: Settings) -> list[dict[str, str]]:
    clauses = []
    params: dict[str, str] = {}
    for index, (table_schema, table_name) in enumerate(sorted(settings.table_allowlist)):
        clauses.append(f"(table_schema = :schema_{index} AND table_name = :table_{index})")
        params[f"schema_{index}"] = table_schema
        params[f"table_{index}"] = table_name
    if not clauses:
        return []
    query = (
        "SELECT table_schema, table_name, column_name, data_type "
        "FROM information_schema.columns WHERE " + " OR ".join(clauses) +
        " ORDER BY table_schema, table_name, ordinal_position"
    )
    with gateway.engine.connect() as connection:
        rows = connection.execute(text(query), params).mappings().all()
    return [dict(row) for row in rows]


def answer_question(
    question: str,
    gateway: QueryGateway | None,
    analyst: GroqAnalyst | None,
    settings: Settings,
    schema_override: list[dict[str, str]] | None = None,
) -> AskResponse:
    if gateway is None:
        raise RuntimeError("No source database is configured")
    if analyst is None:
        raise ModelUnavailable("Set GROQ_API_KEY in the environment to analyze questions")
    schema = schema_override if schema_override is not None else approved_schema(gateway, settings)
    metrics = [definition.model_dump() for definition in load_metrics()]
    draft = analyst.draft(question, schema, metrics)
    if draft["clarification"]:
        return AskResponse(status="needs_clarification", clarification=draft["clarification"])
    if not draft["sql"]:
        raise ValueError("The model did not return a query")
    result = gateway.run(draft["sql"])
    return AskResponse(status="completed", sql=draft["sql"], result=QueryResponse(**result.__dict__))

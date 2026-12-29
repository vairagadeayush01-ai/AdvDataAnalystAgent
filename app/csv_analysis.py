"""Ephemeral, constrained question answering over one uploaded CSV."""

import threading
import time

import duckdb
import sqlglot
from sqlglot import exp

from app.config import Settings
from app.files import load_csv_frame
from app.gateway.validator import QueryRejected, validate_select
from app.llm.groq_client import GroqAnalyst
from app.schemas import AskResponse, QueryResponse


def validate_csv_sql(sql: str) -> str:
    validated = validate_select(sql, {("public", "uploaded_data")})
    tree = sqlglot.parse_one(validated.sql, read="postgres")
    if tree.find(exp.Join) or tree.find(exp.CTE) or tree.find(exp.Subquery):
        raise QueryRejected("CSV analysis allows one table and no joins or nested queries")
    tables = list(tree.find_all(exp.Table))
    if len(tables) != 1 or tables[0].name.lower() != "uploaded_data":
        raise QueryRejected("CSV analysis may read only the uploaded table")
    return validated.sql


def answer_csv_question(
    filename: str | None,
    content: bytes,
    question: str,
    settings: Settings,
    analyst: GroqAnalyst | None,
) -> AskResponse:
    if analyst is None:
        raise RuntimeError("Set GROQ_API_KEY in the local environment to analyze CSV files")
    if not question.strip() or len(question) > 4_000:
        raise ValueError("Question must contain between 1 and 4,000 characters")

    frame, _sampled = load_csv_frame(filename, content)
    connection = duckdb.connect(
        config={"threads": "1", "memory_limit": "256MB", "enable_external_access": "false"}
    )
    try:
        connection.register("_uploaded_frame", frame)
        connection.execute("CREATE SCHEMA IF NOT EXISTS public")
        connection.execute("SET schema = 'public'")
        connection.execute("CREATE TABLE uploaded_data AS SELECT * FROM _uploaded_frame")
        connection.unregister("_uploaded_frame")
        schema = [
            {
                "table_schema": "public",
                "table_name": "uploaded_data",
                "column_name": row[0],
                "data_type": row[1],
            }
            for row in connection.execute("DESCRIBE uploaded_data").fetchall()
        ]
        draft = analyst.draft(question, schema, [])
        if draft["clarification"]:
            return AskResponse(status="needs_clarification", clarification=draft["clarification"])
        if not draft["sql"]:
            raise ValueError("The model did not return a query")
        sql = validate_csv_sql(draft["sql"])

        started = time.perf_counter()
        timer = threading.Timer(settings.max_query_seconds, connection.interrupt)
        timer.start()
        try:
            result = connection.execute(sql)
            columns = [item[0] for item in result.description]
            rows = [dict(zip(columns, row, strict=True)) for row in result.fetchmany(settings.max_result_rows + 1)]
        except duckdb.InterruptException as exc:
            raise ValueError("CSV query exceeded the configured time limit") from exc
        except duckdb.Error as exc:
            raise ValueError("Generated CSV query could not be run") from exc
        finally:
            timer.cancel()

        truncated = len(rows) > settings.max_result_rows
        rows = rows[: settings.max_result_rows]
        return AskResponse(
            status="completed",
            sql=sql,
            result=QueryResponse(
                columns=columns,
                rows=rows,
                truncated=truncated,
                duration_ms=round((time.perf_counter() - started) * 1000),
                estimated_cost=None,
            ),
        )
    finally:
        connection.close()

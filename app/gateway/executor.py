import json
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.config import Settings
from app.gateway.validator import validate_select


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[dict[str, Any]]
    truncated: bool
    duration_ms: int
    estimated_cost: float


@dataclass
class QueryPlan:
    sql: str
    estimated_cost: float


class QueryGateway:
    def __init__(self, settings: Settings, engine: Engine | None = None):
        self.settings = settings
        self.engine = engine or create_engine(
            settings.database_url,
            pool_pre_ping=True,
            pool_size=1,
            max_overflow=0,
            pool_timeout=5,
            connect_args={"connect_timeout": 5, "sslmode": settings.database_sslmode}
            if not settings.database_url.startswith("sqlite")
            else {},
        )

    def _estimate_cost(self, connection, sql: str) -> float:
        explain = connection.exec_driver_sql("EXPLAIN (FORMAT JSON) " + sql).scalar_one()
        plan = explain if isinstance(explain, list) else json.loads(explain)
        return float(plan[0]["Plan"]["Total Cost"])

    def estimate(self, sql: str) -> QueryPlan:
        validated = validate_select(sql, self.settings.table_allowlist)
        with self.engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.exec_driver_sql("SET TRANSACTION READ ONLY")
                connection.exec_driver_sql(
                    f"SET LOCAL statement_timeout = '{self.settings.max_query_seconds}s'"
                )
                estimated_cost = self._estimate_cost(connection, validated.sql)
                transaction.commit()
            except Exception:
                transaction.rollback()
                raise
        return QueryPlan(sql=validated.sql, estimated_cost=estimated_cost)

    def run(
        self,
        sql: str,
        approved: bool = False,
        approved_cost_limit: float | None = None,
    ) -> QueryResult:
        validated = validate_select(sql, self.settings.table_allowlist)
        started = time.perf_counter()
        with self.engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.exec_driver_sql("SET TRANSACTION READ ONLY")
                connection.exec_driver_sql(
                    f"SET LOCAL statement_timeout = '{self.settings.max_query_seconds}s'"
                )
                estimated_cost = self._estimate_cost(connection, validated.sql)
                if approved and approved_cost_limit is None:
                    raise ValueError("Approved query is missing its approved planner cost")
                cost_limit = self.settings.max_explain_cost
                if approved:
                    cost_limit = min(
                        self.settings.max_approved_explain_cost,
                        approved_cost_limit * 1.25 + 1,
                    )
                if estimated_cost > cost_limit:
                    raise ValueError("Query exceeds the configured estimated-cost limit")

                result = connection.exec_driver_sql(validated.sql)
                columns = list(result.keys())
                rows = [dict(row._mapping) for row in result.fetchmany(self.settings.max_result_rows + 1)]
                truncated = len(rows) > self.settings.max_result_rows
                rows = rows[: self.settings.max_result_rows]
                transaction.commit()
            except Exception:
                transaction.rollback()
                raise
        return QueryResult(
            columns=columns,
            rows=rows,
            truncated=truncated,
            duration_ms=round((time.perf_counter() - started) * 1000),
            estimated_cost=estimated_cost,
        )


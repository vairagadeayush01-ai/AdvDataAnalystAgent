import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.analysis import answer_question as run_question
from app.analytics.contributions import ContributionError, decompose_contributions
from app.config import get_settings
from app.csv_analysis import answer_csv_question
from app.files import (
    CSVProfileError,
    CSVUploadSizeLimitMiddleware,
    MAX_CSV_BYTES,
    profile_csv,
    result_csv,
)
from app.gateway.executor import QueryGateway
from app.gateway.validator import QueryRejected
from app.jobs.celery_app import celery_app
from app.jobs.tasks import run_analysis
from app.llm.groq_client import GroqAnalyst, ModelUnavailable
from app.schemas import (
    AnalysisJobResponse,
    AnalysisResponse,
    AskRequest,
    AskResponse,
    ContributionAnalysisResponse,
    CSVProfileResponse,
    QueryApprovalDecision,
    QueryPlanResponse,
    QueryRequest,
    QueryResponse,
)
from app.semantic.metrics import load_metrics
from app.security import Principal, require_api_key, require_roles
from app.storage import Store

settings = get_settings()
app = FastAPI(title="Data Analyst Agent", version="0.1.0")
app.add_middleware(CSVUploadSizeLimitMiddleware)
gateway = QueryGateway(settings) if settings.database_url else None
analyst = GroqAnalyst(settings) if settings.groq_api_key else None
store = Store(settings)
WEB_INDEX = Path(__file__).resolve().parents[1] / "web" / "index.html"


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(WEB_INDEX)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "database": "configured" if gateway else "not_configured"}


@app.get("/ready")
def readiness() -> dict[str, str]:
    try:
        with store.engine.connect() as connection:
            revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            if revision != "20261229_0004":
                raise HTTPException(status_code=503, detail="Application database migration is pending")
        if gateway is not None:
            with gateway.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        client = Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        try:
            client.ping()
        finally:
            client.close()
    except (SQLAlchemyError, RedisError) as exc:
        raise HTTPException(status_code=503, detail="A required service is unavailable") from exc
    return {"status": "ready"}


@app.get("/v1/auth/config")
def auth_config() -> dict[str, object]:
    return {
        "oidc_enabled": bool(
            settings.oidc_issuer and settings.oidc_client_id and settings.oidc_redirect_uri
        ),
        "issuer": settings.oidc_issuer,
        "audience": settings.oidc_audience,
        "client_id": settings.oidc_client_id,
        "redirect_uri": settings.oidc_redirect_uri,
    }


@app.get("/v1/schema", dependencies=[Depends(require_api_key)])
def schema() -> dict[str, list[dict[str, str]]]:
    if gateway is None:
        raise HTTPException(status_code=503, detail="No source database is configured")
    # Use per-table predicates to avoid interpolating user-controlled identifiers.
    clauses = []
    params: dict[str, str] = {}
    for index, (table_schema, table_name) in enumerate(sorted(settings.table_allowlist)):
        clauses.append(f"(table_schema = :schema_{index} AND table_name = :table_{index})")
        params[f"schema_{index}"] = table_schema
        params[f"table_{index}"] = table_name
    if not clauses:
        return {"tables": []}
    query = (
        "SELECT table_schema, table_name, column_name, data_type "
        "FROM information_schema.columns WHERE " + " OR ".join(clauses) +
        " ORDER BY table_schema, table_name, ordinal_position"
    )
    try:
        with gateway.engine.connect() as connection:
            rows = connection.execute(text(query), params).mappings().all()
        return {"tables": [dict(row) for row in rows]}
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Could not read approved schema") from exc


@app.get("/v1/metrics", dependencies=[Depends(require_api_key)])
def metrics() -> dict[str, list[dict[str, object]]]:
    return {"metrics": [definition.model_dump() for definition in load_metrics()]}


@app.post(
    "/v1/query-plans",
    response_model=QueryPlanResponse,
    status_code=201,
    dependencies=[Depends(require_roles("admin", "analyst"))],
)
def create_query_plan(
    request: QueryRequest, principal: Principal = Depends(require_api_key)
) -> QueryPlanResponse:
    if gateway is None:
        raise HTTPException(status_code=503, detail="No source database is configured")
    try:
        plan = gateway.estimate(request.sql)
    except QueryRejected as exc:
        store.audit("query_plan", "rejected", request.sql, detail=str(exc),
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (ValueError, SQLAlchemyError) as exc:
        store.audit("query_plan", "failed", request.sql, detail=type(exc).__name__,
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=400, detail="Query plan could not be estimated") from exc

    digest = hashlib.sha256(plan.sql.encode()).hexdigest()
    if plan.estimated_cost > settings.max_approved_explain_cost:
        store.audit("query_plan", "rejected", plan.sql, detail="hard planner cost ceiling",
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=400, detail="Query exceeds the absolute planner cost ceiling")
    if plan.estimated_cost <= settings.max_explain_cost:
        store.audit("query_plan", "ready", plan.sql,
                    detail=f"estimated_cost={plan.estimated_cost}",
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        return QueryPlanResponse(
            status="ready", sql_hash=digest, sql=plan.sql, estimated_cost=plan.estimated_cost
        )

    expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    approval_id = store.create_query_approval(
        plan.sql,
        plan.estimated_cost,
        principal.organization_id,
        principal.subject,
        expires_at,
    )
    return QueryPlanResponse(
        id=approval_id,
        status="pending",
        sql_hash=digest,
        sql=plan.sql,
        estimated_cost=plan.estimated_cost,
        expires_at=expires_at.isoformat(),
    )


@app.get(
    "/v1/query-plans/{approval_id}",
    dependencies=[Depends(require_roles("admin", "analyst"))],
)
def get_query_plan(
    approval_id: str, principal: Principal = Depends(require_api_key)
) -> dict[str, object]:
    plan = store.get_query_approval(approval_id, principal.organization_id)
    if plan is None or (
        plan["requester_subject"] != principal.subject and "admin" not in principal.roles
    ):
        raise HTTPException(status_code=404, detail="Query plan not found")
    plan.pop("organization_id", None)
    plan.pop("requester_subject", None)
    return plan


@app.post(
    "/v1/query-plans/{approval_id}/decision",
    dependencies=[Depends(require_roles("admin"))],
)
def decide_query_plan(
    approval_id: str,
    decision: QueryApprovalDecision,
    principal: Principal = Depends(require_api_key),
) -> dict[str, str]:
    plan = store.get_query_approval(approval_id, principal.organization_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Query plan not found")
    if (
        plan["requester_subject"] == principal.subject
        and settings.app_env.lower() not in {"local", "test"}
    ):
        raise HTTPException(status_code=403, detail="A requester cannot approve their own query")
    status_value = store.decide_query_approval(
        approval_id,
        principal.organization_id,
        principal.subject,
        decision.approved,
        decision.detail,
    )
    if status_value is None:
        raise HTTPException(status_code=404, detail="Query plan not found")
    if status_value not in {"approved", "rejected"}:
        raise HTTPException(status_code=409, detail=f"Query plan is already {status_value}")
    return {"id": approval_id, "status": status_value}


@app.post(
    "/v1/query-plans/{approval_id}/execute",
    response_model=QueryResponse,
    dependencies=[Depends(require_roles("admin", "analyst"))],
)
def execute_approved_query(
    approval_id: str, principal: Principal = Depends(require_api_key)
) -> QueryResponse:
    if gateway is None:
        raise HTTPException(status_code=503, detail="No source database is configured")
    plan = store.get_query_approval(approval_id, principal.organization_id)
    if plan is None or (
        plan["requester_subject"] != principal.subject and "admin" not in principal.roles
    ):
        raise HTTPException(status_code=404, detail="Query plan not found")
    sql = store.begin_approved_query(approval_id, principal.organization_id)
    if sql is None:
        raise HTTPException(status_code=409, detail="Query plan is not approved or has expired")
    try:
        result = gateway.run(sql, approved=True, approved_cost_limit=plan["estimated_cost"])
    except QueryRejected as exc:
        store.finish_approved_query(
            approval_id, principal.organization_id, "failed", error=str(exc),
            actor_subject=principal.subject,
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (ValueError, SQLAlchemyError) as exc:
        store.finish_approved_query(
            approval_id,
            principal.organization_id,
            "failed",
            error="query_execution_failed",
            actor_subject=principal.subject,
        )
        raise HTTPException(status_code=400, detail="Approved query failed or exceeded a limit") from exc
    response = QueryResponse(**result.__dict__)
    store.finish_approved_query(
        approval_id,
        principal.organization_id,
        "completed",
        result=response.model_dump(mode="json"),
        actor_subject=principal.subject,
    )
    return response


@app.post("/v1/query", response_model=QueryResponse,
          dependencies=[Depends(require_roles("admin", "analyst"))])
def run_query(
    request: QueryRequest, principal: Principal = Depends(require_api_key)
) -> QueryResponse:
    if gateway is None:
        raise HTTPException(status_code=503, detail="No source database is configured")
    try:
        result = gateway.run(request.sql)
    except QueryRejected as exc:
        store.audit("query", "rejected", request.sql, detail=str(exc),
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        store.audit("query", "rejected", request.sql, detail=str(exc),
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        # Keep source error details and schema names out of the response.
        store.audit("query", "failed", request.sql, detail=type(exc).__name__,
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=400, detail="Query failed or exceeded a source limit") from exc
    store.audit("query", "completed", request.sql, result.__dict__,
                organization_id=principal.organization_id, actor_subject=principal.subject)
    return QueryResponse(**result.__dict__)


@app.post(
    "/v1/analytics/contributions",
    response_model=ContributionAnalysisResponse,
    dependencies=[Depends(require_roles("admin", "analyst"))],
)
def analyze_contributions(
    request: QueryRequest,
    top_n: int = Query(default=10, ge=1, le=100),
    principal: Principal = Depends(require_api_key),
) -> ContributionAnalysisResponse:
    if gateway is None:
        raise HTTPException(status_code=503, detail="No source database is configured")
    try:
        query_result = gateway.run(request.sql)
        if query_result.truncated:
            raise ContributionError("The result was truncated; contribution totals cannot be verified")
        analysis = decompose_contributions(query_result.rows, top_n=top_n)
    except QueryRejected as exc:
        store.audit("contribution", "rejected", request.sql, detail=str(exc),
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ContributionError as exc:
        store.audit("contribution", "unverified", request.sql, detail=str(exc),
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ValueError, SQLAlchemyError) as exc:
        store.audit("contribution", "failed", request.sql, detail=type(exc).__name__,
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=400, detail="Contribution query failed or exceeded a limit") from exc
    result = ContributionAnalysisResponse(
        **analysis,
        sql=request.sql,
        duration_ms=query_result.duration_ms,
        estimated_cost=query_result.estimated_cost,
    )
    store.audit(
        "contribution", "completed", request.sql,
        detail=f"verified {analysis['segments_returned']} segments",
        organization_id=principal.organization_id,
        actor_subject=principal.subject,
    )
    return result


def answer_question(question: str) -> AskResponse:
    if gateway is None:
        raise HTTPException(status_code=503, detail="No source database is configured")
    if analyst is None:
        raise HTTPException(status_code=503, detail="Set GROQ_API_KEY in the local environment")
    try:
        return run_question(question, gateway, analyst, settings, schema()["tables"])
    except QueryRejected as exc:
        raise HTTPException(status_code=400, detail=f"Generated query was rejected: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=400, detail="Query failed or exceeded a source limit") from exc
    except ModelUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/v1/ask", response_model=AskResponse,
          dependencies=[Depends(require_roles("admin", "analyst"))])
def ask(request: AskRequest, principal: Principal = Depends(require_api_key)) -> AskResponse:
    try:
        response = answer_question(request.question)
    except HTTPException as exc:
        store.audit("ask", "failed", detail=f"HTTP {exc.status_code}",
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise
    result = response.result.model_dump(mode="json") if response.result else None
    store.audit("ask", response.status, response.sql, result,
                organization_id=principal.organization_id, actor_subject=principal.subject)
    return response


@app.post("/v1/analyses", response_model=AnalysisResponse,
          dependencies=[Depends(require_roles("admin", "analyst"))])
def create_analysis(
    request: AskRequest, principal: Principal = Depends(require_api_key)
) -> AnalysisResponse:
    try:
        response = answer_question(request.question)
    except HTTPException as exc:
        store.audit("analysis", "failed", detail=f"HTTP {exc.status_code}",
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise
    response_json = response.model_dump(mode="json")
    analysis_id = store.save_analysis(
        request.question,
        response.status,
        response.sql,
        response_json,
        organization_id=principal.organization_id,
        user_subject=principal.subject,
    )
    return AnalysisResponse(
        id=analysis_id,
        response=response,
        created_at=datetime.now(timezone.utc).isoformat(),
    )


@app.post(
    "/v1/analysis-jobs",
    response_model=AnalysisJobResponse,
    status_code=202,
    dependencies=[Depends(require_roles("admin", "analyst"))],
)
def create_analysis_job(
    request: AskRequest,
    principal: Principal = Depends(require_api_key),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> AnalysisJobResponse:
    try:
        analysis_id, created = store.create_queued_analysis(
            request.question,
            principal.organization_id,
            principal.subject,
            idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    record = store.get_analysis(analysis_id, principal.organization_id)
    if created:
        try:
            run_analysis.apply_async(
                args=[analysis_id, principal.organization_id, principal.subject],
                task_id=analysis_id,
            )
        except Exception as exc:
            store.set_analysis_status(
                analysis_id,
                principal.organization_id,
                "failed",
                error_message="queue_unavailable",
                allowed_from=("queued",),
                actor_subject=principal.subject,
            )
            raise HTTPException(status_code=503, detail="Analysis queue is unavailable") from exc
    return AnalysisJobResponse(
        id=analysis_id,
        status=record["status"],
        created_at=record["created_at"].isoformat(),
    )


@app.get(
    "/v1/analyses",
    dependencies=[Depends(require_roles("admin", "analyst", "viewer", "auditor"))],
)
def list_analyses(
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_api_key),
) -> dict[str, list[dict[str, object]]]:
    return {
        "analyses": store.list_analyses(
            principal.organization_id,
            principal.subject,
            limit,
            offset,
            include_organization=bool(principal.roles.intersection({"admin", "auditor"})),
        )
    }


@app.get(
    "/v1/analyses/{analysis_id}",
    dependencies=[Depends(require_roles("admin", "analyst", "viewer", "auditor"))],
)
def get_analysis(
    analysis_id: str, principal: Principal = Depends(require_api_key)
) -> dict[str, object]:
    record = store.get_analysis(analysis_id, principal.organization_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Analysis not found")
    owner = record.pop("user_subject", None)
    if owner != principal.subject and not principal.roles.intersection(
        {"admin", "auditor"}
    ):
        raise HTTPException(status_code=404, detail="Analysis not found")
    return record


@app.post(
    "/v1/analyses/{analysis_id}/cancel",
    status_code=202,
    dependencies=[Depends(require_roles("admin", "analyst"))],
)
def cancel_analysis(
    analysis_id: str, principal: Principal = Depends(require_api_key)
) -> dict[str, str]:
    record = store.get_analysis(analysis_id, principal.organization_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Analysis not found")
    if record["user_subject"] != principal.subject and "admin" not in principal.roles:
        raise HTTPException(status_code=404, detail="Analysis not found")
    if record["status"] not in {"queued", "running"}:
        raise HTTPException(status_code=409, detail="Analysis is already finished")
    changed = store.set_analysis_status(
        analysis_id,
        principal.organization_id,
        "cancelled",
        allowed_from=("queued", "running"),
        actor_subject=principal.subject,
    )
    if not changed:
        raise HTTPException(status_code=409, detail="Analysis is already finished")
    try:
        celery_app.control.revoke(analysis_id, terminate=True, signal="SIGTERM")
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail="Cancellation was recorded, but worker signal failed"
        ) from exc
    return {"id": analysis_id, "status": "cancelled"}


@app.get(
    "/v1/analyses/{analysis_id}/export.csv",
    dependencies=[Depends(require_roles("admin", "analyst", "viewer", "auditor"))],
)
def export_analysis_csv(
    analysis_id: str, principal: Principal = Depends(require_api_key)
) -> Response:
    record = store.get_analysis(analysis_id, principal.organization_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Analysis not found")
    owner = record.pop("user_subject", None)
    if owner != principal.subject and not principal.roles.intersection(
        {"admin", "auditor"}
    ):
        raise HTTPException(status_code=404, detail="Analysis not found")
    response = record.get("result")
    result = response.get("result") if isinstance(response, dict) else None
    if not isinstance(result, dict) or not result.get("columns"):
        raise HTTPException(status_code=409, detail="This analysis has no tabular result to export")
    content = result_csv(result["columns"], result["rows"])
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="analysis-results.csv"'},
    )


@app.get("/v1/audit", dependencies=[Depends(require_roles("admin", "auditor"))])
def audit(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_api_key),
) -> dict[str, list[dict[str, object]]]:
    return {"events": store.list_audit(limit, offset, principal.organization_id)}


@app.post(
    "/v1/files/profile",
    response_model=CSVProfileResponse,
    dependencies=[Depends(require_roles("admin", "analyst"))],
)
async def profile_uploaded_csv(
    file: UploadFile = File(...), principal: Principal = Depends(require_api_key)
) -> CSVProfileResponse:
    content = await file.read(MAX_CSV_BYTES + 1)
    if len(content) > MAX_CSV_BYTES:
        store.audit("csv_profile", "rejected", detail="file exceeds upload size limit",
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=413, detail="CSV files must be 10 MB or smaller")
    try:
        result = profile_csv(file.filename, content)
    except CSVProfileError as exc:
        store.audit("csv_profile", "rejected", detail=str(exc),
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    store.audit(
        "csv_profile",
        "completed",
        detail=f"profiled {result['rows_profiled']} rows and {result['column_count']} columns",
        organization_id=principal.organization_id,
        actor_subject=principal.subject,
    )
    return CSVProfileResponse(**result)


@app.post("/v1/files/ask", response_model=AskResponse,
          dependencies=[Depends(require_roles("admin", "analyst"))])
async def ask_uploaded_csv(
    file: UploadFile = File(...),
    question: str = Form(..., min_length=1, max_length=4_000),
    principal: Principal = Depends(require_api_key),
) -> AskResponse:
    content = await file.read(MAX_CSV_BYTES + 1)
    if len(content) > MAX_CSV_BYTES:
        store.audit("csv_ask", "rejected", detail="file exceeds upload size limit",
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=413, detail="CSV files must be 10 MB or smaller")
    try:
        response = answer_csv_question(file.filename, content, question, settings, analyst)
    except CSVProfileError as exc:
        store.audit("csv_ask", "rejected", detail=str(exc),
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except QueryRejected as exc:
        store.audit("csv_ask", "rejected", detail=str(exc),
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=400, detail=f"Generated CSV query was rejected: {exc}") from exc
    except ValueError as exc:
        store.audit("csv_ask", "failed", detail=str(exc),
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ModelUnavailable, RuntimeError) as exc:
        store.audit("csv_ask", "failed", detail=type(exc).__name__,
                    organization_id=principal.organization_id, actor_subject=principal.subject)
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    result = response.result.model_dump(mode="json") if response.result else None
    store.audit("csv_ask", response.status, response.sql, result,
                organization_id=principal.organization_id, actor_subject=principal.subject)
    return response


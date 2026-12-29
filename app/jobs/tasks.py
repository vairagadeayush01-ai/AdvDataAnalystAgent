from sqlalchemy.exc import SQLAlchemyError

from app.analysis import answer_question
from app.config import get_settings
from app.gateway.executor import QueryGateway
from app.gateway.validator import QueryRejected
from app.llm.groq_client import GroqAnalyst, ModelUnavailable
from app.jobs.celery_app import celery_app
from app.storage import Store


@celery_app.task(name="analysis.run", max_retries=0)
def run_analysis(analysis_id: str, organization_id: str, user_subject: str) -> None:
    settings = get_settings()
    store = Store(settings)
    gateway = QueryGateway(settings) if settings.database_url else None
    analyst = GroqAnalyst(settings) if settings.groq_api_key else None
    try:
        record = store.get_analysis(analysis_id, organization_id)
        if record is None or record["status"] not in {"queued", "running"}:
            return
        if not store.set_analysis_status(
            analysis_id, organization_id, "running", allowed_from=("queued", "running"),
            actor_subject=user_subject,
        ):
            return
        response = answer_question(record["question"], gateway, analyst, settings)
        store.set_analysis_status(
            analysis_id,
            organization_id,
            response.status,
            result=response.model_dump(mode="json"),
            sql=response.sql,
            allowed_from=("running",),
            actor_subject=user_subject,
        )
    except Exception as exc:
        # Do not store provider/database messages; they may expose secrets or schema details.
        if isinstance(exc, QueryRejected):
            error = "Generated query did not pass safety checks."
        elif isinstance(exc, ModelUnavailable):
            error = "The model service is unavailable."
        elif isinstance(exc, SQLAlchemyError):
            error = "Source query failed or exceeded a limit."
        elif isinstance(exc, RuntimeError):
            error = "An analysis service is not configured."
        else:
            error = "Analysis could not complete."
        store.set_analysis_status(
            analysis_id,
            organization_id,
            "failed",
            error_message=error,
            allowed_from=("queued", "running"),
            actor_subject=user_subject,
        )
        raise
    finally:
        if gateway is not None:
            gateway.engine.dispose()
        store.close()

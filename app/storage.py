import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import DateTime, Float, Index, Integer, String, Text, create_engine, select
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.exc import IntegrityError

from app.config import Settings


class Base(DeclarativeBase):
    pass


class AnalysisRecord(Base):
    __tablename__ = "analyses"
    __table_args__ = (
        Index(
            "uq_analyses_org_idempotency_key",
            "organization_id",
            "idempotency_key",
            unique=True,
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    organization_id: Mapped[str] = mapped_column(String(255), index=True, default="local")
    user_subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    question: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32))
    sql: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AuditRecord(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    organization_id: Mapped[str] = mapped_column(String(255), index=True, default="local")
    actor_subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32))
    analysis_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    sql_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    row_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class QueryApprovalRecord(Base):
    __tablename__ = "query_approvals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    organization_id: Mapped[str] = mapped_column(String(255), index=True)
    requester_subject: Mapped[str] = mapped_column(String(255))
    approver_subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sql_text: Mapped[str] = mapped_column(Text)
    sql_hash: Mapped[str] = mapped_column(String(64))
    estimated_cost: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(32), index=True)
    decision_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def create_store(settings: Settings) -> tuple[Engine, sessionmaker]:
    url = make_url(settings.app_database_url)
    if url.get_backend_name() == "sqlite" and url.database not in (None, ":memory:"):
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        settings.app_database_url,
        connect_args={"check_same_thread": False} if url.get_backend_name() == "sqlite" else {},
        pool_pre_ping=True,
    )
    return engine, sessionmaker(engine, expire_on_commit=False)


class Store:
    def __init__(self, settings: Settings):
        self.engine, self.sessions = create_store(settings)
        # Local/test SQLite upgrades itself; staging and production use a release migration step.
        if settings.app_env.lower() in {"local", "test"} and self.engine.dialect.name == "sqlite":
            url = make_url(settings.app_database_url)
            if url.database in (None, ":memory:"):
                Base.metadata.create_all(self.engine)
            else:
                from alembic import command
                from alembic.config import Config

                root = Path(__file__).resolve().parents[1]
                migration_config = Config(str(root / "alembic.ini"))
                migration_config.attributes["app_database_url"] = settings.app_database_url
                command.upgrade(migration_config, "head")

    def create_query_approval(
        self,
        sql: str,
        estimated_cost: float,
        organization_id: str,
        requester_subject: str,
        expires_at: datetime,
    ) -> str:
        approval_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        with self.sessions.begin() as session:
            session.add(
                QueryApprovalRecord(
                    id=approval_id,
                    organization_id=organization_id,
                    requester_subject=requester_subject,
                    sql_text=sql,
                    sql_hash=hashlib.sha256(sql.encode()).hexdigest(),
                    estimated_cost=estimated_cost,
                    status="pending",
                    created_at=now,
                    updated_at=now,
                    expires_at=expires_at,
                )
            )
            self._add_audit(
                session, "query_approval", "pending", None, sql, None,
                detail=f"estimated_cost={estimated_cost}",
                organization_id=organization_id,
                actor_subject=requester_subject,
            )
        return approval_id

    def get_query_approval(
        self, approval_id: str, organization_id: str
    ) -> dict[str, Any] | None:
        with self.sessions() as session:
            record = session.scalar(
                select(QueryApprovalRecord).where(
                    QueryApprovalRecord.id == approval_id,
                    QueryApprovalRecord.organization_id == organization_id,
                )
            )
            if record is None:
                return None
            return {
                "id": record.id,
                "organization_id": record.organization_id,
                "requester_subject": record.requester_subject,
                "approver_subject": record.approver_subject,
                "sql": record.sql_text,
                "sql_hash": record.sql_hash,
                "estimated_cost": record.estimated_cost,
                "status": record.status,
                "decision_detail": record.decision_detail,
                "result": json.loads(record.result_json) if record.result_json else None,
                "error": record.error_message,
                "created_at": record.created_at,
                "expires_at": record.expires_at,
            }

    def decide_query_approval(
        self,
        approval_id: str,
        organization_id: str,
        approver_subject: str,
        approved: bool,
        detail: str | None,
    ) -> str | None:
        with self.sessions.begin() as session:
            record = session.scalar(
                select(QueryApprovalRecord)
                .where(
                    QueryApprovalRecord.id == approval_id,
                    QueryApprovalRecord.organization_id == organization_id,
                )
                .with_for_update()
            )
            if record is None:
                return None
            if record.status != "pending":
                return record.status
            now = datetime.now(timezone.utc)
            expiry = record.expires_at
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            if expiry <= now:
                record.status = "expired"
                record.updated_at = now
                return record.status
            record.status = "approved" if approved else "rejected"
            record.approver_subject = approver_subject
            record.decision_detail = detail
            record.updated_at = now
            self._add_audit(
                session,
                "query_approval",
                record.status,
                None,
                record.sql_text,
                None,
                detail=detail,
                organization_id=organization_id,
                actor_subject=approver_subject,
            )
            return record.status

    def begin_approved_query(self, approval_id: str, organization_id: str) -> str | None:
        with self.sessions.begin() as session:
            record = session.scalar(
                select(QueryApprovalRecord)
                .where(
                    QueryApprovalRecord.id == approval_id,
                    QueryApprovalRecord.organization_id == organization_id,
                )
                .with_for_update()
            )
            if record is None or record.status != "approved":
                return None
            now = datetime.now(timezone.utc)
            expiry = record.expires_at
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            if expiry <= now:
                record.status = "expired"
                record.updated_at = now
                return None
            record.status = "executing"
            record.updated_at = now
            return record.sql_text

    def finish_approved_query(
        self,
        approval_id: str,
        organization_id: str,
        status: str,
        result: dict[str, Any] | None = None,
        error: str | None = None,
        actor_subject: str | None = None,
    ) -> None:
        with self.sessions.begin() as session:
            record = session.scalar(
                select(QueryApprovalRecord).where(
                    QueryApprovalRecord.id == approval_id,
                    QueryApprovalRecord.organization_id == organization_id,
                )
            )
            if record is None or record.status != "executing":
                return
            record.status = status
            record.result_json = json.dumps(result, ensure_ascii=False) if result is not None else None
            record.error_message = error
            record.updated_at = datetime.now(timezone.utc)
            self._add_audit(
                session,
                "approved_query",
                status,
                None,
                record.sql_text,
                result,
                detail=error,
                organization_id=organization_id,
                actor_subject=actor_subject or record.requester_subject,
            )

    def save_analysis(
        self,
        question: str,
        status: str,
        sql: str | None,
        result: dict[str, Any] | None,
        organization_id: str = "local",
        user_subject: str | None = None,
    ) -> str:
        analysis_id = str(uuid.uuid4())
        safe_result = json.dumps(result, ensure_ascii=False) if result is not None else None
        with self.sessions.begin() as session:
            session.add(
                AnalysisRecord(
                    id=analysis_id,
                    organization_id=organization_id,
                    user_subject=user_subject,
                    question=question,
                    status=status,
                    sql=sql,
                    result_json=safe_result,
                    created_at=datetime.now(timezone.utc),
                )
            )
            self._add_audit(
                session, "analysis", status, analysis_id, sql, result,
                organization_id=organization_id, actor_subject=user_subject,
            )
        return analysis_id

    def create_queued_analysis(
        self,
        question: str,
        organization_id: str,
        user_subject: str,
        idempotency_key: str | None = None,
    ) -> tuple[str, bool]:
        """Create a durable queued record. Return its ID and whether it is new."""
        try:
            with self.sessions.begin() as session:
                if idempotency_key:
                    existing = session.scalar(
                        select(AnalysisRecord).where(
                            AnalysisRecord.organization_id == organization_id,
                            AnalysisRecord.idempotency_key == idempotency_key,
                        )
                    )
                    if existing is not None:
                        if existing.question != question or existing.user_subject != user_subject:
                            raise ValueError(
                                "Idempotency key was already used for a different analysis"
                            )
                        if (
                            existing.status == "failed"
                            and existing.error_message == "queue_unavailable"
                        ):
                            existing.status = "queued"
                            existing.error_message = None
                            self._add_audit(
                                session,
                                "analysis",
                                "queued",
                                existing.id,
                                None,
                                None,
                                organization_id=organization_id,
                                actor_subject=user_subject,
                            )
                            return existing.id, True
                        return existing.id, False

                analysis_id = str(uuid.uuid4())
                session.add(
                    AnalysisRecord(
                        id=analysis_id,
                        organization_id=organization_id,
                        user_subject=user_subject,
                        idempotency_key=idempotency_key,
                        question=question,
                        status="queued",
                        created_at=datetime.now(timezone.utc),
                    )
                )
                self._add_audit(
                    session, "analysis", "queued", analysis_id, None, None,
                    organization_id=organization_id, actor_subject=user_subject,
                )
        except IntegrityError:
            if not idempotency_key:
                raise
            with self.sessions() as session:
                existing = session.scalar(
                    select(AnalysisRecord).where(
                        AnalysisRecord.organization_id == organization_id,
                        AnalysisRecord.idempotency_key == idempotency_key,
                    )
                )
                if existing is None:
                    raise
                if existing.question != question or existing.user_subject != user_subject:
                    raise ValueError("Idempotency key was already used for a different analysis")
                return existing.id, False
        return analysis_id, True

    def set_analysis_status(
        self,
        analysis_id: str,
        organization_id: str,
        status: str,
        *,
        result: dict[str, Any] | None = None,
        sql: str | None = None,
        error_message: str | None = None,
        allowed_from: tuple[str, ...] | None = None,
        actor_subject: str | None = None,
    ) -> bool:
        with self.sessions.begin() as session:
            query = select(AnalysisRecord).where(
                AnalysisRecord.id == analysis_id,
                AnalysisRecord.organization_id == organization_id,
            )
            if allowed_from:
                query = query.where(AnalysisRecord.status.in_(allowed_from))
            record = session.scalar(query.with_for_update())
            if record is None:
                return False
            record.status = status
            record.sql = sql
            record.result_json = json.dumps(result, ensure_ascii=False) if result is not None else None
            record.error_message = error_message
            self._add_audit(
                session, "analysis", status, analysis_id, sql, result,
                detail=error_message, organization_id=organization_id,
                actor_subject=actor_subject or record.user_subject,
            )
        return True

    def audit(
        self,
        action: str,
        status: str,
        sql: str | None = None,
        result: dict[str, Any] | None = None,
        detail: str | None = None,
        organization_id: str = "local",
        actor_subject: str | None = None,
    ) -> None:
        with self.sessions.begin() as session:
            self._add_audit(
                session, action, status, None, sql, result, detail,
                organization_id=organization_id, actor_subject=actor_subject,
            )

    @staticmethod
    def _add_audit(
        session,
        action: str,
        status: str,
        analysis_id: str | None,
        sql: str | None,
        result: dict[str, Any] | None,
        detail: str | None = None,
        organization_id: str = "local",
        actor_subject: str | None = None,
    ) -> None:
        digest = hashlib.sha256(sql.encode()).hexdigest() if sql else None
        payload = result.get("result", result) if result else None
        if isinstance(payload, dict) and "result" in payload and isinstance(payload["result"], dict):
            payload = payload["result"]
        row_count = len(payload.get("rows", [])) if isinstance(payload, dict) else None
        session.add(
            AuditRecord(
                action=action,
                organization_id=organization_id,
                actor_subject=actor_subject,
                status=status,
                analysis_id=analysis_id,
                sql_hash=digest,
                row_count=row_count,
                detail=detail,
                created_at=datetime.now(timezone.utc),
            )
        )

    def get_analysis(
        self, analysis_id: str, organization_id: str = "local"
    ) -> dict[str, Any] | None:
        with self.sessions() as session:
            record = session.scalar(
                select(AnalysisRecord).where(
                    AnalysisRecord.id == analysis_id,
                    AnalysisRecord.organization_id == organization_id,
                )
            )
            if record is None:
                return None
            return {
                "id": record.id,
                "user_subject": record.user_subject,
                "question": record.question,
                "status": record.status,
                "sql": record.sql,
                "error": record.error_message,
                "result": json.loads(record.result_json) if record.result_json else None,
                "created_at": record.created_at,
            }

    def list_analyses(
        self,
        organization_id: str,
        user_subject: str,
        limit: int,
        offset: int,
        include_organization: bool = False,
    ) -> list[dict[str, Any]]:
        query = select(AnalysisRecord).where(AnalysisRecord.organization_id == organization_id)
        if not include_organization:
            query = query.where(AnalysisRecord.user_subject == user_subject)
        with self.sessions() as session:
            records = session.scalars(
                query.order_by(AnalysisRecord.created_at.desc()).offset(offset).limit(limit)
            ).all()
            return [
                {
                    "id": row.id,
                    "question": row.question,
                    "status": row.status,
                    "created_at": row.created_at,
                }
                for row in records
            ]

    def list_audit(
        self, limit: int, offset: int, organization_id: str = "local"
    ) -> list[dict[str, Any]]:
        with self.sessions() as session:
            records = session.scalars(
                select(AuditRecord)
                .where(AuditRecord.organization_id == organization_id)
                .order_by(AuditRecord.id.desc()).offset(offset).limit(limit)
            ).all()
            return [
                {
                    "id": row.id,
                    "actor_subject": row.actor_subject,
                    "action": row.action,
                    "status": row.status,
                    "analysis_id": row.analysis_id,
                    "sql_hash": row.sql_hash,
                    "row_count": row.row_count,
                    "detail": row.detail,
                    "created_at": row.created_at,
                }
                for row in records
            ]

    def close(self) -> None:
        self.engine.dispose()


store = Store


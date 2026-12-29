from celery import Celery

from app.config import get_settings

settings = get_settings()
celery_app = Celery(
    "data_analyst_agent",
    broker=settings.redis_url,
    include=["app.jobs.tasks"],
)
celery_app.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=100,
    task_soft_time_limit=150,
    task_time_limit=180,
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
)

from celery import Celery

from app.core.config import get_settings

celery_app = Celery("algotrade", broker=get_settings().redis_url, backend=get_settings().redis_url)
celery_app.conf.update(
    task_default_queue="default",
    task_routes={"app.workers.market.*": {"queue": "market"},
                 "app.workers.strategy.*": {"queue": "strategy"},
                 "app.workers.execution.*": {"queue": "execution"}},
    timezone="UTC", task_acks_late=True, worker_prefetch_multiplier=1,
)

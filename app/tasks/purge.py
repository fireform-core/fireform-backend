"""Celery beat task: purge form submissions older than RETENTION_PERIOD_DAYS.

Runs automatically if Celery Beat is configured. Can also be triggered manually
via the API endpoint POST /api/v1/forms/purge.
"""

import logging

from app.core.celery import celery_app
from app.core.config import RETENTION_PERIOD_DAYS
from app.db.database import get_session
from app.services.form import FormService

logger = logging.getLogger(__name__)


@celery_app.task(name="purge_old_submissions")
def purge_old_submissions(retention_days: int | None = None) -> dict:
    """Delete form submissions, and every copy of them, older than retention_days.

    Args:
        retention_days: Number of days to retain data. Defaults to the
            RETENTION_PERIOD_DAYS environment variable (default: 30).

    Returns:
        dict with purged_count, failed_count and retention_days_used.
    """
    days = retention_days if retention_days is not None else RETENTION_PERIOD_DAYS
    logger.info("Purging submissions older than %s days", days)

    session = next(get_session())
    try:
        result = FormService().purge_submissions(session, days)
        logger.info(
            "Purge complete: removed %d submissions and %d recordings, %d items could not be deleted",
            result.submissions,
            result.recordings,
            result.failed,
        )
        return {
            "purged_count": result.submissions,
            "failed_count": result.failed,
            "retention_days_used": days,
        }
    except Exception as exc:
        logger.exception("purge_old_submissions task failed: %s", exc)
        raise
    finally:
        session.close()

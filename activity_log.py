"""Structured in-memory and stream audit logging for SportSphere."""

from collections import deque
from datetime import datetime, timezone
import logging
import threading
from typing import Any

logger = logging.getLogger("sportsphere.audit")

_LOG_LOCK = threading.Lock()
_MAX_LOGS = 250
_ACTIVITY_LOGS: deque[dict[str, Any]] = deque(maxlen=_MAX_LOGS)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def log_activity(
    action: str,
    *,
    category: str = "system",
    level: str = "INFO",
    actor_id: str | None = None,
    actor_email: str | None = None,
    actor_role: str | None = None,
    target: str | None = None,
    details: str = "",
    ip_address: str | None = None,
) -> dict[str, Any]:
    """Record a structured audit event for the Admin dashboard and CloudWatch/stdout."""
    level_upper = level.upper()
    entry: dict[str, Any] = {
        "timestamp": _utc_now_iso(),
        "level": level_upper,
        "category": category.lower(),
        "action": action,
        "actor_id": actor_id or "anonymous",
        "actor_email": actor_email or "-",
        "actor_role": actor_role or "guest",
        "target": target or "-",
        "details": details,
        "ip_address": ip_address or "-",
    }

    with _LOG_LOCK:
        _ACTIVITY_LOGS.appendleft(entry)

    log_fn = getattr(logger, level_upper.lower(), logger.info)
    log_fn(
        "action=%s category=%s actor=%s(%s) target=%s ip=%s details=%s",
        action,
        entry["category"],
        entry["actor_email"],
        entry["actor_role"],
        entry["target"],
        entry["ip_address"],
        details,
    )
    return entry


def get_recent_logs(
    limit: int = 100,
    category: str | None = None,
    level: str | None = None,
) -> list[dict[str, Any]]:
    """Return recent activity logs filtered by optional category and level."""
    with _LOG_LOCK:
        items = list(_ACTIVITY_LOGS)

    if category and category != "all":
        cat_lower = category.lower()
        items = [entry for entry in items if entry["category"] == cat_lower]

    if level and level != "all":
        lvl_upper = level.upper()
        items = [entry for entry in items if entry["level"] == lvl_upper]

    return items[: max(1, min(limit, _MAX_LOGS))]


def get_log_summary() -> dict[str, int]:
    """Return aggregate counts by severity level."""
    with _LOG_LOCK:
        items = list(_ACTIVITY_LOGS)

    counts = {"total": len(items), "INFO": 0, "WARNING": 0, "ERROR": 0}
    for entry in items:
        lvl = entry["level"]
        if lvl in counts:
            counts[lvl] += 1
        else:
            counts["INFO"] += 1
    return counts


def clear_logs() -> None:
    """Clear the in-memory log buffer (intended for unit tests)."""
    with _LOG_LOCK:
        _ACTIVITY_LOGS.clear()

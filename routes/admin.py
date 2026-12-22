"""Administrator routes: platform oversight, user/event/booking management, and system health."""

from __future__ import annotations

import platform
import sys

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from activity_log import get_log_summary, get_recent_logs, log_activity
from auth_utils import get_current_user, role_required
from config import Config
import db
import sns_service

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/dashboard")
@role_required("admin")
def dashboard():
    """Admin command center with KPIs, cloud health, and recent activity."""
    users: list[dict] = []
    events: list[dict] = []
    bookings: list[dict] = []

    try:
        users = db.list_users()
        events = db.list_events()
        bookings = db.list_all_bookings()
    except db.DatabaseError as exc:
        flash(f"Some platform metrics could not be loaded: {exc}", "warning")

    confirmed_bookings = [b for b in bookings if b.get("booking_status") == "CONFIRMED"]
    total_revenue = sum(float(b.get("total_amount", 0)) for b in confirmed_bookings)
    tickets_sold = sum(int(b.get("tickets_count", 0)) for b in confirmed_bookings)
    total_capacity = sum(int(e.get("total_seats", 0)) for e in events)
    avg_occupancy = round((tickets_sold / total_capacity) * 100, 1) if total_capacity else 0.0

    role_counts = {
        "attendee": sum(1 for u in users if u.get("role") == "attendee"),
        "organizer": sum(1 for u in users if u.get("role") == "organizer"),
        "admin": sum(1 for u in users if u.get("role") == "admin"),
    }

    db_health = db.check_dynamodb_health()
    sns_health = sns_service.check_sns_health()
    recent_logs = get_recent_logs(limit=10)
    log_summary = get_log_summary()

    return render_template(
        "admin/dashboard.html",
        total_users=len(users),
        total_events=len(events),
        total_bookings=len(bookings),
        confirmed_bookings=len(confirmed_bookings),
        total_revenue=total_revenue,
        tickets_sold=tickets_sold,
        avg_occupancy=avg_occupancy,
        role_counts=role_counts,
        db_health=db_health,
        sns_health=sns_health,
        recent_logs=recent_logs,
        log_summary=log_summary,
    )


@admin_bp.route("/users")
@role_required("admin")
def users():
    """List and manage all platform users."""
    all_users: list[dict] = []
    try:
        all_users = db.list_users()
    except db.DatabaseError as exc:
        flash(f"Unable to load users: {exc}", "danger")
    return render_template("admin/users.html", users=all_users, roles=Config.ROLES)


@admin_bp.route("/users/<user_id>/role", methods=["POST"])
@role_required("admin")
def update_role(user_id: str):
    """Change a user's RBAC role."""
    actor = get_current_user()
    assert actor is not None
    new_role = request.form.get("role", "").strip().lower()

    if new_role not in Config.ROLES:
        flash("Invalid role selected.", "danger")
        return redirect(url_for("admin.users"))

    if user_id == actor["user_id"] and new_role != "admin":
        flash("You cannot demote your own administrator account.", "warning")
        return redirect(url_for("admin.users"))

    try:
        updated = db.update_user_role(user_id, new_role)
    except db.NotFoundError:
        abort(404)
    except db.DatabaseError as exc:
        flash(f"Could not update role: {exc}", "danger")
        return redirect(url_for("admin.users"))

    log_activity(
        "USER_ROLE_UPDATED",
        category="admin",
        actor_id=actor["user_id"],
        actor_email=actor["email"],
        actor_role=actor["role"],
        target=user_id,
        details=f"Updated {updated.get('email')} role to '{new_role}'.",
        ip_address=request.remote_addr,
    )
    flash(f"Updated {updated.get('name')}'s role to {new_role}.", "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<user_id>/delete", methods=["POST"])
@role_required("admin")
def delete_user(user_id: str):
    """Delete a user account (self-deletion prevented)."""
    actor = get_current_user()
    assert actor is not None

    if user_id == actor["user_id"]:
        flash("You cannot delete your own active administrator account.", "warning")
        return redirect(url_for("admin.users"))

    try:
        target = db.get_user_by_id(user_id)
        db.delete_user(user_id)
    except db.NotFoundError:
        abort(404)
    except db.DatabaseError as exc:
        flash(f"Could not delete user: {exc}", "danger")
        return redirect(url_for("admin.users"))

    log_activity(
        "USER_DELETED",
        category="admin",
        level="WARNING",
        actor_id=actor["user_id"],
        actor_email=actor["email"],
        actor_role=actor["role"],
        target=user_id,
        details=f"Deleted user {target.get('email') if target else user_id}.",
        ip_address=request.remote_addr,
    )
    flash("User account removed.", "info")
    return redirect(url_for("admin.users"))


@admin_bp.route("/events")
@role_required("admin")
def events():
    """Oversee all events across all organizers."""
    rows: list[dict] = []
    try:
        all_events = db.list_events()
        users_map = {u["user_id"]: u for u in db.list_users()}
        for evt in all_events:
            capacity = int(evt.get("total_seats", 0))
            sold = max(0, capacity - int(evt.get("available_seats", 0)))
            rows.append(
                {
                    "event": evt,
                    "organizer": users_map.get(evt.get("organizer_id", "")),
                    "sold": sold,
                    "occupancy": round((sold / capacity) * 100, 1) if capacity else 0.0,
                }
            )
    except db.DatabaseError as exc:
        flash(f"Unable to load events: {exc}", "danger")
    return render_template("admin/events.html", rows=rows)


@admin_bp.route("/bookings")
@role_required("admin")
def bookings():
    """Oversee all ticket bookings platform-wide."""
    rows: list[dict] = []
    total_revenue = 0.0
    try:
        all_bookings = db.list_all_bookings()
        users_map = {u["user_id"]: u for u in db.list_users()}
        events_map = {e["event_id"]: e for e in db.list_events()}
        for b in all_bookings:
            rows.append(
                {
                    "booking": b,
                    "attendee": users_map.get(b.get("user_id", "")),
                    "event": events_map.get(b.get("event_id", "")),
                }
            )
            if b.get("booking_status") == "CONFIRMED":
                total_revenue += float(b.get("total_amount", 0))
    except db.DatabaseError as exc:
        flash(f"Unable to load bookings: {exc}", "danger")
    return render_template("admin/bookings.html", rows=rows, total_revenue=total_revenue)


@admin_bp.route("/logs")
@role_required("admin")
def logs():
    """Inspect system health, AWS service diagnostics, and structured activity logs."""
    category = request.args.get("category", "all").strip().lower()
    level = request.args.get("level", "all").strip().upper()

    recent_logs = get_recent_logs(limit=150, category=category, level=level)
    log_summary = get_log_summary()
    db_health = db.check_dynamodb_health()
    sns_health = sns_service.check_sns_health()

    runtime_info = {
        "python_version": sys.version.split()[0],
        "platform": platform.platform(),
        "aws_region": Config.AWS_REGION,
        "flask_env": Config.FLASK_ENV,
        "sns_configured": bool(Config.SNS_TOPIC_ARN),
        "dynamodb_mode": "Local Endpoint" if Config.DYNAMODB_ENDPOINT_URL else "AWS Managed (IAM Role / Default Chain)",
    }

    return render_template(
        "admin/logs.html",
        logs=recent_logs,
        log_summary=log_summary,
        selected_category=category,
        selected_level=level,
        db_health=db_health,
        sns_health=sns_health,
        runtime_info=runtime_info,
    )

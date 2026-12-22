"""Organizer routes: event CRUD and live ticket sales / attendance tracking."""

from __future__ import annotations

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from activity_log import log_activity
from auth_utils import (
    get_current_user,
    parse_positive_int,
    parse_price,
    role_required,
    validate_event_date,
)
from config import Config
import db

organizer_bp = Blueprint("organizer", __name__, url_prefix="/organizer")


def _extract_event_form(form) -> tuple[dict, list[str]]:
    """Validate and parse create/edit event form data."""
    errors: list[str] = []
    title = form.get("title", "").strip()
    sport_type = form.get("sport_type", "").strip()
    venue = form.get("venue", "").strip()
    description = form.get("description", "").strip()
    raw_date = form.get("date", "")
    raw_seats = form.get("total_seats", "")
    raw_price = form.get("price", "")

    if len(title) < 3:
        errors.append("Event title must be at least 3 characters.")
    if sport_type not in Config.SPORT_TYPES:
        errors.append("Please select a valid sport category.")
    if len(venue) < 3:
        errors.append("Venue must be at least 3 characters.")

    parsed_date = raw_date
    try:
        parsed_date = validate_event_date(raw_date)
    except ValueError as exc:
        errors.append(str(exc))

    parsed_seats = 0
    try:
        parsed_seats = parse_positive_int(raw_seats, "Total seats", minimum=1)
        if parsed_seats > 200000:
            errors.append("Total seats cannot exceed 200,000.")
    except ValueError as exc:
        errors.append(str(exc))

    parsed_price = None
    try:
        parsed_price = parse_price(raw_price)
    except ValueError as exc:
        errors.append(str(exc))

    data = {
        "title": title,
        "sport_type": sport_type,
        "date": parsed_date,
        "venue": venue,
        "total_seats": parsed_seats if parsed_seats else raw_seats,
        "price": parsed_price if parsed_price is not None else raw_price,
        "description": description,
    }
    return data, errors


def _assert_can_manage(event: dict, user: dict) -> None:
    if user["role"] != "admin" and event.get("organizer_id") != user["user_id"]:
        abort(403)


@organizer_bp.route("/dashboard")
@role_required("organizer", "admin")
def dashboard():
    """Organizer overview with live seat occupancy, ticket sales, and revenue metrics."""
    user = get_current_user()
    assert user is not None

    event_rows: list[dict] = []
    total_revenue = 0.0
    total_sold = 0
    total_capacity = 0

    try:
        events = (
            db.list_events()
            if user["role"] == "admin"
            else db.list_events_by_organizer(user["user_id"])
        )
        all_bookings = db.list_all_bookings()

        revenue_by_event: dict[str, float] = {}
        confirmed_bookings_by_event: dict[str, int] = {}
        for b in all_bookings:
            if b.get("booking_status") == "CONFIRMED":
                eid = b.get("event_id", "")
                revenue_by_event[eid] = revenue_by_event.get(eid, 0.0) + float(
                    b.get("total_amount", 0)
                )
                confirmed_bookings_by_event[eid] = (
                    confirmed_bookings_by_event.get(eid, 0) + 1
                )

        for evt in events:
            eid = evt["event_id"]
            capacity = int(evt.get("total_seats", 0))
            available = int(evt.get("available_seats", 0))
            sold = max(0, capacity - available)
            occupancy = round((sold / capacity) * 100, 1) if capacity > 0 else 0.0
            rev = revenue_by_event.get(eid, 0.0)

            total_capacity += capacity
            total_sold += sold
            total_revenue += rev

            event_rows.append(
                {
                    "event": evt,
                    "sold": sold,
                    "occupancy": occupancy,
                    "revenue": rev,
                    "booking_count": confirmed_bookings_by_event.get(eid, 0),
                }
            )
    except db.DatabaseError as exc:
        flash(f"Unable to load organizer metrics: {exc}", "danger")

    overall_occupancy = (
        round((total_sold / total_capacity) * 100, 1) if total_capacity > 0 else 0.0
    )

    return render_template(
        "organizer/dashboard.html",
        event_rows=event_rows,
        total_events=len(event_rows),
        total_sold=total_sold,
        total_capacity=total_capacity,
        total_revenue=total_revenue,
        overall_occupancy=overall_occupancy,
    )


@organizer_bp.route("/events/new", methods=["GET", "POST"])
@role_required("organizer", "admin")
def create_event():
    """Create a new sports event."""
    user = get_current_user()
    assert user is not None

    if request.method == "POST":
        data, errors = _extract_event_form(request.form)
        if errors:
            for msg in errors:
                flash(msg, "danger")
            return (
                render_template(
                    "organizer/event_form.html",
                    mode="create",
                    event=data,
                    sport_types=Config.SPORT_TYPES,
                ),
                400,
            )

        try:
            created = db.create_event(
                title=data["title"],
                sport_type=data["sport_type"],
                date=data["date"],
                venue=data["venue"],
                total_seats=int(data["total_seats"]),
                price=data["price"],
                organizer_id=user["user_id"],
                description=data["description"],
            )
        except db.DatabaseError as exc:
            flash(f"Could not create event: {exc}", "danger")
            return (
                render_template(
                    "organizer/event_form.html",
                    mode="create",
                    event=data,
                    sport_types=Config.SPORT_TYPES,
                ),
                503,
            )

        log_activity(
            "EVENT_CREATED",
            category="event",
            actor_id=user["user_id"],
            actor_email=user["email"],
            actor_role=user["role"],
            target=created["event_id"],
            details=f"Created '{created['title']}' ({created['total_seats']} seats, ${float(created['price']):,.2f}).",
            ip_address=request.remote_addr,
        )
        flash(f"Event '{created['title']}' is now live!", "success")
        return redirect(url_for("organizer.dashboard"))

    return render_template(
        "organizer/event_form.html",
        mode="create",
        event={},
        sport_types=Config.SPORT_TYPES,
    )


@organizer_bp.route("/events/<event_id>/edit", methods=["GET", "POST"])
@role_required("organizer", "admin")
def edit_event(event_id: str):
    """Update an existing sports event."""
    user = get_current_user()
    assert user is not None

    try:
        existing = db.get_event_by_id(event_id)
    except db.DatabaseError as exc:
        flash(f"Unable to load event: {exc}", "danger")
        return redirect(url_for("organizer.dashboard"))

    if not existing:
        abort(404)
    _assert_can_manage(existing, user)

    if request.method == "POST":
        data, errors = _extract_event_form(request.form)
        data["event_id"] = event_id
        if errors:
            for msg in errors:
                flash(msg, "danger")
            return (
                render_template(
                    "organizer/event_form.html",
                    mode="edit",
                    event=data,
                    sport_types=Config.SPORT_TYPES,
                ),
                400,
            )

        try:
            updated = db.update_event(
                event_id,
                title=data["title"],
                sport_type=data["sport_type"],
                date=data["date"],
                venue=data["venue"],
                total_seats=int(data["total_seats"]),
                price=data["price"],
                description=data["description"],
            )
        except db.ConflictError as exc:
            flash(str(exc), "warning")
            return (
                render_template(
                    "organizer/event_form.html",
                    mode="edit",
                    event=data,
                    sport_types=Config.SPORT_TYPES,
                ),
                409,
            )
        except db.DatabaseError as exc:
            flash(f"Could not update event: {exc}", "danger")
            return (
                render_template(
                    "organizer/event_form.html",
                    mode="edit",
                    event=data,
                    sport_types=Config.SPORT_TYPES,
                ),
                503,
            )

        log_activity(
            "EVENT_UPDATED",
            category="event",
            actor_id=user["user_id"],
            actor_email=user["email"],
            actor_role=user["role"],
            target=event_id,
            details=f"Updated '{updated['title']}' ({updated['available_seats']}/{updated['total_seats']} seats available).",
            ip_address=request.remote_addr,
        )
        flash(f"Event '{updated['title']}' updated successfully.", "success")
        return redirect(url_for("organizer.dashboard"))

    return render_template(
        "organizer/event_form.html",
        mode="edit",
        event=existing,
        sport_types=Config.SPORT_TYPES,
    )


@organizer_bp.route("/events/<event_id>/delete", methods=["POST"])
@role_required("organizer", "admin")
def delete_event(event_id: str):
    """Delete a sports event."""
    user = get_current_user()
    assert user is not None

    try:
        existing = db.get_event_by_id(event_id)
    except db.DatabaseError as exc:
        flash(f"Unable to locate event: {exc}", "danger")
        return redirect(url_for("organizer.dashboard"))

    if not existing:
        abort(404)
    _assert_can_manage(existing, user)

    try:
        db.delete_event(event_id)
    except db.DatabaseError as exc:
        flash(f"Could not delete event: {exc}", "danger")
        return redirect(url_for("organizer.dashboard"))

    log_activity(
        "EVENT_DELETED",
        category="event",
        level="WARNING",
        actor_id=user["user_id"],
        actor_email=user["email"],
        actor_role=user["role"],
        target=event_id,
        details=f"Deleted event '{existing.get('title')}'.",
        ip_address=request.remote_addr,
    )
    flash(f"Event '{existing.get('title')}' has been deleted.", "info")

    if request.form.get("redirect_to") == "admin" and user["role"] == "admin":
        return redirect(url_for("admin.events"))
    return redirect(url_for("organizer.dashboard"))


@organizer_bp.route("/events/<event_id>/bookings")
@role_required("organizer", "admin")
def event_bookings(event_id: str):
    """Inspect ticket sales and attendee bookings for a specific event."""
    user = get_current_user()
    assert user is not None

    try:
        event = db.get_event_by_id(event_id)
    except db.DatabaseError as exc:
        flash(f"Unable to load event: {exc}", "danger")
        return redirect(url_for("organizer.dashboard"))

    if not event:
        abort(404)
    _assert_can_manage(event, user)

    rows: list[dict] = []
    confirmed_tickets = 0
    total_revenue = 0.0

    try:
        bookings = db.list_bookings_by_event(event_id)
        users_map = {u["user_id"]: u for u in db.list_users()}
        for b in bookings:
            rows.append({"booking": b, "attendee": users_map.get(b.get("user_id", ""))})
            if b.get("booking_status") == "CONFIRMED":
                confirmed_tickets += int(b.get("tickets_count", 0))
                total_revenue += float(b.get("total_amount", 0))
    except db.DatabaseError as exc:
        flash(f"Unable to load event bookings: {exc}", "danger")

    capacity = int(event.get("total_seats", 0))
    sold = max(0, capacity - int(event.get("available_seats", 0)))
    occupancy = round((sold / capacity) * 100, 1) if capacity > 0 else 0.0

    return render_template(
        "organizer/event_bookings.html",
        event=event,
        rows=rows,
        confirmed_tickets=confirmed_tickets,
        total_revenue=total_revenue,
        sold_seats=sold,
        occupancy=occupancy,
    )

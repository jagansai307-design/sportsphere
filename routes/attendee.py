"""Attendee routes: ticket booking, booking history, receipts, and cancellations."""

from __future__ import annotations

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from activity_log import log_activity
from auth_utils import get_current_user, login_required, parse_positive_int
from config import Config
import db
import sns_service

attendee_bp = Blueprint("attendee", __name__)


@attendee_bp.route("/events/<event_id>/book", methods=["POST"])
@login_required
def book_tickets(event_id: str):
    """Book tickets atomically and trigger an Amazon SNS confirmation alert."""
    user = get_current_user()
    assert user is not None

    try:
        tickets_count = parse_positive_int(
            request.form.get("tickets_count"), "Ticket quantity", minimum=1
        )
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("main.event_detail", event_id=event_id))

    if tickets_count > Config.MAX_TICKETS_PER_BOOKING:
        flash(
            f"You can book a maximum of {Config.MAX_TICKETS_PER_BOOKING} tickets per transaction.",
            "warning",
        )
        return redirect(url_for("main.event_detail", event_id=event_id))

    try:
        booking, updated_event = db.create_booking_atomic(
            user_id=user["user_id"],
            event_id=event_id,
            tickets_count=tickets_count,
        )
    except db.NotFoundError:
        abort(404)
    except db.InsufficientSeatsError as exc:
        flash(str(exc), "warning")
        return redirect(url_for("main.event_detail", event_id=event_id))
    except db.DatabaseError as exc:
        flash(f"Booking could not be completed: {exc}", "danger")
        return redirect(url_for("main.event_detail", event_id=event_id))

    sns_result = sns_service.publish_booking_confirmation(booking, updated_event, user)

    log_activity(
        "TICKETS_BOOKED",
        category="booking",
        actor_id=user["user_id"],
        actor_email=user["email"],
        actor_role=user["role"],
        target=booking["booking_id"],
        details=(
            f"Booked {tickets_count} ticket(s) for '{updated_event.get('title')}' "
            f"(${float(booking['total_amount']):,.2f}). "
            f"SNS={'SENT' if sns_result['success'] else ('SKIPPED' if sns_result['skipped'] else 'FAILED')}."
        ),
        ip_address=request.remote_addr,
    )

    if sns_result["success"]:
        flash(
            f"Booking confirmed! {tickets_count} ticket(s) reserved and confirmation alert sent via Amazon SNS.",
            "success",
        )
    elif sns_result["skipped"]:
        flash(
            f"Booking confirmed! {tickets_count} ticket(s) reserved. (SNS alerts disabled: set SNS_TOPIC_ARN to enable.)",
            "success",
        )
    else:
        flash(
            f"Booking confirmed! {tickets_count} ticket(s) reserved. Note: SNS alert delivery failed ({sns_result['error']}).",
            "warning",
        )

    return redirect(url_for("attendee.booking_receipt", booking_id=booking["booking_id"]))


@attendee_bp.route("/bookings")
@login_required
def booking_history():
    """Display the authenticated user's booking history."""
    user = get_current_user()
    assert user is not None

    enriched: list[dict] = []
    total_spent = 0.0
    total_tickets = 0
    confirmed_count = 0

    try:
        bookings = db.list_bookings_by_user(user["user_id"])
        events_map = {e["event_id"]: e for e in db.list_events()}
        for b in bookings:
            evt = events_map.get(b.get("event_id", ""))
            enriched.append({"booking": b, "event": evt})
            if b.get("booking_status") == "CONFIRMED":
                confirmed_count += 1
                total_spent += float(b.get("total_amount", 0))
                total_tickets += int(b.get("tickets_count", 0))
    except db.DatabaseError as exc:
        flash(f"Unable to load your bookings: {exc}", "danger")

    return render_template(
        "attendee/bookings.html",
        bookings=enriched,
        total_spent=total_spent,
        total_tickets=total_tickets,
        confirmed_count=confirmed_count,
    )


@attendee_bp.route("/bookings/<booking_id>")
@login_required
def booking_receipt(booking_id: str):
    """Display a printable ticket receipt for a specific booking."""
    user = get_current_user()
    assert user is not None

    try:
        booking = db.get_booking_by_id(booking_id)
    except db.DatabaseError as exc:
        flash(f"Unable to load receipt: {exc}", "danger")
        return redirect(url_for("attendee.booking_history"))

    if not booking:
        abort(404)

    # Allow access to booking owner, event organizer, or admin.
    event = None
    try:
        event = db.get_event_by_id(booking.get("event_id", ""))
    except db.DatabaseError:
        pass

    is_owner = booking.get("user_id") == user["user_id"]
    is_admin = user["role"] == "admin"
    is_event_organizer = bool(event and event.get("organizer_id") == user["user_id"])

    if not (is_owner or is_admin or is_event_organizer):
        abort(403)

    attendee = user
    if not is_owner:
        try:
            fetched = db.get_user_by_id(booking.get("user_id", ""))
            if fetched:
                attendee = fetched
        except db.DatabaseError:
            pass

    return render_template(
        "attendee/booking_receipt.html",
        booking=booking,
        event=event,
        attendee=attendee,
    )


@attendee_bp.route("/bookings/<booking_id>/cancel", methods=["POST"])
@login_required
def cancel_booking(booking_id: str):
    """Cancel a confirmed booking and atomically release seats back to the event."""
    user = get_current_user()
    assert user is not None

    try:
        booking = db.get_booking_by_id(booking_id)
    except db.DatabaseError as exc:
        flash(f"Unable to fetch booking: {exc}", "danger")
        return redirect(url_for("attendee.booking_history"))

    if not booking:
        abort(404)

    if booking.get("user_id") != user["user_id"] and user["role"] != "admin":
        abort(403)

    try:
        cancelled = db.cancel_booking_atomic(booking_id)
        event = db.get_event_by_id(cancelled.get("event_id", "")) or {
            "event_id": cancelled.get("event_id"),
            "title": "Sports Event",
            "venue": "TBA",
            "sport_type": "Sports",
        }
        attendee = db.get_user_by_id(cancelled.get("user_id", "")) or user
        sns_service.publish_booking_cancellation(cancelled, event, attendee)
    except db.ConflictError as exc:
        flash(str(exc), "warning")
        return redirect(url_for("attendee.booking_history"))
    except db.DatabaseError as exc:
        flash(f"Could not cancel booking: {exc}", "danger")
        return redirect(url_for("attendee.booking_history"))

    log_activity(
        "BOOKING_CANCELLED",
        category="booking",
        actor_id=user["user_id"],
        actor_email=user["email"],
        actor_role=user["role"],
        target=booking_id,
        details=f"Released {cancelled.get('tickets_count')} seat(s) for event {cancelled.get('event_id')}.",
        ip_address=request.remote_addr,
    )
    flash("Booking cancelled and seats have been returned to availability.", "info")

    if user["role"] == "admin" and request.form.get("redirect_to") == "admin":
        return redirect(url_for("admin.bookings"))
    return redirect(url_for("attendee.booking_history"))

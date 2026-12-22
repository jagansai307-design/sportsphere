"""Public routes: landing page, event catalog, event details, and health check."""

from __future__ import annotations

from flask import Blueprint, abort, flash, jsonify, render_template, request

from config import Config
import db
import sns_service

main_bp = Blueprint("main", __name__)


def _sport_badge_class(sport_type: str) -> str:
    mapping = {
        "football": "sport-football",
        "basketball": "sport-basketball",
        "cricket": "sport-cricket",
        "tennis": "sport-tennis",
        "motorsport": "sport-motorsport",
        "athletics": "sport-athletics",
        "badminton": "sport-badminton",
        "swimming": "sport-swimming",
        "rugby": "sport-rugby",
        "esports": "sport-esports",
    }
    return mapping.get((sport_type or "").strip().lower(), "sport-default")


@main_bp.route("/")
def index():
    """Render the SportSphere landing page with featured upcoming events."""
    events: list[dict] = []
    db_warning = False
    try:
        events = db.list_events()
    except db.DatabaseError as exc:
        db_warning = True
        flash(f"Live events could not be loaded right now: {exc}", "warning")

    featured_events = events[:6]
    total_events = len(events)
    total_available_seats = sum(int(e.get("available_seats", 0)) for e in events)
    total_sports = len({e.get("sport_type", "") for e in events if e.get("sport_type")})

    return render_template(
        "index.html",
        featured_events=featured_events,
        total_events=total_events,
        total_available_seats=total_available_seats,
        total_sports=total_sports,
        db_warning=db_warning,
        sport_badge_class=_sport_badge_class,
    )


@main_bp.route("/events")
def events():
    """Browse and filter all upcoming sports events."""
    sport_filter = request.args.get("sport", "all").strip()
    search_query = request.args.get("q", "").strip()
    only_available = request.args.get("available") == "1"

    all_events: list[dict] = []
    try:
        all_events = db.list_events(
            sport_type=sport_filter,
            search_query=search_query,
            only_available=only_available,
        )
    except db.DatabaseError as exc:
        flash(f"Unable to fetch events from DynamoDB: {exc}", "danger")

    return render_template(
        "events.html",
        events=all_events,
        sport_types=Config.SPORT_TYPES,
        selected_sport=sport_filter,
        search_query=search_query,
        only_available=only_available,
        sport_badge_class=_sport_badge_class,
    )


@main_bp.route("/events/<event_id>")
def event_detail(event_id: str):
    """Display full event details, live seat counter, and ticket booking form."""
    try:
        event = db.get_event_by_id(event_id)
    except db.DatabaseError as exc:
        flash(f"Unable to load event details: {exc}", "danger")
        return render_template("errors/error.html", code=503, title="Service Unavailable", message=str(exc)), 503

    if not event:
        abort(404)

    organizer_name = "SportSphere Organizer"
    organizer_id = event.get("organizer_id")
    if organizer_id:
        try:
            org = db.get_user_by_id(organizer_id)
            if org:
                organizer_name = org.get("name", organizer_name)
        except db.DatabaseError:
            pass

    total = max(1, int(event.get("total_seats", 1)))
    available = max(0, int(event.get("available_seats", 0)))
    sold = max(0, total - available)
    sold_pct = round((sold / total) * 100, 1)
    max_bookable = min(Config.MAX_TICKETS_PER_BOOKING, available)

    return render_template(
        "event_detail.html",
        event=event,
        organizer_name=organizer_name,
        sold_seats=sold,
        sold_pct=sold_pct,
        max_bookable=max_bookable,
        sport_badge_class=_sport_badge_class,
    )


@main_bp.route("/health")
def health():
    """JSON health endpoint for load balancers, EC2 monitoring, and uptime checks."""
    db_health = db.check_dynamodb_health()
    sns_health = sns_service.check_sns_health()
    overall_ok = db_health["healthy"]
    payload = {
        "service": Config.APP_NAME,
        "version": Config.APP_VERSION,
        "status": "ok" if overall_ok else "degraded",
        "aws_region": Config.AWS_REGION,
        "checks": {
            "dynamodb": db_health,
            "sns": sns_health,
        },
    }
    return jsonify(payload), (200 if overall_ok else 503)

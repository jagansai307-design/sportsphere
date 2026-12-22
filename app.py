"""SportSphere: Cloud-Based Sports Event Management and Ticketing Platform.

Application factory and entry point using modular Flask Blueprints,
Amazon DynamoDB (Boto3), and Amazon SNS (Boto3).
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import os

from flask import Flask, abort, render_template, request

from activity_log import log_activity
from auth_utils import get_csrf_token, get_current_user, validate_csrf_token
from config import Config
from routes.admin import admin_bp
from routes.attendee import attendee_bp
from routes.auth import auth_bp
from routes.main import main_bp
from routes.organizer import organizer_bp


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure the Flask application."""
    _configure_logging()

    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    if app.config.get("SECRET_KEY_IS_EPHEMERAL") and not app.config.get("TESTING"):
        app.logger.warning(
            "SECRET_KEY is not set in environment; generated ephemeral key. Set SECRET_KEY in .env for production."
        )

    # Register modular blueprints
    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(attendee_bp)
    app.register_blueprint(organizer_bp)
    app.register_blueprint(admin_bp)

    # CSRF protection for state-changing requests
    @app.before_request
    def csrf_protect():
        if app.config.get("CSRF_ENABLED", True) is False:
            return None
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            submitted = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
            if not validate_csrf_token(submitted):
                log_activity(
                    "CSRF_BLOCKED",
                    category="security",
                    level="WARNING",
                    actor_email=get_current_user()["email"] if get_current_user() else None,
                    target=request.path,
                    details=f"Invalid or missing CSRF token on {request.method}.",
                    ip_address=request.remote_addr,
                )
                abort(400, description="Your session expired or the security token was invalid. Please refresh and try again.")

    # Defensive HTTP security headers
    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    # Template context helpers
    @app.context_processor
    def inject_globals():
        return {
            "app_name": Config.APP_NAME,
            "current_user": get_current_user(),
            "csrf_token": get_csrf_token,
            "current_year": datetime.now(timezone.utc).year,
            "aws_region": Config.AWS_REGION,
        }

    # Jinja filters
    @app.template_filter("currency")
    def currency_filter(value) -> str:
        try:
            return f"${float(value):,.2f}"
        except (TypeError, ValueError):
            return "$0.00"

    @app.template_filter("pretty_date")
    def pretty_date_filter(value: str | None) -> str:
        if not value:
            return "TBA"
        cleaned = str(value).replace("Z", "")
        for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(cleaned, fmt)
                return dt.strftime("%b %d, %Y · %I:%M %p") if "H" in fmt else dt.strftime("%b %d, %Y")
            except ValueError:
                continue
        return str(value)

    @app.template_filter("short_date")
    def short_date_filter(value: str | None) -> str:
        if not value:
            return "TBA"
        cleaned = str(value).replace("Z", "")
        for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                return datetime.strptime(cleaned, fmt).strftime("%b %d, %Y")
            except ValueError:
                continue
        return str(value)

    # Error handlers
    @app.errorhandler(400)
    def bad_request(err):
        return (
            render_template(
                "errors/error.html",
                code=400,
                title="Bad Request",
                message=getattr(err, "description", "The request could not be processed."),
            ),
            400,
        )

    @app.errorhandler(403)
    def forbidden(_err):
        return (
            render_template(
                "errors/error.html",
                code=403,
                title="Access Restricted",
                message="You do not have permission to view this page with your current role.",
            ),
            403,
        )

    @app.errorhandler(404)
    def not_found(_err):
        return (
            render_template(
                "errors/error.html",
                code=404,
                title="Page Not Found",
                message="We couldn't find that event, booking, or page in SportSphere.",
            ),
            404,
        )

    @app.errorhandler(405)
    def method_not_allowed(_err):
        return (
            render_template(
                "errors/error.html",
                code=405,
                title="Method Not Allowed",
                message="That action is not supported on this endpoint.",
            ),
            405,
        )

    @app.errorhandler(500)
    def server_error(err):
        app.logger.exception("Unhandled server error: %s", err)
        log_activity(
            "INTERNAL_ERROR",
            category="system",
            level="ERROR",
            target=request.path,
            details=str(err),
            ip_address=request.remote_addr,
        )
        return (
            render_template(
                "errors/error.html",
                code=500,
                title="Something Went Wrong",
                message="An unexpected error occurred on our servers. Please try again shortly.",
            ),
            500,
        )

    log_activity(
        "APP_STARTED",
        category="system",
        details=f"SportSphere v{Config.APP_VERSION} initialized (region={Config.AWS_REGION}).",
    )
    return app


app = create_app()

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", Config.PORT)),
        debug=Config.DEBUG,
    )

"""Authentication, RBAC decorators, CSRF protection, and input validation."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import wraps
import hmac
import re
import secrets
from typing import Callable
from urllib.parse import urljoin, urlparse

from flask import abort, current_app, flash, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
CSRF_SESSION_KEY = "_csrf_token"


def hash_password(plain_password: str) -> str:
    """Hash a password using Werkzeug's PBKDF2/scrypt implementation."""
    return generate_password_hash(plain_password)


def verify_password(password_hash: str, plain_password: str) -> bool:
    """Verify a plaintext password against a stored hash."""
    if not password_hash or not plain_password:
        return False
    return check_password_hash(password_hash, plain_password)


def get_csrf_token() -> str:
    """Get or generate a per-session CSRF token."""
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = secrets.token_hex(32)
        session[CSRF_SESSION_KEY] = token
    return token


def validate_csrf_token(submitted_token: str | None) -> bool:
    """Constant-time validation of submitted CSRF token against session token."""
    session_token = session.get(CSRF_SESSION_KEY)
    if not session_token or not submitted_token:
        return False
    return hmac.compare_digest(str(session_token), str(submitted_token))


def is_safe_redirect_url(target: str | None) -> bool:
    """Ensure post-login redirects stay strictly on the same host."""
    if not target:
        return False
    ref_url = urlparse(request.host_url)
    test_url = urlparse(urljoin(request.host_url, target))
    return test_url.scheme in ("http", "https") and ref_url.netloc == test_url.netloc


def get_current_user() -> dict | None:
    """Return lightweight current user dict from session or None."""
    user_id = session.get("user_id")
    if not user_id:
        return None
    return {
        "user_id": user_id,
        "name": session.get("user_name", ""),
        "email": session.get("user_email", ""),
        "role": session.get("user_role", "attendee"),
    }


def login_user_session(user: dict) -> None:
    """Populate Flask session safely after authentication."""
    csrf_token = session.get(CSRF_SESSION_KEY)
    session.clear()
    if csrf_token:
        session[CSRF_SESSION_KEY] = csrf_token
    session["user_id"] = user["user_id"]
    session["user_name"] = user["name"]
    session["user_email"] = user["email"]
    session["user_role"] = user["role"]


def logout_user_session() -> None:
    """Clear the authenticated session."""
    session.clear()


def login_required(view: Callable) -> Callable:
    """Require an authenticated session."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            flash("Please sign in to access this page.", "warning")
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)

    return wrapped


def role_required(*allowed_roles: str) -> Callable:
    """Require the authenticated user to hold one of the specified roles."""

    def decorator(view: Callable) -> Callable:
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("user_id"):
                flash("Please sign in to access this page.", "warning")
                return redirect(
                    url_for("auth.login", next=request.full_path.rstrip("?"))
                )
            user_role = session.get("user_role")
            if user_role not in allowed_roles:
                current_app.logger.warning(
                    "Unauthorized role access: user=%s role=%s path=%s required=%s",
                    session.get("user_email"),
                    user_role,
                    request.path,
                    allowed_roles,
                )
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def is_valid_email(email: str) -> bool:
    return bool(email and EMAIL_REGEX.match(email.strip()))


def validate_password_strength(password: str) -> str | None:
    """Return an error message if password is too weak, otherwise None."""
    if not password or len(password) < 8:
        return "Password must be at least 8 characters long."
    if not any(ch.isalpha() for ch in password) or not any(
        ch.isdigit() for ch in password
    ):
        return "Password must contain at least one letter and one number."
    return None


def parse_positive_int(raw_value: str | None, field_name: str, minimum: int = 1) -> int:
    try:
        value = int(str(raw_value).strip())
    except (TypeError, ValueError):
        raise ValueError(f"{field_name} must be a whole number.")
    if value < minimum:
        raise ValueError(f"{field_name} must be at least {minimum}.")
    return value


def parse_price(raw_value: str | None) -> Decimal:
    try:
        value = Decimal(str(raw_value).strip())
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Ticket price must be a valid number.")
    if value < Decimal("0"):
        raise ValueError("Ticket price cannot be negative.")
    return value.quantize(Decimal("0.01"))


def validate_event_date(raw_date: str | None) -> str:
    """Validate ISO date or datetime string (YYYY-MM-DD or YYYY-MM-DDTHH:MM)."""
    value = (raw_date or "").strip()
    if not value:
        raise ValueError("Event date and time are required.")
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(value, fmt)
            return parsed.strftime("%Y-%m-%dT%H:%M") if "H" in fmt else parsed.strftime("%Y-%m-%dT18:00")
        except ValueError:
            continue
    raise ValueError("Event date must use YYYY-MM-DD or YYYY-MM-DDTHH:MM format.")

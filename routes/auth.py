"""Authentication and user profile routes."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from activity_log import log_activity
from auth_utils import (
    get_current_user,
    hash_password,
    is_safe_redirect_url,
    is_valid_email,
    login_required,
    login_user_session,
    logout_user_session,
    validate_password_strength,
    verify_password,
)
import db

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


def _redirect_for_role(role: str):
    if role == "admin":
        return redirect(url_for("admin.dashboard"))
    if role == "organizer":
        return redirect(url_for("organizer.dashboard"))
    return redirect(url_for("main.events"))


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    """Register a new attendee or organizer account."""
    if session.get("user_id"):
        return _redirect_for_role(session.get("user_role", "attendee"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        # Self-registration is restricted to attendee or organizer; admin is provisioned manually.
        requested_role = request.form.get("role", "attendee").strip().lower()
        role = requested_role if requested_role in ("attendee", "organizer") else "attendee"

        errors: list[str] = []
        if len(name) < 2:
            errors.append("Full name must be at least 2 characters.")
        if not is_valid_email(email):
            errors.append("Please enter a valid email address.")
        pw_error = validate_password_strength(password)
        if pw_error:
            errors.append(pw_error)
        if password != confirm_password:
            errors.append("Passwords do not match.")

        if errors:
            for msg in errors:
                flash(msg, "danger")
            return render_template("auth/register.html", form_data={"name": name, "email": email, "role": role}), 400

        try:
            user = db.create_user(
                name=name,
                email=email,
                password_hash=hash_password(password),
                role=role,
            )
        except db.DuplicateEmailError as exc:
            flash(str(exc), "warning")
            return render_template("auth/register.html", form_data={"name": name, "email": email, "role": role}), 409
        except db.DatabaseError as exc:
            flash(f"Registration failed: {exc}", "danger")
            return render_template("auth/register.html", form_data={"name": name, "email": email, "role": role}), 503

        login_user_session(user)
        log_activity(
            "USER_REGISTERED",
            category="auth",
            actor_id=user["user_id"],
            actor_email=user["email"],
            actor_role=user["role"],
            target=user["user_id"],
            details=f"New {user['role']} account registered.",
            ip_address=request.remote_addr,
        )
        flash(f"Welcome to SportSphere, {user['name']}! Your account is ready.", "success")
        return _redirect_for_role(user["role"])

    return render_template("auth/register.html", form_data={})


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    """Authenticate an existing user."""
    if session.get("user_id"):
        return _redirect_for_role(session.get("user_role", "attendee"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        next_url = request.form.get("next") or request.args.get("next")

        if not email or not password:
            flash("Please provide both your email and password.", "danger")
            return render_template("auth/login.html", email=email, next_url=next_url), 400

        try:
            user = db.get_user_by_email(email)
        except db.DatabaseError as exc:
            flash(f"Unable to sign in right now: {exc}", "danger")
            return render_template("auth/login.html", email=email, next_url=next_url), 503

        if not user or not verify_password(user.get("password_hash", ""), password):
            log_activity(
                "LOGIN_FAILED",
                category="auth",
                level="WARNING",
                actor_email=email,
                target=email,
                details="Invalid email or password attempt.",
                ip_address=request.remote_addr,
            )
            flash("Invalid email address or password.", "danger")
            return render_template("auth/login.html", email=email, next_url=next_url), 401

        login_user_session(user)
        log_activity(
            "USER_LOGIN",
            category="auth",
            actor_id=user["user_id"],
            actor_email=user["email"],
            actor_role=user["role"],
            target=user["user_id"],
            details="User signed in successfully.",
            ip_address=request.remote_addr,
        )
        flash(f"Welcome back, {user['name']}!", "success")

        if is_safe_redirect_url(next_url):
            return redirect(next_url)  # type: ignore[arg-type]
        return _redirect_for_role(user["role"])

    return render_template("auth/login.html", email="", next_url=request.args.get("next"))


@auth_bp.route("/logout", methods=["POST"])
def logout():
    """Sign out the current user safely via POST."""
    user = get_current_user()
    if user:
        log_activity(
            "USER_LOGOUT",
            category="auth",
            actor_id=user["user_id"],
            actor_email=user["email"],
            actor_role=user["role"],
            target=user["user_id"],
            details="User signed out.",
            ip_address=request.remote_addr,
        )
    logout_user_session()
    flash("You have been signed out.", "info")
    return redirect(url_for("main.index"))


@auth_bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    """View and update the authenticated user's display name."""
    user = get_current_user()
    assert user is not None

    if request.method == "POST":
        new_name = request.form.get("name", "").strip()
        if len(new_name) < 2:
            flash("Name must be at least 2 characters long.", "danger")
        else:
            try:
                updated = db.update_user_profile(user["user_id"], new_name)
                session["user_name"] = updated["name"]
                user["name"] = updated["name"]
                log_activity(
                    "PROFILE_UPDATED",
                    category="auth",
                    actor_id=user["user_id"],
                    actor_email=user["email"],
                    actor_role=user["role"],
                    target=user["user_id"],
                    details="Updated display name.",
                    ip_address=request.remote_addr,
                )
                flash("Your profile has been updated.", "success")
            except db.DatabaseError as exc:
                flash(f"Could not update profile: {exc}", "danger")

    return render_template("auth/profile.html", user=user)

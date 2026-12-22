"""Application configuration loaded from environment variables."""

import os
import secrets
from dotenv import load_dotenv

load_dotenv()


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int) -> int:
    try:
        return int(value) if value is not None else default
    except (TypeError, ValueError):
        return default


class Config:
    """Base configuration for SportSphere.

    AWS credentials are intentionally NOT stored here. Boto3 resolves
    credentials automatically via the default credential chain (IAM Role
    on EC2/ECS, AWS CLI profile, or environment session tokens).
    """

    APP_NAME = "SportSphere"
    APP_VERSION = "1.0.0"

    SECRET_KEY = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
    SECRET_KEY_IS_EPHEMERAL = not bool(os.environ.get("SECRET_KEY"))

    FLASK_ENV = os.environ.get("FLASK_ENV", "production")
    DEBUG = _parse_bool(os.environ.get("FLASK_DEBUG"), default=False)

    # Session Cookie Security
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _parse_bool(
        os.environ.get("SESSION_COOKIE_SECURE"), default=False
    )

    # AWS Cloud Settings
    AWS_REGION = os.environ.get("AWS_REGION", "us-east-1")
    SNS_TOPIC_ARN = os.environ.get("SNS_TOPIC_ARN", "").strip()
    DYNAMODB_ENDPOINT_URL = os.environ.get("DYNAMODB_ENDPOINT_URL", "").strip() or None

    # DynamoDB Table Names
    USERS_TABLE = os.environ.get("USERS_TABLE", "SportSphere_Users")
    EVENTS_TABLE = os.environ.get("EVENTS_TABLE", "SportSphere_Events")
    BOOKINGS_TABLE = os.environ.get("BOOKINGS_TABLE", "SportSphere_Bookings")

    # Application Rules
    MAX_TICKETS_PER_BOOKING = max(
        1, _parse_int(os.environ.get("MAX_TICKETS_PER_BOOKING"), default=10)
    )
    PORT = _parse_int(os.environ.get("PORT"), default=5000)

    # Valid Roles & Booking Statuses
    ROLES = ("attendee", "organizer", "admin")
    SPORT_TYPES = (
        "Football",
        "Basketball",
        "Cricket",
        "Tennis",
        "Motorsport",
        "Athletics",
        "Badminton",
        "Swimming",
        "Rugby",
        "Esports",
        "Other",
    )

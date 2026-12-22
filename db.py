"""Amazon DynamoDB data access layer for SportSphere.

Tables:
- SportSphere_Users    (PK: user_id)
- SportSphere_Events   (PK: event_id)
- SportSphere_Bookings (PK: booking_id)

Boto3 uses the default credential chain (IAM Roles on EC2/ECS). No AWS
credentials are ever hardcoded.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import logging
import time
from typing import Any
import uuid

import boto3
from boto3.dynamodb.conditions import Attr, Key
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from config import Config

logger = logging.getLogger("sportsphere.db")

_DYNAMODB_RESOURCE = None
_DYNAMODB_CLIENT = None
_SERIALIZER = TypeSerializer()
_DESERIALIZER = TypeDeserializer()


class DatabaseError(Exception):
    """Base error for DynamoDB operations."""


class NotFoundError(DatabaseError):
    """Raised when a requested item does not exist."""


class DuplicateEmailError(DatabaseError):
    """Raised when attempting to register an already used email address."""


class InsufficientSeatsError(DatabaseError):
    """Raised when requested tickets exceed available seats."""


class ConflictError(DatabaseError):
    """Raised when a state conflict prevents the operation."""


def get_dynamodb_resource():
    """Return a cached Boto3 DynamoDB resource."""
    global _DYNAMODB_RESOURCE
    if _DYNAMODB_RESOURCE is None:
        boto_cfg = BotoConfig(
            region_name=Config.AWS_REGION,
            retries={"max_attempts": 3, "mode": "standard"},
            connect_timeout=5,
            read_timeout=10,
        )
        kwargs: dict[str, Any] = {"config": boto_cfg}
        if Config.DYNAMODB_ENDPOINT_URL:
            kwargs["endpoint_url"] = Config.DYNAMODB_ENDPOINT_URL
        _DYNAMODB_RESOURCE = boto3.resource("dynamodb", **kwargs)
    return _DYNAMODB_RESOURCE


def get_dynamodb_client():
    """Return a cached low-level Boto3 DynamoDB client (for transactions)."""
    global _DYNAMODB_CLIENT
    if _DYNAMODB_CLIENT is None:
        boto_cfg = BotoConfig(
            region_name=Config.AWS_REGION,
            retries={"max_attempts": 3, "mode": "standard"},
            connect_timeout=5,
            read_timeout=10,
        )
        kwargs: dict[str, Any] = {"config": boto_cfg}
        if Config.DYNAMODB_ENDPOINT_URL:
            kwargs["endpoint_url"] = Config.DYNAMODB_ENDPOINT_URL
        _DYNAMODB_CLIENT = boto3.client("dynamodb", **kwargs)
    return _DYNAMODB_CLIENT


def reset_db_clients() -> None:
    """Reset cached DynamoDB handles (useful for tests)."""
    global _DYNAMODB_RESOURCE, _DYNAMODB_CLIENT
    _DYNAMODB_RESOURCE = None
    _DYNAMODB_CLIENT = None


def _table(name: str):
    return get_dynamodb_resource().Table(name)


def _serialize_item(item: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {k: _SERIALIZER.serialize(v) for k, v in item.items()}


def normalize_value(val: Any) -> Any:
    """Convert DynamoDB Decimal types into native int/float for Jinja & JSON."""
    if isinstance(val, Decimal):
        if val == int(val):
            return int(val)
        return float(val)
    if isinstance(val, list):
        return [normalize_value(x) for x in val]
    if isinstance(val, dict):
        return {k: normalize_value(v) for k, v in val.items()}
    return val


def normalize_item(item: dict[str, Any] | None) -> dict[str, Any] | None:
    if item is None:
        return None
    return {k: normalize_value(v) for k, v in item.items()}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _wrap_aws_error(exc: Exception, operation: str) -> DatabaseError:
    if isinstance(exc, NoCredentialsError):
        return DatabaseError(
            "AWS credentials not found. Attach an EC2 IAM Role or configure the AWS default credential chain."
        )
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "ClientError")
        msg = exc.response.get("Error", {}).get("Message", str(exc))
        logger.error("DynamoDB %s failed [%s]: %s", operation, code, msg)
        return DatabaseError(f"Database operation '{operation}' failed ({code}): {msg}")
    logger.error("DynamoDB %s error: %s", operation, exc)
    return DatabaseError(f"Database operation '{operation}' failed: {exc}")


def _scan_all(table, **kwargs) -> list[dict[str, Any]]:
    """Paginate cleanly through a DynamoDB scan."""
    items: list[dict[str, Any]] = []
    response = table.scan(**kwargs)
    items.extend(response.get("Items", []))
    while "LastEvaluatedKey" in response:
        response = table.scan(ExclusiveStartKey=response["LastEvaluatedKey"], **kwargs)
        items.extend(response.get("Items", []))
    return items


def _query_all(table, **kwargs) -> list[dict[str, Any]]:
    """Paginate cleanly through a DynamoDB query."""
    items: list[dict[str, Any]] = []
    response = table.query(**kwargs)
    items.extend(response.get("Items", []))
    while "LastEvaluatedKey" in response:
        response = table.query(ExclusiveStartKey=response["LastEvaluatedKey"], **kwargs)
        items.extend(response.get("Items", []))
    return items


# ---------------------------------------------------------------------------
# Users (SportSphere_Users)
# ---------------------------------------------------------------------------


def get_user_by_id(user_id: str) -> dict[str, Any] | None:
    try:
        res = _table(Config.USERS_TABLE).get_item(Key={"user_id": user_id})
        return normalize_item(res.get("Item"))
    except (ClientError, BotoCoreError) as exc:
        raise _wrap_aws_error(exc, "get_user_by_id")


def get_user_by_email(email: str) -> dict[str, Any] | None:
    email_norm = email.strip().lower()
    table = _table(Config.USERS_TABLE)
    try:
        items = _query_all(
            table,
            IndexName="email-index",
            KeyConditionExpression=Key("email").eq(email_norm),
        )
        return normalize_item(items[0]) if items else None
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in {"ValidationException", "ResourceNotFoundException"}:
            # Graceful fallback if the optional GSI has not been provisioned yet.
            try:
                items = _scan_all(table, FilterExpression=Attr("email").eq(email_norm))
                return normalize_item(items[0]) if items else None
            except (ClientError, BotoCoreError) as scan_exc:
                raise _wrap_aws_error(scan_exc, "get_user_by_email_scan")
        raise _wrap_aws_error(exc, "get_user_by_email")
    except BotoCoreError as exc:
        raise _wrap_aws_error(exc, "get_user_by_email")


def create_user(
    name: str,
    email: str,
    password_hash: str,
    role: str = "attendee",
    user_id: str | None = None,
) -> dict[str, Any]:
    email_norm = email.strip().lower()
    if get_user_by_email(email_norm):
        raise DuplicateEmailError("An account with this email address already exists.")

    item = {
        "user_id": user_id or f"usr_{uuid.uuid4().hex[:12]}",
        "name": name.strip(),
        "email": email_norm,
        "password_hash": password_hash,
        "role": role if role in Config.ROLES else "attendee",
        "created_at": utc_now_iso(),
    }
    try:
        _table(Config.USERS_TABLE).put_item(
            Item=item,
            ConditionExpression="attribute_not_exists(user_id)",
        )
        return normalize_item(item)  # type: ignore[return-value]
    except (ClientError, BotoCoreError) as exc:
        raise _wrap_aws_error(exc, "create_user")


def list_users() -> list[dict[str, Any]]:
    try:
        items = _scan_all(_table(Config.USERS_TABLE))
        users = [normalize_item(item) for item in items if item]
        users.sort(key=lambda u: (u.get("role", ""), u.get("name", "").lower()))  # type: ignore[union-attr]
        return users  # type: ignore[return-value]
    except (ClientError, BotoCoreError) as exc:
        raise _wrap_aws_error(exc, "list_users")


def update_user_role(user_id: str, new_role: str) -> dict[str, Any]:
    if new_role not in Config.ROLES:
        raise ValueError(f"Invalid role: {new_role}")
    try:
        res = _table(Config.USERS_TABLE).update_item(
            Key={"user_id": user_id},
            UpdateExpression="SET #r = :role",
            ExpressionAttributeNames={"#r": "role"},
            ExpressionAttributeValues={":role": new_role},
            ConditionExpression="attribute_exists(user_id)",
            ReturnValues="ALL_NEW",
        )
        return normalize_item(res.get("Attributes"))  # type: ignore[return-value]
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise NotFoundError("User not found.")
        raise _wrap_aws_error(exc, "update_user_role")
    except BotoCoreError as exc:
        raise _wrap_aws_error(exc, "update_user_role")


def update_user_profile(user_id: str, name: str) -> dict[str, Any]:
    try:
        res = _table(Config.USERS_TABLE).update_item(
            Key={"user_id": user_id},
            UpdateExpression="SET #n = :name",
            ExpressionAttributeNames={"#n": "name"},
            ExpressionAttributeValues={":name": name.strip()},
            ConditionExpression="attribute_exists(user_id)",
            ReturnValues="ALL_NEW",
        )
        return normalize_item(res.get("Attributes"))  # type: ignore[return-value]
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise NotFoundError("User not found.")
        raise _wrap_aws_error(exc, "update_user_profile")
    except BotoCoreError as exc:
        raise _wrap_aws_error(exc, "update_user_profile")


def delete_user(user_id: str) -> None:
    try:
        _table(Config.USERS_TABLE).delete_item(
            Key={"user_id": user_id},
            ConditionExpression="attribute_exists(user_id)",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise NotFoundError("User not found.")
        raise _wrap_aws_error(exc, "delete_user")
    except BotoCoreError as exc:
        raise _wrap_aws_error(exc, "delete_user")


# ---------------------------------------------------------------------------
# Events (SportSphere_Events)
# ---------------------------------------------------------------------------


def get_event_by_id(event_id: str) -> dict[str, Any] | None:
    try:
        res = _table(Config.EVENTS_TABLE).get_item(Key={"event_id": event_id})
        return normalize_item(res.get("Item"))
    except (ClientError, BotoCoreError) as exc:
        raise _wrap_aws_error(exc, "get_event_by_id")


def list_events(
    *,
    sport_type: str | None = None,
    search_query: str | None = None,
    only_available: bool = False,
) -> list[dict[str, Any]]:
    try:
        items = _scan_all(_table(Config.EVENTS_TABLE))
    except (ClientError, BotoCoreError) as exc:
        raise _wrap_aws_error(exc, "list_events")

    events: list[dict[str, Any]] = [normalize_item(i) for i in items if i]  # type: ignore[misc]

    if sport_type and sport_type.lower() != "all":
        sport_lower = sport_type.strip().lower()
        events = [e for e in events if str(e.get("sport_type", "")).lower() == sport_lower]

    if search_query and search_query.strip():
        q = search_query.strip().lower()
        events = [
            e
            for e in events
            if q in str(e.get("title", "")).lower()
            or q in str(e.get("venue", "")).lower()
            or q in str(e.get("sport_type", "")).lower()
            or q in str(e.get("description", "")).lower()
        ]

    if only_available:
        events = [e for e in events if int(e.get("available_seats", 0)) > 0]

    events.sort(key=lambda e: str(e.get("date", "")))
    return events


def list_events_by_organizer(organizer_id: str) -> list[dict[str, Any]]:
    table = _table(Config.EVENTS_TABLE)
    try:
        items = _query_all(
            table,
            IndexName="organizer_id-index",
            KeyConditionExpression=Key("organizer_id").eq(organizer_id),
        )
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in {"ValidationException", "ResourceNotFoundException"}:
            try:
                items = _scan_all(
                    table, FilterExpression=Attr("organizer_id").eq(organizer_id)
                )
            except (ClientError, BotoCoreError) as scan_exc:
                raise _wrap_aws_error(scan_exc, "list_events_by_organizer_scan")
        else:
            raise _wrap_aws_error(exc, "list_events_by_organizer")
    except BotoCoreError as exc:
        raise _wrap_aws_error(exc, "list_events_by_organizer")

    events: list[dict[str, Any]] = [normalize_item(i) for i in items if i]  # type: ignore[misc]
    events.sort(key=lambda e: str(e.get("date", "")))
    return events


def create_event(
    *,
    title: str,
    sport_type: str,
    date: str,
    venue: str,
    total_seats: int,
    price: Decimal,
    organizer_id: str,
    description: str = "",
    event_id: str | None = None,
) -> dict[str, Any]:
    item = {
        "event_id": event_id or f"evt_{uuid.uuid4().hex[:12]}",
        "title": title.strip(),
        "sport_type": sport_type.strip(),
        "date": date.strip(),
        "venue": venue.strip(),
        "total_seats": int(total_seats),
        "available_seats": int(total_seats),
        "price": Decimal(str(price)).quantize(Decimal("0.01")),
        "organizer_id": organizer_id,
        "description": description.strip(),
        "created_at": utc_now_iso(),
    }
    try:
        _table(Config.EVENTS_TABLE).put_item(
            Item=item,
            ConditionExpression="attribute_not_exists(event_id)",
        )
        return normalize_item(item)  # type: ignore[return-value]
    except (ClientError, BotoCoreError) as exc:
        raise _wrap_aws_error(exc, "create_event")


def update_event(
    event_id: str,
    *,
    title: str,
    sport_type: str,
    date: str,
    venue: str,
    total_seats: int,
    price: Decimal,
    description: str = "",
) -> dict[str, Any]:
    existing = get_event_by_id(event_id)
    if not existing:
        raise NotFoundError("Event not found.")

    old_total = int(existing.get("total_seats", 0))
    old_available = int(existing.get("available_seats", 0))
    sold_seats = max(0, old_total - old_available)

    if total_seats < sold_seats:
        raise ConflictError(
            f"Total seats cannot be reduced below {sold_seats} (tickets already sold)."
        )

    new_available = total_seats - sold_seats
    try:
        res = _table(Config.EVENTS_TABLE).update_item(
            Key={"event_id": event_id},
            UpdateExpression=(
                "SET title = :title, sport_type = :sport, #d = :date, "
                "venue = :venue, total_seats = :total, available_seats = :avail, "
                "price = :price, description = :desc, updated_at = :updated"
            ),
            ExpressionAttributeNames={"#d": "date"},
            ExpressionAttributeValues={
                ":title": title.strip(),
                ":sport": sport_type.strip(),
                ":date": date.strip(),
                ":venue": venue.strip(),
                ":total": int(total_seats),
                ":avail": int(new_available),
                ":price": Decimal(str(price)).quantize(Decimal("0.01")),
                ":desc": description.strip(),
                ":updated": utc_now_iso(),
            },
            ConditionExpression="attribute_exists(event_id)",
            ReturnValues="ALL_NEW",
        )
        return normalize_item(res.get("Attributes"))  # type: ignore[return-value]
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise NotFoundError("Event not found.")
        raise _wrap_aws_error(exc, "update_event")
    except BotoCoreError as exc:
        raise _wrap_aws_error(exc, "update_event")


def delete_event(event_id: str) -> None:
    try:
        _table(Config.EVENTS_TABLE).delete_item(
            Key={"event_id": event_id},
            ConditionExpression="attribute_exists(event_id)",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise NotFoundError("Event not found.")
        raise _wrap_aws_error(exc, "delete_event")
    except BotoCoreError as exc:
        raise _wrap_aws_error(exc, "delete_event")


# ---------------------------------------------------------------------------
# Bookings (SportSphere_Bookings) - Atomic Seat Management
# ---------------------------------------------------------------------------


def create_booking_atomic(
    *,
    user_id: str,
    event_id: str,
    tickets_count: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Atomically decrement event seats and create a confirmed booking.

    Uses DynamoDB TransactWriteItems so two simultaneous bookings can never
    oversell available_seats. Returns (booking_dict, updated_event_dict).
    """
    if tickets_count < 1:
        raise ValueError("You must book at least 1 ticket.")

    event = get_event_by_id(event_id)
    if not event:
        raise NotFoundError("The requested event does not exist.")

    available = int(event.get("available_seats", 0))
    if available < tickets_count:
        raise InsufficientSeatsError(
            f"Only {available} seat(s) remain for '{event.get('title')}'."
        )

    unit_price = Decimal(str(event.get("price", 0))).quantize(Decimal("0.01"))
    total_amount = (unit_price * Decimal(tickets_count)).quantize(Decimal("0.01"))
    booking_id = f"bkg_{uuid.uuid4().hex[:12]}"
    timestamp = utc_now_iso()

    booking_item = {
        "booking_id": booking_id,
        "user_id": user_id,
        "event_id": event_id,
        "tickets_count": int(tickets_count),
        "total_amount": total_amount,
        "booking_status": "CONFIRMED",
        "timestamp": timestamp,
    }

    try:
        client = get_dynamodb_client()
        client.transact_write_items(
            TransactItems=[
                {
                    "Update": {
                        "TableName": Config.EVENTS_TABLE,
                        "Key": {"event_id": {"S": event_id}},
                        "UpdateExpression": "SET available_seats = available_seats - :qty",
                        "ConditionExpression": "attribute_exists(event_id) AND available_seats >= :qty",
                        "ExpressionAttributeValues": {":qty": {"N": str(int(tickets_count))}},
                    }
                },
                {
                    "Put": {
                        "TableName": Config.BOOKINGS_TABLE,
                        "Item": _serialize_item(booking_item),
                        "ConditionExpression": "attribute_not_exists(booking_id)",
                    }
                },
            ]
        )
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code == "TransactionCanceledException":
            raise InsufficientSeatsError(
                "Seat availability changed during checkout. Please check remaining seats and try again."
            )
        raise _wrap_aws_error(exc, "create_booking_atomic")
    except BotoCoreError as exc:
        raise _wrap_aws_error(exc, "create_booking_atomic")

    updated_event = dict(event)
    updated_event["available_seats"] = available - int(tickets_count)
    return normalize_item(booking_item), normalize_item(updated_event)  # type: ignore[return-value]


def cancel_booking_atomic(booking_id: str) -> dict[str, Any]:
    """Atomically cancel a CONFIRMED booking and restore seats to the event."""
    booking = get_booking_by_id(booking_id)
    if not booking:
        raise NotFoundError("Booking not found.")
    if booking.get("booking_status") != "CONFIRMED":
        raise ConflictError("Only confirmed bookings can be cancelled.")

    event_id = str(booking.get("event_id", ""))
    qty = int(booking.get("tickets_count", 0))
    event = get_event_by_id(event_id) if event_id else None

    transact_items: list[dict[str, Any]] = [
        {
            "Update": {
                "TableName": Config.BOOKINGS_TABLE,
                "Key": {"booking_id": {"S": booking_id}},
                "UpdateExpression": "SET booking_status = :cancelled, cancelled_at = :ts",
                "ConditionExpression": "attribute_exists(booking_id) AND booking_status = :confirmed",
                "ExpressionAttributeValues": {
                    ":cancelled": {"S": "CANCELLED"},
                    ":confirmed": {"S": "CONFIRMED"},
                    ":ts": {"S": utc_now_iso()},
                },
            }
        }
    ]
    if event:
        transact_items.append(
            {
                "Update": {
                    "TableName": Config.EVENTS_TABLE,
                    "Key": {"event_id": {"S": event_id}},
                    "UpdateExpression": "SET available_seats = available_seats + :qty",
                    "ConditionExpression": "attribute_exists(event_id)",
                    "ExpressionAttributeValues": {":qty": {"N": str(qty)}},
                }
            }
        )

    try:
        get_dynamodb_client().transact_write_items(TransactItems=transact_items)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
            raise ConflictError("This booking was already cancelled or modified.")
        raise _wrap_aws_error(exc, "cancel_booking_atomic")
    except BotoCoreError as exc:
        raise _wrap_aws_error(exc, "cancel_booking_atomic")

    updated = dict(booking)
    updated["booking_status"] = "CANCELLED"
    return updated


def get_booking_by_id(booking_id: str) -> dict[str, Any] | None:
    try:
        res = _table(Config.BOOKINGS_TABLE).get_item(Key={"booking_id": booking_id})
        return normalize_item(res.get("Item"))
    except (ClientError, BotoCoreError) as exc:
        raise _wrap_aws_error(exc, "get_booking_by_id")


def list_bookings_by_user(user_id: str) -> list[dict[str, Any]]:
    table = _table(Config.BOOKINGS_TABLE)
    try:
        items = _query_all(
            table,
            IndexName="user_id-index",
            KeyConditionExpression=Key("user_id").eq(user_id),
        )
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in {"ValidationException", "ResourceNotFoundException"}:
            try:
                items = _scan_all(table, FilterExpression=Attr("user_id").eq(user_id))
            except (ClientError, BotoCoreError) as scan_exc:
                raise _wrap_aws_error(scan_exc, "list_bookings_by_user_scan")
        else:
            raise _wrap_aws_error(exc, "list_bookings_by_user")
    except BotoCoreError as exc:
        raise _wrap_aws_error(exc, "list_bookings_by_user")

    bookings: list[dict[str, Any]] = [normalize_item(i) for i in items if i]  # type: ignore[misc]
    bookings.sort(key=lambda b: str(b.get("timestamp", "")), reverse=True)
    return bookings


def list_bookings_by_event(event_id: str) -> list[dict[str, Any]]:
    table = _table(Config.BOOKINGS_TABLE)
    try:
        items = _query_all(
            table,
            IndexName="event_id-index",
            KeyConditionExpression=Key("event_id").eq(event_id),
        )
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in {"ValidationException", "ResourceNotFoundException"}:
            try:
                items = _scan_all(table, FilterExpression=Attr("event_id").eq(event_id))
            except (ClientError, BotoCoreError) as scan_exc:
                raise _wrap_aws_error(scan_exc, "list_bookings_by_event_scan")
        else:
            raise _wrap_aws_error(exc, "list_bookings_by_event")
    except BotoCoreError as exc:
        raise _wrap_aws_error(exc, "list_bookings_by_event")

    bookings: list[dict[str, Any]] = [normalize_item(i) for i in items if i]  # type: ignore[misc]
    bookings.sort(key=lambda b: str(b.get("timestamp", "")), reverse=True)
    return bookings


def list_all_bookings() -> list[dict[str, Any]]:
    try:
        items = _scan_all(_table(Config.BOOKINGS_TABLE))
        bookings: list[dict[str, Any]] = [normalize_item(i) for i in items if i]  # type: ignore[misc]
        bookings.sort(key=lambda b: str(b.get("timestamp", "")), reverse=True)
        return bookings
    except (ClientError, BotoCoreError) as exc:
        raise _wrap_aws_error(exc, "list_all_bookings")


# ---------------------------------------------------------------------------
# Health Check
# ---------------------------------------------------------------------------


def check_dynamodb_health() -> dict[str, Any]:
    """Inspect health of the three SportSphere DynamoDB tables."""
    start = time.perf_counter()
    table_names = [Config.USERS_TABLE, Config.EVENTS_TABLE, Config.BOOKINGS_TABLE]
    results: dict[str, Any] = {}
    all_healthy = True

    try:
        client = get_dynamodb_client()
        for tname in table_names:
            try:
                desc = client.describe_table(TableName=tname)["Table"]
                status = desc.get("TableStatus", "UNKNOWN")
                results[tname] = {
                    "status": status,
                    "item_count": desc.get("ItemCount", 0),
                    "healthy": status == "ACTIVE",
                }
                if status != "ACTIVE":
                    all_healthy = False
            except ClientError as exc:
                all_healthy = False
                results[tname] = {
                    "status": exc.response.get("Error", {}).get("Code", "ERROR"),
                    "item_count": 0,
                    "healthy": False,
                }
    except NoCredentialsError:
        return {
            "healthy": False,
            "status": "NO_CREDENTIALS",
            "region": Config.AWS_REGION,
            "endpoint": Config.DYNAMODB_ENDPOINT_URL or "AWS Managed",
            "latency_ms": round((time.perf_counter() - start) * 1000, 1),
            "tables": {t: {"status": "NO_CREDENTIALS", "item_count": 0, "healthy": False} for t in table_names},
            "detail": "No AWS credentials detected in default credential chain.",
        }
    except (ClientError, BotoCoreError) as exc:
        return {
            "healthy": False,
            "status": "ERROR",
            "region": Config.AWS_REGION,
            "endpoint": Config.DYNAMODB_ENDPOINT_URL or "AWS Managed",
            "latency_ms": round((time.perf_counter() - start) * 1000, 1),
            "tables": {t: {"status": "ERROR", "item_count": 0, "healthy": False} for t in table_names},
            "detail": str(exc),
        }

    return {
        "healthy": all_healthy,
        "status": "HEALTHY" if all_healthy else "DEGRADED",
        "region": Config.AWS_REGION,
        "endpoint": Config.DYNAMODB_ENDPOINT_URL or "AWS Managed",
        "latency_ms": round((time.perf_counter() - start) * 1000, 1),
        "tables": results,
        "detail": "All DynamoDB tables are active and reachable."
        if all_healthy
        else "One or more DynamoDB tables are missing or unavailable. Run db_init.py.",
    }

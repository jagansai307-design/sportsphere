"""Amazon SNS notification service for SportSphere.

Uses Boto3's default credential chain (IAM Role on EC2/ECS, environment or
shared credentials locally) and reads AWS_REGION / SNS_TOPIC_ARN from config.
No AWS credentials are ever hardcoded in this module.
"""

from __future__ import annotations

import logging
from typing import Any

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from config import Config

logger = logging.getLogger("sportsphere.sns")

_SNS_CLIENT = None


def get_sns_client(region_name: str | None = None):
    """Return a cached Boto3 SNS client using the default credential chain."""
    global _SNS_CLIENT
    target_region = region_name or Config.AWS_REGION
    if _SNS_CLIENT is None:
        boto_cfg = BotoConfig(
            region_name=target_region,
            retries={"max_attempts": 3, "mode": "standard"},
            connect_timeout=5,
            read_timeout=10,
        )
        _SNS_CLIENT = boto3.client("sns", config=boto_cfg)
    return _SNS_CLIENT


def reset_sns_client() -> None:
    """Reset the cached SNS client (useful for tests or region changes)."""
    global _SNS_CLIENT
    _SNS_CLIENT = None


def format_booking_confirmation_message(
    booking: dict[str, Any],
    event: dict[str, Any],
    attendee: dict[str, Any],
) -> tuple[str, str]:
    """Build (subject, message) strings for a confirmed ticket booking."""
    title = event.get("title", "Sports Event")
    subject = f"SportSphere Booking Confirmed: {title}"[:100]

    total_amount = float(booking.get("total_amount", 0))
    unit_price = float(event.get("price", 0))

    message = (
        "==================================================\n"
        "        SPORTSPHERE - TICKET CONFIRMATION\n"
        "==================================================\n\n"
        f"Hello {attendee.get('name', 'Sports Fan')},\n\n"
        "Your ticket booking has been confirmed! Present your Booking ID at the venue gate.\n\n"
        "BOOKING SUMMARY\n"
        "--------------------------------------------------\n"
        f"Booking ID    : {booking.get('booking_id')}\n"
        f"Status        : {booking.get('booking_status', 'CONFIRMED')}\n"
        f"Booked At     : {booking.get('timestamp')}\n\n"
        "EVENT DETAILS\n"
        "--------------------------------------------------\n"
        f"Event         : {title}\n"
        f"Sport         : {event.get('sport_type', 'Sports')}\n"
        f"Date & Time   : {str(event.get('date', 'TBA')).replace('T', ' ')}\n"
        f"Venue         : {event.get('venue', 'TBA')}\n\n"
        "PAYMENT SUMMARY\n"
        "--------------------------------------------------\n"
        f"Attendee Email: {attendee.get('email', '-')}\n"
        f"Tickets       : {booking.get('tickets_count', 1)}\n"
        f"Price / Ticket: ${unit_price:,.2f}\n"
        f"Total Amount  : ${total_amount:,.2f}\n\n"
        "Thank you for choosing SportSphere!\n"
        "Enjoy the match.\n"
        "=================================================="
    )
    return subject, message


def format_booking_cancellation_message(
    booking: dict[str, Any],
    event: dict[str, Any],
    attendee: dict[str, Any],
) -> tuple[str, str]:
    """Build (subject, message) strings for a cancelled ticket booking."""
    title = event.get("title", "Sports Event")
    subject = f"SportSphere Booking Cancelled: {title}"[:100]
    total_amount = float(booking.get("total_amount", 0))

    message = (
        "==================================================\n"
        "        SPORTSPHERE - BOOKING CANCELLATION\n"
        "==================================================\n\n"
        f"Hello {attendee.get('name', 'Sports Fan')},\n\n"
        "Your ticket booking has been cancelled and seats have been released.\n\n"
        f"Booking ID    : {booking.get('booking_id')}\n"
        f"Event         : {title}\n"
        f"Venue         : {event.get('venue', 'TBA')}\n"
        f"Tickets       : {booking.get('tickets_count', 1)}\n"
        f"Refund Amount : ${total_amount:,.2f}\n"
        "Status        : CANCELLED\n\n"
        "If you did not request this cancellation, please contact SportSphere support.\n"
        "=================================================="
    )
    return subject, message


def _publish_message(
    subject: str,
    message: str,
    message_attributes: dict[str, dict[str, str]],
    topic_arn: str | None = None,
) -> dict[str, Any]:
    """Publish a formatted alert to SNS with safe error handling."""
    arn = (topic_arn if topic_arn is not None else Config.SNS_TOPIC_ARN).strip()
    if not arn:
        logger.info("SNS_TOPIC_ARN not configured; skipping SNS publish for '%s'.", subject)
        return {
            "success": False,
            "skipped": True,
            "message_id": None,
            "error": "SNS_TOPIC_ARN is not configured.",
        }

    try:
        client = get_sns_client()
        response = client.publish(
            TopicArn=arn,
            Subject=subject[:100],
            Message=message,
            MessageAttributes=message_attributes,
        )
        message_id = response.get("MessageId")
        logger.info("SNS notification published. MessageId=%s Subject=%s", message_id, subject)
        return {
            "success": True,
            "skipped": False,
            "message_id": message_id,
            "error": None,
        }
    except NoCredentialsError:
        err = "AWS credentials not found. Attach an IAM Role or configure default AWS credentials."
        logger.warning("SNS publish failed: %s", err)
        return {"success": False, "skipped": False, "message_id": None, "error": err}
    except ClientError as exc:
        err_code = exc.response.get("Error", {}).get("Code", "ClientError")
        err_msg = exc.response.get("Error", {}).get("Message", str(exc))
        err = f"{err_code}: {err_msg}"
        logger.error("SNS ClientError while publishing notification: %s", err)
        return {"success": False, "skipped": False, "message_id": None, "error": err}
    except BotoCoreError as exc:
        err = str(exc)
        logger.error("SNS BotoCoreError while publishing notification: %s", err)
        return {"success": False, "skipped": False, "message_id": None, "error": err}


def publish_booking_confirmation(
    booking: dict[str, Any],
    event: dict[str, Any],
    attendee: dict[str, Any],
    topic_arn: str | None = None,
) -> dict[str, Any]:
    """Publish a booking confirmation alert to the configured Amazon SNS topic."""
    subject, message = format_booking_confirmation_message(booking, event, attendee)
    attributes = {
        "notification_type": {"DataType": "String", "StringValue": "BOOKING_CONFIRMED"},
        "booking_status": {
            "DataType": "String",
            "StringValue": str(booking.get("booking_status", "CONFIRMED")),
        },
        "sport_type": {
            "DataType": "String",
            "StringValue": str(event.get("sport_type", "Sports")),
        },
        "event_id": {
            "DataType": "String",
            "StringValue": str(event.get("event_id", "unknown")),
        },
    }
    return _publish_message(subject, message, attributes, topic_arn=topic_arn)


def publish_booking_cancellation(
    booking: dict[str, Any],
    event: dict[str, Any],
    attendee: dict[str, Any],
    topic_arn: str | None = None,
) -> dict[str, Any]:
    """Publish a booking cancellation alert to the configured Amazon SNS topic."""
    subject, message = format_booking_cancellation_message(booking, event, attendee)
    attributes = {
        "notification_type": {"DataType": "String", "StringValue": "BOOKING_CANCELLED"},
        "booking_status": {"DataType": "String", "StringValue": "CANCELLED"},
        "sport_type": {
            "DataType": "String",
            "StringValue": str(event.get("sport_type", "Sports")),
        },
        "event_id": {
            "DataType": "String",
            "StringValue": str(event.get("event_id", "unknown")),
        },
    }
    return _publish_message(subject, message, attributes, topic_arn=topic_arn)


def check_sns_health(topic_arn: str | None = None) -> dict[str, Any]:
    """Check whether SNS topic configuration is reachable (for Admin health view)."""
    arn = (topic_arn if topic_arn is not None else Config.SNS_TOPIC_ARN).strip()
    if not arn:
        return {
            "configured": False,
            "healthy": False,
            "status": "NOT_CONFIGURED",
            "topic_arn": "",
            "region": Config.AWS_REGION,
            "detail": "Set SNS_TOPIC_ARN in .env to enable automated ticket alerts.",
        }

    try:
        client = get_sns_client()
        attrs = client.get_topic_attributes(TopicArn=arn).get("Attributes", {})
        return {
            "configured": True,
            "healthy": True,
            "status": "HEALTHY",
            "topic_arn": arn,
            "region": Config.AWS_REGION,
            "subscriptions_confirmed": int(attrs.get("SubscriptionsConfirmed", 0)),
            "subscriptions_pending": int(attrs.get("SubscriptionsPending", 0)),
            "detail": "Connected to Amazon SNS topic successfully.",
        }
    except NoCredentialsError:
        return {
            "configured": True,
            "healthy": False,
            "status": "NO_CREDENTIALS",
            "topic_arn": arn,
            "region": Config.AWS_REGION,
            "detail": "No AWS credentials detected in default credential chain.",
        }
    except (ClientError, BotoCoreError) as exc:
        return {
            "configured": True,
            "healthy": False,
            "status": "ERROR",
            "topic_arn": arn,
            "region": Config.AWS_REGION,
            "detail": str(exc),
        }

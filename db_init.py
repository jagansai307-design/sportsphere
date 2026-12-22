"""Initialize and seed Amazon DynamoDB tables for SportSphere.

Usage:
    python db_init.py
    python db_init.py --skip-seed
    python db_init.py --region us-east-1

Creates three DynamoDB tables with ON_DEMAND (PAY_PER_REQUEST) capacity:
1. SportSphere_Users    (PK: user_id [S];    GSI: email-index)
2. SportSphere_Events   (PK: event_id [S];   GSI: organizer_id-index)
3. SportSphere_Bookings (PK: booking_id [S]; GSIs: user_id-index, event_id-index)

Uses Boto3's default credential chain (IAM Role on EC2, AWS CLI profile, or
temporary environment credentials). No credentials are hardcoded.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import sys
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError
from werkzeug.security import generate_password_hash

from config import Config


def get_table_definitions() -> list[dict[str, Any]]:
    """Return Cloud-ready DynamoDB CreateTable specifications."""
    return [
        {
            "TableName": Config.USERS_TABLE,
            "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "user_id", "AttributeType": "S"},
                {"AttributeName": "email", "AttributeType": "S"},
            ],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "email-index",
                    "KeySchema": [{"AttributeName": "email", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": Config.EVENTS_TABLE,
            "KeySchema": [{"AttributeName": "event_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "event_id", "AttributeType": "S"},
                {"AttributeName": "organizer_id", "AttributeType": "S"},
            ],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "organizer_id-index",
                    "KeySchema": [{"AttributeName": "organizer_id", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": Config.BOOKINGS_TABLE,
            "KeySchema": [{"AttributeName": "booking_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "booking_id", "AttributeType": "S"},
                {"AttributeName": "user_id", "AttributeType": "S"},
                {"AttributeName": "event_id", "AttributeType": "S"},
            ],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "user_id-index",
                    "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                },
                {
                    "IndexName": "event_id-index",
                    "KeySchema": [{"AttributeName": "event_id", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                },
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
    ]


def ensure_tables(dynamodb_client, dynamodb_resource) -> None:
    """Create missing DynamoDB tables idempotently and wait until ACTIVE."""
    existing_tables = set(dynamodb_client.list_tables().get("TableNames", []))
    for spec in get_table_definitions():
        name = spec["TableName"]
        if name in existing_tables:
            print(f"[SKIP] Table '{name}' already exists.")
            continue

        print(f"[CREATE] Creating table '{name}' ...")
        dynamodb_client.create_table(**spec)
        waiter = dynamodb_client.get_waiter("table_exists")
        waiter.wait(TableName=name, WaiterConfig={"Delay": 2, "MaxAttempts": 30})
        table = dynamodb_resource.Table(name)
        table.load()
        print(f"[READY] Table '{name}' is {table.table_status}.")


def _future_date(days_ahead: int, hour: int = 19, minute: int = 0) -> str:
    dt = datetime.now(timezone.utc) + timedelta(days=days_ahead)
    return dt.replace(hour=hour, minute=minute, second=0, microsecond=0).strftime(
        "%Y-%m-%dT%H:%M"
    )


def _past_timestamp(hours_ago: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def build_seed_data() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Generate deterministic, realistic sample records for all three tables."""
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Demo passwords are strictly for development/evaluation environments.
    # Rotate or delete seeded accounts before going live.
    users = [
        {
            "user_id": "usr_admin_001",
            "name": "Elena Vance",
            "email": "admin@sportsphere.io",
            "password_hash": generate_password_hash("Admin@12345"),
            "role": "admin",
            "created_at": now_iso,
        },
        {
            "user_id": "usr_org_001",
            "name": "Marcus Chen",
            "email": "organizer@sportsphere.io",
            "password_hash": generate_password_hash("Organizer@12345"),
            "role": "organizer",
            "created_at": now_iso,
        },
        {
            "user_id": "usr_org_002",
            "name": "Maya Patel",
            "email": "maya.events@sportsphere.io",
            "password_hash": generate_password_hash("Organizer@12345"),
            "role": "organizer",
            "created_at": now_iso,
        },
        {
            "user_id": "usr_att_001",
            "name": "Alex Rivera",
            "email": "alex.fan@sportsphere.io",
            "password_hash": generate_password_hash("Attendee@12345"),
            "role": "attendee",
            "created_at": now_iso,
        },
        {
            "user_id": "usr_att_002",
            "name": "Priya Nair",
            "email": "priya.sports@sportsphere.io",
            "password_hash": generate_password_hash("Attendee@12345"),
            "role": "attendee",
            "created_at": now_iso,
        },
        {
            "user_id": "usr_att_003",
            "name": "Jordan Lee",
            "email": "jordan.lee@sportsphere.io",
            "password_hash": generate_password_hash("Attendee@12345"),
            "role": "attendee",
            "created_at": now_iso,
        },
    ]

    events = [
        {
            "event_id": "evt_football_001",
            "title": "Champions Derby: Metro FC vs Harbor United",
            "sport_type": "Football",
            "date": _future_date(5, 19, 30),
            "venue": "Apex National Stadium, Gate A",
            "total_seats": 500,
            "available_seats": 494,
            "price": Decimal("65.00"),
            "organizer_id": "usr_org_001",
            "description": "High-stakes league clash under floodlights featuring the top two attacking sides in the division.",
            "created_at": now_iso,
        },
        {
            "event_id": "evt_basketball_002",
            "title": "Skyline Hoops Finals - Game 5",
            "sport_type": "Basketball",
            "date": _future_date(8, 20, 0),
            "venue": "Metro Arena, Downtown",
            "total_seats": 320,
            "available_seats": 315,
            "price": Decimal("89.50"),
            "organizer_id": "usr_org_001",
            "description": "Decisive championship matchup with live halftime showcase and courtside fan experiences.",
            "created_at": now_iso,
        },
        {
            "event_id": "evt_cricket_003",
            "title": "Twilight T20 Super Cup",
            "sport_type": "Cricket",
            "date": _future_date(12, 18, 0),
            "venue": "Emerald Oval Cricket Ground",
            "total_seats": 600,
            "available_seats": 596,
            "price": Decimal("42.00"),
            "organizer_id": "usr_org_002",
            "description": "Fast-paced 20-over night thriller complete with stadium DJ, food village, and fireworks finale.",
            "created_at": now_iso,
        },
        {
            "event_id": "evt_tennis_004",
            "title": "Grand Court Open: Men's & Women's Semifinals",
            "sport_type": "Tennis",
            "date": _future_date(15, 14, 0),
            "venue": "Centre Court Pavilion",
            "total_seats": 240,
            "available_seats": 238,
            "price": Decimal("110.00"),
            "organizer_id": "usr_org_002",
            "description": "Double-header semifinal action featuring seeded international contenders on championship hard court.",
            "created_at": now_iso,
        },
        {
            "event_id": "evt_motorsport_005",
            "title": "Apex Night Circuit Grand Prix",
            "sport_type": "Motorsport",
            "date": _future_date(20, 21, 0),
            "venue": "Harborfront Street Circuit",
            "total_seats": 400,
            "available_seats": 397,
            "price": Decimal("145.00"),
            "organizer_id": "usr_org_001",
            "description": "Adrenaline-charged twilight endurance sprint with pit-lane viewing terraces and live telemetry screens.",
            "created_at": now_iso,
        },
        {
            "event_id": "evt_athletics_006",
            "title": "City Track & Field Classic",
            "sport_type": "Athletics",
            "date": _future_date(24, 16, 30),
            "venue": "Olympic Heritage Track",
            "total_seats": 180,
            "available_seats": 180,
            "price": Decimal("28.00"),
            "organizer_id": "usr_org_002",
            "description": "Regional sprints, relays, and long-jump finals showcasing rising national athletes.",
            "created_at": now_iso,
        },
        {
            "event_id": "evt_badminton_007",
            "title": "Shuttle Masters Invitational",
            "sport_type": "Badminton",
            "date": _future_date(28, 17, 0),
            "venue": "Nordic Indoor Complex, Hall B",
            "total_seats": 150,
            "available_seats": 148,
            "price": Decimal("35.00"),
            "organizer_id": "usr_org_001",
            "description": "Electrifying singles and doubles knockouts featuring world-ranked indoor specialists.",
            "created_at": now_iso,
        },
        {
            "event_id": "evt_swimming_008",
            "title": "Aquatics Championship Gala",
            "sport_type": "Swimming",
            "date": _future_date(32, 15, 0),
            "venue": "Cascade Aquatics Center",
            "total_seats": 120,
            "available_seats": 120,
            "price": Decimal("30.00"),
            "organizer_id": "usr_org_002",
            "description": "Evening freestyle, butterfly, and medley relay finals inside a state-of-the-art 50m arena.",
            "created_at": now_iso,
        },
    ]

    bookings = [
        {
            "booking_id": "bkg_seed_001",
            "user_id": "usr_att_001",
            "event_id": "evt_football_001",
            "tickets_count": 4,
            "total_amount": Decimal("260.00"),
            "booking_status": "CONFIRMED",
            "timestamp": _past_timestamp(36),
        },
        {
            "booking_id": "bkg_seed_002",
            "user_id": "usr_att_002",
            "event_id": "evt_football_001",
            "tickets_count": 2,
            "total_amount": Decimal("130.00"),
            "booking_status": "CONFIRMED",
            "timestamp": _past_timestamp(28),
        },
        {
            "booking_id": "bkg_seed_003",
            "user_id": "usr_att_001",
            "event_id": "evt_basketball_002",
            "tickets_count": 5,
            "total_amount": Decimal("447.50"),
            "booking_status": "CONFIRMED",
            "timestamp": _past_timestamp(20),
        },
        {
            "booking_id": "bkg_seed_004",
            "user_id": "usr_att_003",
            "event_id": "evt_cricket_003",
            "tickets_count": 4,
            "total_amount": Decimal("168.00"),
            "booking_status": "CONFIRMED",
            "timestamp": _past_timestamp(14),
        },
        {
            "booking_id": "bkg_seed_005",
            "user_id": "usr_att_002",
            "event_id": "evt_tennis_004",
            "tickets_count": 2,
            "total_amount": Decimal("220.00"),
            "booking_status": "CONFIRMED",
            "timestamp": _past_timestamp(8),
        },
        {
            "booking_id": "bkg_seed_006",
            "user_id": "usr_att_003",
            "event_id": "evt_motorsport_005",
            "tickets_count": 3,
            "total_amount": Decimal("435.00"),
            "booking_status": "CONFIRMED",
            "timestamp": _past_timestamp(4),
        },
        {
            "booking_id": "bkg_seed_007",
            "user_id": "usr_att_001",
            "event_id": "evt_badminton_007",
            "tickets_count": 2,
            "total_amount": Decimal("70.00"),
            "booking_status": "CONFIRMED",
            "timestamp": _past_timestamp(2),
        },
    ]

    return users, events, bookings


def seed_table_idempotent(table, items: list[dict[str, Any]], pk_name: str) -> tuple[int, int]:
    """Insert sample items without overwriting existing rows."""
    inserted = 0
    skipped = 0
    for item in items:
        try:
            table.put_item(
                Item=item,
                ConditionExpression=f"attribute_not_exists({pk_name})",
            )
            inserted += 1
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                skipped += 1
            else:
                raise
    return inserted, skipped


def main() -> int:
    parser = argparse.ArgumentParser(description="Initialize and seed SportSphere DynamoDB tables.")
    parser.add_argument("--region", default=Config.AWS_REGION, help="AWS region name")
    parser.add_argument(
        "--endpoint-url",
        default=Config.DYNAMODB_ENDPOINT_URL,
        help="Optional DynamoDB Local endpoint URL",
    )
    parser.add_argument("--skip-seed", action="store_true", help="Create tables without inserting sample data")
    args = parser.parse_args()

    kwargs: dict[str, Any] = {"region_name": args.region}
    if args.endpoint_url:
        kwargs["endpoint_url"] = args.endpoint_url

    print(f"Connecting to DynamoDB (region={args.region}, endpoint={args.endpoint_url or 'AWS Managed'})...")
    try:
        client = boto3.client("dynamodb", **kwargs)
        resource = boto3.resource("dynamodb", **kwargs)

        ensure_tables(client, resource)

        if not args.skip_seed:
            users, events, bookings = build_seed_data()
            for table_name, items, pk in (
                (Config.USERS_TABLE, users, "user_id"),
                (Config.EVENTS_TABLE, events, "event_id"),
                (Config.BOOKINGS_TABLE, bookings, "booking_id"),
            ):
                inserted, skipped = seed_table_idempotent(resource.Table(table_name), items, pk)
                print(f"[SEED] {table_name}: inserted={inserted}, skipped={skipped}")

            print("\nDemo Accounts (development/evaluation only — change passwords in production):")
            print("  Admin     : admin@sportsphere.io     / Admin@12345")
            print("  Organizer : organizer@sportsphere.io / Organizer@12345")
            print("  Attendee  : alex.fan@sportsphere.io  / Attendee@12345")

        print("\nSportSphere DynamoDB initialization completed successfully.")
        return 0

    except NoCredentialsError:
        print(
            "\n[ERROR] AWS credentials not found. Attach an IAM Role on EC2 or run 'aws configure'.",
            file=sys.stderr,
        )
        return 1
    except (ClientError, BotoCoreError) as exc:
        print(f"\n[ERROR] DynamoDB setup failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

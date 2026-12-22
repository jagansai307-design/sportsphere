"""Comprehensive automated test suite for SportSphere.

Runs completely offline using an in-memory transactional DynamoDB fake and a
mocked Amazon SNS client. Verify with:
    pytest -v
"""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
import re
from typing import Any
from unittest.mock import patch

from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import ClientError
import pytest

from activity_log import clear_logs
from app import create_app
from auth_utils import hash_password
from config import Config
import db
import sns_service

_DESER = TypeDeserializer()


class FakeDynamoTable:
    """Minimal in-memory DynamoDB Table supporting SportSphere operations."""

    def __init__(self, store: dict[str, dict[str, dict[str, Any]]], name: str, pk: str):
        self.store = store
        self.name = name
        self.pk = pk
        self.store.setdefault(name, {})

    def _rows(self) -> dict[str, dict[str, Any]]:
        return self.store[self.name]

    def get_item(self, Key: dict[str, Any]):
        key_val = Key[self.pk]
        item = self._rows().get(key_val)
        return {"Item": deepcopy(item)} if item else {}

    def put_item(self, Item: dict[str, Any], ConditionExpression: str | None = None):
        pk_val = Item[self.pk]
        if ConditionExpression and "attribute_not_exists" in ConditionExpression:
            if pk_val in self._rows():
                raise ClientError(
                    {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Exists"}},
                    "PutItem",
                )
        self._rows()[pk_val] = deepcopy(Item)
        return {}

    def update_item(
        self,
        Key: dict[str, Any],
        UpdateExpression: str,
        ExpressionAttributeValues: dict[str, Any],
        ExpressionAttributeNames: dict[str, str] | None = None,
        ConditionExpression: str | None = None,
        ReturnValues: str = "NONE",
    ):
        pk_val = Key[self.pk]
        if ConditionExpression and "attribute_exists" in ConditionExpression and pk_val not in self._rows():
            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Missing"}},
                "UpdateItem",
            )
        item = self._rows()[pk_val]
        names = ExpressionAttributeNames or {}
        set_part = UpdateExpression.replace("SET ", "", 1)
        for assignment in set_part.split(","):
            lhs, rhs = [p.strip() for p in assignment.split("=", 1)]
            attr_name = names.get(lhs, lhs)
            item[attr_name] = deepcopy(ExpressionAttributeValues[rhs])
        if ReturnValues == "ALL_NEW":
            return {"Attributes": deepcopy(item)}
        return {}

    def delete_item(self, Key: dict[str, Any], ConditionExpression: str | None = None):
        pk_val = Key[self.pk]
        if ConditionExpression and "attribute_exists" in ConditionExpression and pk_val not in self._rows():
            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Missing"}},
                "DeleteItem",
            )
        self._rows().pop(pk_val, None)
        return {}

    def scan(self, **_kwargs):
        return {"Items": [deepcopy(v) for v in self._rows().values()]}

    def query(self, IndexName: str | None = None, KeyConditionExpression=None, **_kwargs):
        # Extract key name/value from boto3 Key(...).eq(...) expression
        expr = KeyConditionExpression.get_expression()
        key_name = expr["values"][0].name
        expected = expr["values"][1]
        matches = [deepcopy(v) for v in self._rows().values() if v.get(key_name) == expected]
        return {"Items": matches}


class FakeDynamoResource:
    def __init__(self, store: dict[str, dict[str, dict[str, Any]]]):
        self.store = store
        self.pks = {
            Config.USERS_TABLE: "user_id",
            Config.EVENTS_TABLE: "event_id",
            Config.BOOKINGS_TABLE: "booking_id",
        }

    def Table(self, name: str):
        return FakeDynamoTable(self.store, name, self.pks[name])


class FakeDynamoClient:
    """In-memory transactional DynamoDB client mirroring TransactWriteItems."""

    def __init__(self, store: dict[str, dict[str, dict[str, Any]]]):
        self.store = store
        self.pks = {
            Config.USERS_TABLE: "user_id",
            Config.EVENTS_TABLE: "event_id",
            Config.BOOKINGS_TABLE: "booking_id",
        }

    def _deserialize(self, av_map: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return {k: _DESER.deserialize(v) for k, v in av_map.items()}

    def transact_write_items(self, TransactItems: list[dict[str, Any]]):
        snapshot = deepcopy(self.store)
        try:
            for action in TransactItems:
                if "Update" in action:
                    u = action["Update"]
                    tname = u["TableName"]
                    pk_name = self.pks[tname]
                    key_val = self._deserialize(u["Key"])[pk_name]
                    rows = self.store.setdefault(tname, {})
                    if key_val not in rows:
                        raise ValueError("Missing item")
                    item = rows[key_val]
                    vals = self._deserialize(u.get("ExpressionAttributeValues", {}))
                    cond = u.get("ConditionExpression", "")
                    expr = u["UpdateExpression"]

                    if "available_seats >= :qty" in cond:
                        if int(item.get("available_seats", 0)) < int(vals[":qty"]):
                            raise ValueError("Insufficient seats")
                    if "booking_status = :confirmed" in cond:
                        if item.get("booking_status") != vals[":confirmed"]:
                            raise ValueError("Not confirmed")

                    if "available_seats = available_seats - :qty" in expr:
                        item["available_seats"] = int(item["available_seats"]) - int(vals[":qty"])
                    elif "available_seats = available_seats + :qty" in expr:
                        item["available_seats"] = int(item["available_seats"]) + int(vals[":qty"])
                    elif "booking_status = :cancelled" in expr:
                        item["booking_status"] = vals[":cancelled"]
                        item["cancelled_at"] = vals[":ts"]

                elif "Put" in action:
                    p = action["Put"]
                    tname = p["TableName"]
                    pk_name = self.pks[tname]
                    item = self._deserialize(p["Item"])
                    rows = self.store.setdefault(tname, {})
                    if item[pk_name] in rows:
                        raise ValueError("Duplicate item")
                    rows[item[pk_name]] = item
            return {}
        except ValueError:
            self.store.clear()
            self.store.update(snapshot)
            raise ClientError(
                {"Error": {"Code": "TransactionCanceledException", "Message": "Condition failed"}},
                "TransactWriteItems",
            )

    def describe_table(self, TableName: str):
        return {
            "Table": {
                "TableStatus": "ACTIVE",
                "ItemCount": len(self.store.get(TableName, {})),
            }
        }


class FakeSNSClient:
    def __init__(self):
        self.published: list[dict[str, Any]] = []

    def publish(self, **kwargs):
        self.published.append(kwargs)
        return {"MessageId": f"msg-{len(self.published)}"}

    def get_topic_attributes(self, TopicArn: str):
        return {
            "Attributes": {
                "SubscriptionsConfirmed": "2",
                "SubscriptionsPending": "0",
            }
        }


def _extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match, "CSRF token missing from rendered HTML form"
    return match.group(1)


@pytest.fixture()
def env():
    """Provide an isolated Flask test client wired to fake DynamoDB & SNS."""
    clear_logs()
    store: dict[str, dict[str, dict[str, Any]]] = {
        Config.USERS_TABLE: {
            "usr_admin": {
                "user_id": "usr_admin",
                "name": "Admin User",
                "email": "admin@sportsphere.io",
                "password_hash": hash_password("Admin@12345"),
                "role": "admin",
                "created_at": "2026-01-01T00:00:00Z",
            },
            "usr_org1": {
                "user_id": "usr_org1",
                "name": "Org One",
                "email": "org1@sportsphere.io",
                "password_hash": hash_password("OrgPass@123"),
                "role": "organizer",
                "created_at": "2026-01-01T00:00:00Z",
            },
            "usr_org2": {
                "user_id": "usr_org2",
                "name": "Org Two",
                "email": "org2@sportsphere.io",
                "password_hash": hash_password("OrgPass@123"),
                "role": "organizer",
                "created_at": "2026-01-01T00:00:00Z",
            },
            "usr_att1": {
                "user_id": "usr_att1",
                "name": "Alex Fan",
                "email": "alex@sportsphere.io",
                "password_hash": hash_password("FanPass@123"),
                "role": "attendee",
                "created_at": "2026-01-01T00:00:00Z",
            },
        },
        Config.EVENTS_TABLE: {
            "evt_1": {
                "event_id": "evt_1",
                "title": "Derby Night",
                "sport_type": "Football",
                "date": "2027-05-10T19:30",
                "venue": "Apex Stadium",
                "total_seats": 10,
                "available_seats": 5,
                "price": Decimal("50.00"),
                "organizer_id": "usr_org1",
                "description": "Championship clash.",
                "created_at": "2026-01-01T00:00:00Z",
            },
            "evt_2": {
                "event_id": "evt_2",
                "title": "Court Classic",
                "sport_type": "Tennis",
                "date": "2027-06-01T14:00",
                "venue": "Centre Court",
                "total_seats": 20,
                "available_seats": 20,
                "price": Decimal("80.00"),
                "organizer_id": "usr_org2",
                "description": "Semifinal showdown.",
                "created_at": "2026-01-01T00:00:00Z",
            },
        },
        Config.BOOKINGS_TABLE: {},
    }

    fake_res = FakeDynamoResource(store)
    fake_cli = FakeDynamoClient(store)
    fake_sns = FakeSNSClient()

    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret-key",
            "CSRF_ENABLED": True,
        }
    )

    with (
        patch.object(db, "get_dynamodb_resource", return_value=fake_res),
        patch.object(db, "get_dynamodb_client", return_value=fake_cli),
        patch.object(sns_service, "get_sns_client", return_value=fake_sns),
        patch.object(Config, "SNS_TOPIC_ARN", "arn:aws:sns:us-east-1:123456789012:TestTopic"),
    ):
        yield app.test_client(), store, fake_sns


def _login(client, email: str, password: str):
    page = client.get("/auth/login")
    token = _extract_csrf(page.get_data(as_text=True))
    return client.post(
        "/auth/login",
        data={"csrf_token": token, "email": email, "password": password},
        follow_redirects=False,
    )


def test_public_pages_and_health(env):
    client, _store, _sns = env
    assert client.get("/").status_code == 200
    events_page = client.get("/events?sport=Football&q=Derby")
    assert events_page.status_code == 200
    assert "Derby Night" in events_page.get_data(as_text=True)

    health = client.get("/health")
    assert health.status_code == 200
    payload = health.get_json()
    assert payload["status"] == "ok"
    assert payload["checks"]["dynamodb"]["healthy"] is True
    assert payload["checks"]["sns"]["healthy"] is True


def test_csrf_blocks_unauthenticated_forged_post(env):
    client, _store, _sns = env
    res = client.post("/auth/login", data={"email": "alex@sportsphere.io", "password": "wrong"})
    assert res.status_code == 400


def test_atomic_booking_sns_and_cancellation(env):
    client, store, sns = env
    login_res = _login(client, "alex@sportsphere.io", "FanPass@123")
    assert login_res.status_code == 302

    detail_html = client.get("/events/evt_1").get_data(as_text=True)
    token = _extract_csrf(detail_html)

    # Book 3 tickets -> seats drop from 5 to 2; server computes $150.00
    book_res = client.post(
        "/events/evt_1/book",
        data={"csrf_token": token, "tickets_count": "3"},
        follow_redirects=True,
    )
    assert book_res.status_code == 200
    assert store[Config.EVENTS_TABLE]["evt_1"]["available_seats"] == 2
    assert len(store[Config.BOOKINGS_TABLE]) == 1
    booking = next(iter(store[Config.BOOKINGS_TABLE].values()))
    assert float(booking["total_amount"]) == 150.00
    assert len(sns.published) == 1
    assert "Derby Night" in sns.published[0]["Message"]

    # Attempt to oversell (request 4 when only 2 left) -> blocked, seats stay 2
    token2 = _extract_csrf(client.get("/events/evt_1").get_data(as_text=True))
    oversell = client.post(
        "/events/evt_1/book",
        data={"csrf_token": token2, "tickets_count": "4"},
        follow_redirects=True,
    )
    assert oversell.status_code == 200
    assert store[Config.EVENTS_TABLE]["evt_1"]["available_seats"] == 2
    assert len(store[Config.BOOKINGS_TABLE]) == 1

    # Cancel booking -> seats restored from 2 back to 5
    bookings_html = client.get("/bookings").get_data(as_text=True)
    cancel_token = _extract_csrf(bookings_html)
    cancel_res = client.post(
        f"/bookings/{booking['booking_id']}/cancel",
        data={"csrf_token": cancel_token},
        follow_redirects=True,
    )
    assert cancel_res.status_code == 200
    assert store[Config.EVENTS_TABLE]["evt_1"]["available_seats"] == 5
    assert store[Config.BOOKINGS_TABLE][booking["booking_id"]]["booking_status"] == "CANCELLED"
    assert len(sns.published) == 2


def test_rbac_and_organizer_ownership(env):
    client, _store, _sns = env
    _login(client, "alex@sportsphere.io", "FanPass@123")
    assert client.get("/organizer/dashboard").status_code == 403
    assert client.get("/admin/dashboard").status_code == 403

    # Sign out & sign in as Org 1 -> can edit evt_1, blocked from evt_2 (Org 2)
    out_token = _extract_csrf(client.get("/events").get_data(as_text=True))
    client.post("/auth/logout", data={"csrf_token": out_token})
    _login(client, "org1@sportsphere.io", "OrgPass@123")
    assert client.get("/organizer/dashboard").status_code == 200
    assert client.get("/organizer/events/evt_1/edit").status_code == 200
    assert client.get("/organizer/events/evt_2/edit").status_code == 403


def test_admin_console_and_logs(env):
    client, store, _sns = env
    _login(client, "admin@sportsphere.io", "Admin@12345")
    for path in ("/admin/dashboard", "/admin/users", "/admin/events", "/admin/bookings", "/admin/logs"):
        res = client.get(path)
        assert res.status_code == 200

    # Promote attendee to organizer
    users_html = client.get("/admin/users").get_data(as_text=True)
    token = _extract_csrf(users_html)
    upd = client.post(
        "/admin/users/usr_att1/role",
        data={"csrf_token": token, "role": "organizer"},
        follow_redirects=True,
    )
    assert upd.status_code == 200
    assert store[Config.USERS_TABLE]["usr_att1"]["role"] == "organizer"


def test_sns_skips_gracefully_when_unconfigured():
    res = sns_service.publish_booking_confirmation(
        {"booking_id": "bkg_1", "tickets_count": 1, "total_amount": 50.0, "booking_status": "CONFIRMED", "timestamp": "now"},
        {"event_id": "evt_1", "title": "Test Match", "sport_type": "Football", "date": "2027-01-01T18:00", "venue": "Stadium", "price": 50.0},
        {"name": "Fan", "email": "fan@example.com"},
        topic_arn="",
    )
    assert res["success"] is False
    assert res["skipped"] is True

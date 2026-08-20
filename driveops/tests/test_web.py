import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from driveops.models import DriveConnection, TransferTask


pytestmark = pytest.mark.django_db


def test_dashboard_requires_login():
    response = Client().get("/")
    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")


def test_dashboard_shows_only_current_users_transfer_count():
    alice = get_user_model().objects.create_user("alice", password="safe-pass-123")
    bob = get_user_model().objects.create_user("bob")
    alice_connection = DriveConnection.objects.create(owner=alice, label="Alice")
    bob_connection = DriveConnection.objects.create(owner=bob, label="Bob")
    TransferTask.create_idempotent(owner=alice, connection=alice_connection, share_url="https://pan.baidu.com/s/1a", target_directory="apps/bdpan", target_name="A")
    TransferTask.create_idempotent(owner=bob, connection=bob_connection, share_url="https://pan.baidu.com/s/1b", target_directory="apps/bdpan", target_name="B")
    client = Client()
    client.login(username="alice", password="safe-pass-123")

    response = client.get("/")

    assert response.status_code == 200
    assert response.context["transfer_count"] == 1
    assert "Bob" not in response.content.decode()


def test_health_endpoint_is_public_and_reports_database_ready():
    response = Client().get("/healthz/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}

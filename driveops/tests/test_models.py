from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from driveops.models import DeletionTicket, DriveConnection, MonitorItem, MonitorRule, TransferTask


pytestmark = pytest.mark.django_db


def test_drive_credentials_are_encrypted_at_rest(settings):
    settings.PANVAULT_MASTER_KEY = "ZHVtbXkta2V5LWZvci10ZXN0cy0wMDAwMDAwMDAwMDA="
    user = get_user_model().objects.create_user("alice", password="safe-pass-123")
    connection = DriveConnection.objects.create(owner=user, label="个人盘")

    connection.set_credentials({"access_token": "secret-token", "refresh_token": "refresh-secret"})
    connection.save()
    connection.refresh_from_db()

    assert "secret-token" not in connection.encrypted_credentials
    assert connection.get_credentials()["access_token"] == "secret-token"


def test_transfer_idempotency_is_scoped_to_owner():
    users = [get_user_model().objects.create_user(name) for name in ("alice", "bob")]
    connections = [DriveConnection.objects.create(owner=user, label="盘") for user in users]
    first = TransferTask.create_idempotent(
        owner=users[0], connection=connections[0], share_url="https://pan.baidu.com/s/1abc", target_directory="games", target_name="A"
    )
    duplicate = TransferTask.create_idempotent(
        owner=users[0], connection=connections[0], share_url="https://pan.baidu.com/s/1abc", target_directory="games", target_name="A"
    )
    other_user = TransferTask.create_idempotent(
        owner=users[1], connection=connections[1], share_url="https://pan.baidu.com/s/1abc", target_directory="games", target_name="A"
    )

    assert first.pk == duplicate.pk
    assert other_user.pk != first.pk


def test_duplicate_groups_sort_system_transfer_before_older_drive_item():
    user = get_user_model().objects.create_user("alice")
    connection = DriveConnection.objects.create(owner=user, label="盘")
    rule = MonitorRule.objects.create(owner=user, connection=connection, name="游戏", root_path="/", scope="full")
    old = MonitorItem.objects.create(
        owner=user, rule=rule, remote_id="1", path="/旧/A.zip", name=" A.zip ", item_type="file",
        source_time=timezone.now() - timedelta(days=1), time_source="drive_created",
    )
    new = MonitorItem.objects.create(
        owner=user, rule=rule, remote_id="2", path="/新/A.zip", name="A.zip", item_type="file",
        source_time=timezone.now(), time_source="system_transfer",
    )

    grouped = MonitorItem.duplicate_groups(owner=user)

    assert grouped[0]["normalized_name"] == "A.zip"
    assert [item.pk for item in grouped[0]["items"]] == [new.pk, old.pk]


def test_deletion_ticket_is_one_time_and_expires():
    user = get_user_model().objects.create_user("alice")
    connection = DriveConnection.objects.create(owner=user, label="盘")
    rule = MonitorRule.objects.create(owner=user, connection=connection, name="游戏", root_path="/", scope="full")
    item = MonitorItem.objects.create(
        owner=user, rule=rule, remote_id="1", path="/A.zip", name="A.zip", item_type="file",
        source_time=timezone.now(), time_source="drive_created", snapshot_version="v1",
    )
    ticket = DeletionTicket.issue(owner=user, item=item, ttl=timedelta(minutes=5))

    assert ticket.consume(confirmation_name="A.zip", current_item=item) is True
    assert ticket.consume(confirmation_name="A.zip", current_item=item) is False

    expired = DeletionTicket.issue(owner=user, item=item, ttl=timedelta(seconds=-1))
    assert expired.consume(confirmation_name="A.zip", current_item=item) is False

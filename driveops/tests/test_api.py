import pytest
from io import BytesIO
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from openpyxl import Workbook
from rest_framework.test import APIClient

from driveops.models import AuditEvent, DriveConnection, MonitorItem, MonitorRule, TransferTask


pytestmark = pytest.mark.django_db


def authenticated_client(username="alice"):
    user = get_user_model().objects.create_user(username, password="safe-pass-123")
    client = APIClient()
    client.force_authenticate(user)
    return user, client


def test_connections_endpoint_never_leaks_credentials(settings):
    settings.PANVAULT_MASTER_KEY = "ZHVtbXkta2V5LWZvci10ZXN0cy0wMDAwMDAwMDAwMDA="
    user, client = authenticated_client()
    connection = DriveConnection.objects.create(owner=user, label="个人盘")
    connection.set_credentials({"access_token": "top-secret"})
    connection.save()

    response = client.get("/api/v1/drive-connections/")

    assert response.status_code == 200
    text = response.content.decode()
    assert "top-secret" not in text
    assert "encrypted_credentials" not in text


def test_user_cannot_create_transfer_for_another_users_connection():
    user, client = authenticated_client()
    other = get_user_model().objects.create_user("bob")
    connection = DriveConnection.objects.create(owner=other, label="Bob 的盘")

    response = client.post("/api/v1/transfers/", {"connection": connection.pk, "share_url": "https://pan.baidu.com/s/1abc", "target_directory": "apps/bdpan/games", "target_name": "A.zip"})

    assert response.status_code == 400
    assert TransferTask.objects.filter(owner=user).count() == 0


def test_duplicate_groups_endpoint_only_returns_current_users_items():
    user, client = authenticated_client()
    connection = DriveConnection.objects.create(owner=user, label="个人盘")
    rule = MonitorRule.objects.create(owner=user, connection=connection, name="游戏", root_path="/", scope="full")
    for remote_id, path in (("1", "/a/A.zip"), ("2", "/b/A.zip")):
        MonitorItem.objects.create(owner=user, rule=rule, remote_id=remote_id, path=path, name="A.zip", item_type="file", source_time=timezone.now(), time_source="drive_created")
    other = get_user_model().objects.create_user("bob")
    other_connection = DriveConnection.objects.create(owner=other, label="盘")
    other_rule = MonitorRule.objects.create(owner=other, connection=other_connection, name="隐私", root_path="/", scope="full")
    MonitorItem.objects.create(owner=other, rule=other_rule, remote_id="3", path="/secret/A.zip", name="A.zip", item_type="file", source_time=timezone.now(), time_source="drive_created")

    response = client.get("/api/v1/duplicate-groups/")

    assert response.status_code == 200
    assert "/secret/A.zip" not in response.content.decode()
    assert response.json()[0]["items"][0]["path"].startswith(("/a", "/b"))


def test_audit_endpoint_is_read_only():
    user, client = authenticated_client()
    AuditEvent.objects.create(owner=user, action="transfer.completed", target_type="transfer")

    assert client.get("/api/v1/audit-events/").status_code == 200
    assert client.post("/api/v1/audit-events/", {"action": "fake"}).status_code == 405


def test_excel_import_preview_does_not_create_transfer_tasks(monkeypatch, settings):
    settings.PANVAULT_MASTER_KEY = "ZHVtbXkta2V5LWZvci10ZXN0cy0wMDAwMDAwMDAwMDA="
    monkeypatch.setattr("driveops.api.execute_transfer.delay", lambda task_id: None)
    user, client = authenticated_client()
    connection = DriveConnection.objects.create(owner=user, label="个人盘")
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["目标日期", "游戏类型", "百度分享链接", "提取码", "转存后名称", "状态", "处理结果", "处理时间"])
    sheet.append([timezone.now().date(), "电脑游戏", "https://pan.baidu.com/s/1abc", "a1b2", "剑湾奇旅", "待处理", "", ""])
    content = BytesIO()
    workbook.save(content)

    response = client.post("/api/v1/imports/", {"file": SimpleUploadedFile("tasks.xlsx", content.getvalue())}, format="multipart")

    assert response.status_code == 201
    assert response.json()["valid_count"] == 1
    assert TransferTask.objects.filter(owner=user).count() == 0
    batch_id = response.json()["id"]
    confirm = client.post(f"/api/v1/imports/{batch_id}/confirm/", {"connection": connection.pk, "target_directory": "apps/bdpan/games"})
    assert confirm.status_code == 202
    assert TransferTask.objects.filter(owner=user, source="excel").count() == 1
    assert client.get(f"/api/v1/imports/{batch_id}/result/").status_code == 200


def test_oauth_start_uses_state_and_configured_https_callback(settings):
    settings.BAIDU_CLIENT_ID = "client-id"
    settings.BAIDU_REDIRECT_URI = "https://pan.example.com/api/v1/oauth/baidu/callback/"
    _, client = authenticated_client()

    response = client.get("/api/v1/oauth/baidu/start/")

    assert response.status_code == 200
    assert "state=" in response.json()["authorization_url"]
    assert "redirect_uri=https%3A%2F%2Fpan.example.com" in response.json()["authorization_url"]


def test_oauth_start_redirects_browser_to_baidu(settings):
    settings.BAIDU_CLIENT_ID = "client-id"
    settings.BAIDU_REDIRECT_URI = "https://pan.example.com/api/v1/oauth/baidu/callback/"
    _, client = authenticated_client()

    response = client.get("/api/v1/oauth/baidu/start/", HTTP_ACCEPT="text/html")

    assert response.status_code == 302
    assert response["Location"].startswith("https://openapi.baidu.com/oauth/2.0/authorize?")
    assert "state=" in response["Location"]


def test_unconfigured_oauth_returns_browser_to_dashboard(settings):
    settings.BAIDU_CLIENT_ID = ""
    settings.BAIDU_REDIRECT_URI = ""
    _, client = authenticated_client()

    response = client.get("/api/v1/oauth/baidu/start/", HTTP_ACCEPT="text/html")

    assert response.status_code == 302
    assert response["Location"] == "/"

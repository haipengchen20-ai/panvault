from io import BytesIO

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.utils import timezone
from openpyxl import Workbook

from driveops.models import DeletionTicket, DriveConnection, MonitorItem, MonitorRule, TransferTask
from driveops.providers import BdpanCliProvider, DriveItem, TransferResult
from driveops.services import DeletionService, ImportService, MonitorService, TransferService, validate_remote_path


pytestmark = pytest.mark.django_db


class FakeProvider:
    def __init__(self):
        self.transfers = []
        self.items = []

    def transfer(self, *, share_url, extract_code, target_directory):
        self.transfers.append((share_url, extract_code, target_directory))
        return TransferResult(status="succeeded", remote_path=f"/{target_directory}/A.zip", task_id="")

    def list_items(self, *, root_path, recursive):
        return list(self.items)

    def get_item(self, *, remote_id, path):
        return next(item for item in self.items if item.path == path)

    def delete(self, *, path):
        return True


def make_owner_connection():
    owner = get_user_model().objects.create_user("alice")
    return owner, DriveConnection.objects.create(owner=owner, label="个人盘")


def test_remote_paths_reject_traversal_and_limit_app_scope():
    with pytest.raises(ValidationError):
        validate_remote_path("/apps/bdpan/../private", scope="app")
    with pytest.raises(ValidationError):
        validate_remote_path("/games", scope="app")
    assert validate_remote_path("/apps/bdpan/games", scope="app") == "/apps/bdpan/games"
    assert validate_remote_path("/games", scope="full") == "/games"


def test_transfer_service_moves_task_to_succeeded(settings):
    settings.PANVAULT_MASTER_KEY = "ZHVtbXkta2V5LWZvci10ZXN0cy0wMDAwMDAwMDAwMDA="
    owner, connection = make_owner_connection()
    task = TransferTask.create_idempotent(
        owner=owner, connection=connection, share_url="https://pan.baidu.com/s/1abc",
        target_directory="apps/bdpan/games", target_name="A.zip",
    )
    task.set_extract_code("a1b2")
    task.save()
    provider = FakeProvider()

    TransferService(provider).execute(task)
    task.refresh_from_db()

    assert task.status == "succeeded"
    assert task.result_path == "/apps/bdpan/games/A.zip"
    assert provider.transfers[0][1] == "a1b2"


def test_monitor_scan_replaces_snapshot_and_uses_transfer_time():
    owner, connection = make_owner_connection()
    task = TransferTask.create_idempotent(
        owner=owner, connection=connection, share_url="https://pan.baidu.com/s/1abc",
        target_directory="apps/bdpan/games", target_name="A.zip", status="succeeded",
    )
    task.result_path = "/apps/bdpan/games/A.zip"
    task.completed_at = timezone.now()
    task.save()
    rule = MonitorRule.objects.create(owner=owner, connection=connection, name="游戏", root_path="/apps/bdpan", scope="app")
    provider = FakeProvider()
    provider.items = [DriveItem(remote_id="7", path=task.result_path, name="A.zip", item_type="file", size=100, created_at=timezone.now())]

    MonitorService(provider).scan(rule)
    item = rule.items.get()

    assert item.time_source == "system_transfer"
    assert item.source_time == task.completed_at
    assert rule.snapshot_version
    assert rule.stale is False


def test_excel_preview_accepts_existing_eight_column_template():
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["目标日期", "游戏类型", "百度分享链接", "提取码", "转存后名称", "状态", "处理结果", "处理时间"])
    sheet.append([timezone.now().date(), "电脑游戏", "https://pan.baidu.com/s/1abc", "a1b2", "剑湾奇旅", "待处理", "", ""])
    payload = BytesIO()
    workbook.save(payload)

    preview = ImportService.preview(payload.getvalue())

    assert preview[0]["valid"] is True
    assert preview[0]["share_url"] == "https://pan.baidu.com/s/1abc"
    assert preview[0]["target_name"] == "剑湾奇旅"


def test_bdpan_provider_passes_arguments_without_shell_interpolation():
    calls = []

    def runner(arguments, **kwargs):
        calls.append((arguments, kwargs))
        return type("Result", (), {"returncode": 0, "stdout": '{"status":"success","remote_path":"games/A.zip"}', "stderr": ""})()

    result = BdpanCliProvider(executable="bdpan", config_path="/secure/alice.json", runner=runner).transfer(
        share_url="https://pan.baidu.com/s/1abc", extract_code="a1b2", target_directory="games"
    )

    assert result.status == "succeeded"
    assert calls[0][0] == ["bdpan", "--config-path", "/secure/alice.json", "transfer", "https://pan.baidu.com/s/1abc", "-p", "a1b2", "-d", "games", "--json", "--no-check-update"]
    assert calls[0][1]["shell"] is False


def test_deletion_service_rechecks_remote_identity_before_delete():
    owner, connection = make_owner_connection()
    rule = MonitorRule.objects.create(owner=owner, connection=connection, name="游戏", root_path="/apps/bdpan", scope="app")
    item = MonitorItem.objects.create(owner=owner, rule=rule, remote_id="7", path="/apps/bdpan/A.zip", name="A.zip", item_type="file", source_time=timezone.now(), time_source="drive_created", snapshot_version="v1")
    ticket = DeletionTicket.issue(owner=owner, item=item)
    assert ticket.consume(confirmation_name="A.zip", current_item=item)
    provider = FakeProvider()
    provider.items = [DriveItem(remote_id="8", path=item.path, name=item.name, item_type="file", size=100, created_at=timezone.now())]

    with pytest.raises(ValidationError, match="目标已变化"):
        DeletionService(provider).execute(ticket)

    ticket.refresh_from_db()
    assert ticket.outcome == "drifted"

import uuid
from io import BytesIO
from pathlib import PurePosixPath

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from openpyxl import load_workbook

from .models import AuditEvent, MonitorItem, TransferTask
from .providers import ProviderError


def validate_remote_path(path: str, *, scope: str) -> str:
    value = path.strip().replace("\\", "/")
    if not value.startswith("/"):
        value = "/" + value
    if ".." in PurePosixPath(value).parts or "~" in PurePosixPath(value).parts:
        raise ValidationError("Remote path traversal is not allowed")
    if scope == "app" and not value.startswith("/apps/"):
        raise ValidationError("Application scope is limited to /apps/{appname}")
    return value.rstrip("/") or "/"


class TransferService:
    def __init__(self, provider):
        self.provider = provider

    def execute(self, task: TransferTask):
        if task.connection.owner_id != task.owner_id:
            raise ValidationError("Connection does not belong to task owner")
        task.status = TransferTask.Status.RUNNING
        task.save(update_fields=("status", "updated_at"))
        try:
            result = self.provider.transfer(share_url=task.share_url, extract_code=task.get_extract_code(), target_directory=task.target_directory)
        except ProviderError as exc:
            task.status = TransferTask.Status.MANUAL_REVIEW if exc.manual_review else TransferTask.Status.FAILED
            task.result_message = str(exc)
            task.save(update_fields=("status", "result_message", "updated_at"))
            raise
        task.provider_task_id = result.task_id
        task.result_path = result.remote_path
        task.result_message = result.message
        if result.status == "submitted":
            task.status = TransferTask.Status.SUBMITTED
        else:
            task.status = TransferTask.Status.SUCCEEDED
            task.completed_at = timezone.now()
        task.save()
        AuditEvent.objects.create(owner=task.owner, action="transfer.completed", target_type="transfer", target_id=str(task.pk), details={"status": task.status, "path": task.result_path})
        return task


class MonitorService:
    def __init__(self, provider):
        self.provider = provider

    def scan(self, rule):
        root = validate_remote_path(rule.root_path, scope=rule.scope)
        version = uuid.uuid4().hex
        started = timezone.now()
        try:
            remote_items = self.provider.list_items(root_path=root, recursive=rule.recursive)
            transfers = {task.result_path: task for task in TransferTask.objects.filter(owner=rule.owner, status=TransferTask.Status.SUCCEEDED).exclude(result_path="")}
            with transaction.atomic():
                seen_ids = []
                for remote in remote_items:
                    transfer = transfers.get(remote.path)
                    source_time = transfer.completed_at if transfer and transfer.completed_at else remote.created_at
                    time_source = "system_transfer" if transfer and transfer.completed_at else "drive_created"
                    MonitorItem.objects.update_or_create(rule=rule, remote_id=remote.remote_id, defaults={"owner": rule.owner, "transfer": transfer, "path": remote.path, "name": remote.name, "item_type": remote.item_type, "size": remote.size, "source_time": source_time, "time_source": time_source, "snapshot_version": version, "seen_at": started})
                    seen_ids.append(remote.remote_id)
                rule.items.exclude(remote_id__in=seen_ids).delete()
                rule.snapshot_version = version
                rule.last_scan_at = started
                rule.last_success_at = timezone.now()
                rule.last_error = ""
                rule.stale = False
                rule.save()
        except Exception as exc:
            rule.last_scan_at = started
            rule.last_error = str(exc)
            rule.stale = True
            rule.save(update_fields=("last_scan_at", "last_error", "stale", "updated_at"))
            raise
        return rule


class DeletionService:
    def __init__(self, provider):
        self.provider = provider

    def execute(self, ticket):
        if ticket.outcome != "authorized":
            raise ValidationError("删除票据尚未授权")
        try:
            remote = self.provider.get_item(remote_id=ticket.remote_id, path=ticket.path)
        except Exception as exc:
            ticket.outcome = "drifted"
            ticket.save(update_fields=("outcome", "updated_at"))
            raise ValidationError("删除目标已变化") from exc
        if remote.remote_id != ticket.remote_id or remote.path != ticket.path or remote.name.strip() != ticket.expected_name:
            ticket.outcome = "drifted"
            ticket.save(update_fields=("outcome", "updated_at"))
            raise ValidationError("删除目标已变化")
        if not self.provider.delete(path=ticket.path):
            ticket.outcome = "failed"
            ticket.save(update_fields=("outcome", "updated_at"))
            raise ValidationError("删除操作未确认成功")
        ticket.outcome = "deleted"
        ticket.save(update_fields=("outcome", "updated_at"))
        AuditEvent.objects.create(owner=ticket.owner, action="file.deleted", target_type="monitor_item", target_id=str(ticket.item_id), details={"path": ticket.path, "remote_id": ticket.remote_id})
        return ticket


class ImportService:
    HEADERS = ("目标日期", "游戏类型", "百度分享链接", "提取码", "转存后名称", "状态", "处理结果", "处理时间")

    @classmethod
    def preview(cls, content: bytes):
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
        sheet = workbook.active
        headers = tuple(cell.value for cell in next(sheet.iter_rows(min_row=1, max_row=1)))
        if headers[:8] != cls.HEADERS:
            raise ValidationError("Excel 表头必须与八列模板一致")
        rows = []
        for index, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
            if not any(value not in (None, "") for value in values[:8]):
                continue
            share_url = str(values[2] or "").strip()
            errors = []
            if not share_url.startswith("https://pan.baidu.com/s/"):
                errors.append("百度分享链接无效")
            rows.append({"row": index, "target_date": values[0].isoformat() if hasattr(values[0], "isoformat") else str(values[0] or ""), "game_type": str(values[1] or ""), "share_url": share_url, "extract_code": str(values[3] or "").strip(), "target_name": str(values[4] or "").strip(), "valid": not errors, "errors": errors})
        return rows

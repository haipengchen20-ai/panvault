import hashlib
import json
import secrets
from datetime import timedelta

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import models, transaction
from django.utils import timezone

User = get_user_model()


def _fernet() -> Fernet:
    configured = settings.PANVAULT_MASTER_KEY
    if not configured:
        raise ImproperlyConfigured("PANVAULT_MASTER_KEY is required for credential operations")
    try:
        return Fernet(configured.encode())
    except (ValueError, TypeError) as exc:
        raise ImproperlyConfigured("PANVAULT_MASTER_KEY must be a valid Fernet key") from exc


class OwnedModel(models.Model):
    owner = models.ForeignKey(User, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class DriveConnection(OwnedModel):
    label = models.CharField(max_length=120)
    baidu_user_id = models.CharField(max_length=128, blank=True)
    encrypted_credentials = models.TextField(blank=True)
    token_expires_at = models.DateTimeField(null=True, blank=True)
    browser_profile_ready = models.BooleanField(default=False)
    active = models.BooleanField(default=True)

    def set_credentials(self, credentials: dict) -> None:
        payload = json.dumps(credentials, separators=(",", ":"), ensure_ascii=False).encode()
        self.encrypted_credentials = _fernet().encrypt(payload).decode()

    def get_credentials(self) -> dict:
        if not self.encrypted_credentials:
            return {}
        try:
            return json.loads(_fernet().decrypt(self.encrypted_credentials.encode()))
        except InvalidToken as exc:
            raise ValidationError("Stored drive credentials cannot be decrypted") from exc

    def __str__(self):
        return self.label


class TransferTask(OwnedModel):
    class Status(models.TextChoices):
        PENDING = "pending", "待处理"
        RUNNING = "running", "处理中"
        SUBMITTED = "submitted", "已提交"
        SUCCEEDED = "succeeded", "已完成"
        FAILED = "failed", "失败"
        MANUAL_REVIEW = "manual_review", "人工处理"

    connection = models.ForeignKey(DriveConnection, on_delete=models.CASCADE, related_name="transfers")
    share_url = models.URLField(max_length=500)
    encrypted_extract_code = models.TextField(blank=True)
    target_directory = models.CharField(max_length=1000)
    target_name = models.CharField(max_length=255, blank=True)
    scheduled_for = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.PENDING)
    idempotency_key = models.CharField(max_length=64)
    provider_task_id = models.CharField(max_length=128, blank=True)
    result_path = models.CharField(max_length=1200, blank=True)
    result_message = models.TextField(blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    source = models.CharField(max_length=32, default="web")

    class Meta:
        constraints = [models.UniqueConstraint(fields=("owner", "idempotency_key"), name="unique_owner_transfer_key")]
        ordering = ("-created_at",)

    @staticmethod
    def make_idempotency_key(*, share_url: str, target_directory: str, target_name: str) -> str:
        canonical = "\n".join((share_url.strip(), target_directory.strip().strip("/"), target_name.strip()))
        return hashlib.sha256(canonical.encode()).hexdigest()

    @classmethod
    def create_idempotent(cls, *, owner, connection, share_url, target_directory, target_name="", **extra):
        if connection.owner_id != owner.id:
            raise ValidationError("Connection does not belong to owner")
        key = cls.make_idempotency_key(share_url=share_url, target_directory=target_directory, target_name=target_name)
        task, _ = cls.objects.get_or_create(
            owner=owner,
            idempotency_key=key,
            defaults={"connection": connection, "share_url": share_url.strip(), "target_directory": target_directory.strip().strip("/"), "target_name": target_name.strip(), **extra},
        )
        return task

    def set_extract_code(self, code: str) -> None:
        self.encrypted_extract_code = _fernet().encrypt(code.encode()).decode() if code else ""

    def get_extract_code(self) -> str:
        if not self.encrypted_extract_code:
            return ""
        try:
            return _fernet().decrypt(self.encrypted_extract_code.encode()).decode()
        except InvalidToken as exc:
            raise ValidationError("Stored extract code cannot be decrypted") from exc


class ImportBatch(OwnedModel):
    original_name = models.CharField(max_length=255)
    status = models.CharField(max_length=24, default="preview")
    row_count = models.PositiveIntegerField(default=0)
    valid_count = models.PositiveIntegerField(default=0)
    error_count = models.PositiveIntegerField(default=0)
    source_file = models.FileField(upload_to="imports/%Y/%m/")
    result_file = models.FileField(upload_to="imports/results/%Y/%m/", blank=True)
    preview_payload = models.JSONField(default=list)


class MonitorRule(OwnedModel):
    class Scope(models.TextChoices):
        APP = "app", "应用目录"
        FULL = "full", "全盘"

    connection = models.ForeignKey(DriveConnection, on_delete=models.CASCADE, related_name="monitor_rules")
    name = models.CharField(max_length=120)
    scope = models.CharField(max_length=8, choices=Scope.choices, default=Scope.APP)
    root_path = models.CharField(max_length=1000)
    recursive = models.BooleanField(default=True)
    enabled = models.BooleanField(default=True)
    last_scan_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    snapshot_version = models.CharField(max_length=64, blank=True)
    stale = models.BooleanField(default=False)

    def clean(self):
        if self.connection_id and self.owner_id != self.connection.owner_id:
            raise ValidationError("Connection does not belong to owner")
        if self.scope == self.Scope.APP and not self.root_path.startswith("/apps/"):
            raise ValidationError("Application scope paths must start with /apps/")


class MonitorItemQuerySet(models.QuerySet):
    def duplicate_groups(self, *, owner):
        items = list(self.filter(owner=owner).order_by("normalized_name", "item_type", "-source_time", "-id"))
        groups = {}
        for item in items:
            groups.setdefault((item.normalized_name, item.item_type), []).append(item)
        return [{"normalized_name": name, "item_type": item_type, "items": grouped} for (name, item_type), grouped in groups.items() if len(grouped) > 1]


class MonitorItem(OwnedModel):
    rule = models.ForeignKey(MonitorRule, on_delete=models.CASCADE, related_name="items")
    transfer = models.ForeignKey(TransferTask, on_delete=models.SET_NULL, null=True, blank=True)
    remote_id = models.CharField(max_length=128)
    path = models.CharField(max_length=1200)
    name = models.CharField(max_length=255)
    normalized_name = models.CharField(max_length=255, editable=False)
    item_type = models.CharField(max_length=8, choices=(("file", "文件"), ("folder", "文件夹")))
    size = models.BigIntegerField(default=0)
    source_time = models.DateTimeField()
    time_source = models.CharField(max_length=32)
    snapshot_version = models.CharField(max_length=64, blank=True)
    seen_at = models.DateTimeField(default=timezone.now)

    objects = MonitorItemQuerySet.as_manager()

    @classmethod
    def duplicate_groups(cls, *, owner):
        return cls.objects.duplicate_groups(owner=owner)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("rule", "remote_id"), name="unique_rule_remote_item")]
        indexes = [models.Index(fields=("owner", "normalized_name", "item_type"))]

    def save(self, *args, **kwargs):
        self.normalized_name = self.name.strip()
        if self.rule_id and self.owner_id != self.rule.owner_id:
            raise ValidationError("Rule does not belong to owner")
        super().save(*args, **kwargs)


class DeletionTicket(OwnedModel):
    token_hash = models.CharField(max_length=64, unique=True)
    item = models.ForeignKey(MonitorItem, on_delete=models.PROTECT)
    connection = models.ForeignKey(DriveConnection, on_delete=models.PROTECT)
    remote_id = models.CharField(max_length=128)
    path = models.CharField(max_length=1200)
    expected_name = models.CharField(max_length=255)
    snapshot_version = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(max_length=32, blank=True)

    @classmethod
    def issue(cls, *, owner, item, ttl=timedelta(minutes=5)):
        if item.owner_id != owner.id:
            raise ValidationError("Item does not belong to owner")
        token = secrets.token_urlsafe(32)
        ticket = cls.objects.create(owner=owner, item=item, connection=item.rule.connection, remote_id=item.remote_id, path=item.path, expected_name=item.name.strip(), snapshot_version=item.snapshot_version, token_hash=hashlib.sha256(token.encode()).hexdigest(), expires_at=timezone.now() + ttl)
        ticket.raw_token = token
        return ticket

    def consume(self, *, confirmation_name, current_item):
        with transaction.atomic():
            ticket = type(self).objects.select_for_update().get(pk=self.pk)
            valid = ticket.consumed_at is None and ticket.expires_at > timezone.now() and confirmation_name == ticket.expected_name and current_item.owner_id == ticket.owner_id and current_item.remote_id == ticket.remote_id and current_item.path == ticket.path and current_item.snapshot_version == ticket.snapshot_version
            if not valid:
                return False
            ticket.consumed_at = timezone.now()
            ticket.outcome = "authorized"
            ticket.save(update_fields=("consumed_at", "outcome", "updated_at"))
            self.consumed_at = ticket.consumed_at
            self.outcome = ticket.outcome
            return True

    def verify_token(self, token: str) -> bool:
        return bool(token) and secrets.compare_digest(self.token_hash, hashlib.sha256(token.encode()).hexdigest())


class AuditEvent(OwnedModel):
    action = models.CharField(max_length=80)
    target_type = models.CharField(max_length=80)
    target_id = models.CharField(max_length=128, blank=True)
    details = models.JSONField(default=dict)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)


class Invitation(OwnedModel):
    email = models.EmailField()
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)

    @classmethod
    def issue(cls, *, owner, email, ttl=timedelta(days=7)):
        if not owner.is_staff:
            raise ValidationError("Only administrators can invite members")
        token = secrets.token_urlsafe(32)
        invitation = cls.objects.create(owner=owner, email=email.lower().strip(), token_hash=hashlib.sha256(token.encode()).hexdigest(), expires_at=timezone.now() + ttl)
        invitation.raw_token = token
        return invitation

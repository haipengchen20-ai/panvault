from rest_framework import serializers

from .models import AuditEvent, DeletionTicket, DriveConnection, ImportBatch, Invitation, MonitorItem, MonitorRule, TransferTask


class DriveConnectionSerializer(serializers.ModelSerializer):
    class Meta:
        model = DriveConnection
        fields = ("id", "label", "baidu_user_id", "token_expires_at", "browser_profile_ready", "active", "created_at")
        read_only_fields = ("baidu_user_id", "token_expires_at", "browser_profile_ready", "created_at")


class TransferTaskSerializer(serializers.ModelSerializer):
    extract_code = serializers.CharField(write_only=True, required=False, allow_blank=True)

    class Meta:
        model = TransferTask
        fields = ("id", "connection", "share_url", "extract_code", "target_directory", "target_name", "scheduled_for", "status", "provider_task_id", "result_path", "result_message", "completed_at", "source", "created_at")
        read_only_fields = ("status", "provider_task_id", "result_path", "result_message", "completed_at", "source", "created_at")

    def validate_connection(self, connection):
        if connection.owner_id != self.context["request"].user.id:
            raise serializers.ValidationError("网盘连接不属于当前用户")
        return connection

    def create(self, validated_data):
        code = validated_data.pop("extract_code", "")
        owner = self.context["request"].user
        task = TransferTask.create_idempotent(owner=owner, **validated_data)
        if code:
            task.set_extract_code(code)
            task.save(update_fields=("encrypted_extract_code", "updated_at"))
        return task


class MonitorRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = MonitorRule
        fields = ("id", "connection", "name", "scope", "root_path", "recursive", "enabled", "last_scan_at", "last_success_at", "last_error", "stale", "created_at")
        read_only_fields = ("last_scan_at", "last_success_at", "last_error", "stale", "created_at")

    def validate_connection(self, connection):
        if connection.owner_id != self.context["request"].user.id:
            raise serializers.ValidationError("网盘连接不属于当前用户")
        return connection

    def validate(self, attrs):
        instance = MonitorRule(owner=self.context["request"].user, **attrs)
        instance.clean()
        return attrs


class MonitorItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = MonitorItem
        fields = ("id", "remote_id", "path", "name", "item_type", "size", "source_time", "time_source", "snapshot_version", "seen_at")


class DeletionTicketSerializer(serializers.ModelSerializer):
    class Meta:
        model = DeletionTicket
        fields = ("id", "item", "path", "expected_name", "expires_at", "consumed_at", "outcome", "created_at")
        read_only_fields = fields


class AuditEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditEvent
        fields = ("id", "action", "target_type", "target_id", "details", "ip_address", "created_at")


class ImportBatchSerializer(serializers.ModelSerializer):
    class Meta:
        model = ImportBatch
        fields = ("id", "original_name", "status", "row_count", "valid_count", "error_count", "source_file", "result_file", "preview_payload", "created_at")
        read_only_fields = fields


class InvitationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Invitation
        fields = ("id", "email", "expires_at", "accepted_at", "created_at")
        read_only_fields = ("expires_at", "accepted_at", "created_at")

import secrets
import hashlib
from datetime import timedelta
from urllib.parse import urlencode

import httpx
from io import BytesIO
from openpyxl import Workbook
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.http import HttpResponse
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from .models import AuditEvent, DeletionTicket, DriveConnection, ImportBatch, Invitation, MonitorItem, MonitorRule, TransferTask
from .serializers import AuditEventSerializer, DeletionTicketSerializer, DriveConnectionSerializer, ImportBatchSerializer, InvitationSerializer, MonitorItemSerializer, MonitorRuleSerializer, TransferTaskSerializer
from .services import ImportService
from .tasks import execute_deletion, execute_transfer, scan_monitor_rule


class OwnedViewSet(viewsets.ModelViewSet):
    def get_queryset(self):
        return self.queryset.filter(owner=self.request.user)

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)


class DriveConnectionViewSet(OwnedViewSet):
    queryset = DriveConnection.objects.order_by("-created_at")
    serializer_class = DriveConnectionSerializer


class TransferTaskViewSet(OwnedViewSet):
    queryset = TransferTask.objects.select_related("connection")
    serializer_class = TransferTaskSerializer

    def perform_create(self, serializer):
        task = serializer.save()
        execute_transfer.delay(task.pk)

    @action(detail=False, methods=("post",), url_path="batch")
    def batch(self, request):
        if not isinstance(request.data, list) or len(request.data) > 100:
            return Response({"detail": "批量任务必须是最多 100 项的数组"}, status=400)
        created, errors = [], []
        for index, row in enumerate(request.data):
            serializer = self.get_serializer(data=row)
            if serializer.is_valid():
                task = serializer.save()
                execute_transfer.delay(task.pk)
                created.append(self.get_serializer(task).data)
            else:
                errors.append({"index": index, "errors": serializer.errors})
        return Response({"created": created, "errors": errors}, status=201 if created else 400)


class MonitorRuleViewSet(OwnedViewSet):
    queryset = MonitorRule.objects.select_related("connection")
    serializer_class = MonitorRuleSerializer

    @action(detail=True, methods=("post",), url_path="scan")
    def scan(self, request, pk=None):
        rule = self.get_object()
        scan_monitor_rule.delay(rule.pk)
        return Response({"status": "submitted"}, status=202)


class DuplicateGroupView(APIView):
    def get(self, request):
        groups = MonitorItem.duplicate_groups(owner=request.user)
        payload = [{"normalized_name": group["normalized_name"], "item_type": group["item_type"], "items": MonitorItemSerializer(group["items"], many=True).data} for group in groups]
        return Response(payload)


class DeletionTicketViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = DeletionTicketSerializer

    def get_queryset(self):
        return DeletionTicket.objects.filter(owner=self.request.user)

    def create(self, request):
        item = get_object_or_404(MonitorItem, pk=request.data.get("item"), owner=request.user)
        ticket = DeletionTicket.issue(owner=request.user, item=item, ttl=timedelta(minutes=5))
        data = self.get_serializer(ticket).data
        data["token"] = ticket.raw_token
        return Response(data, status=201)

    @action(detail=True, methods=("post",), url_path="confirm")
    def confirm(self, request, pk=None):
        ticket = self.get_object()
        token = request.data.get("token", "")
        if not ticket.verify_token(token):
            return Response({"detail": "删除票据无效"}, status=400)
        current = get_object_or_404(MonitorItem, pk=ticket.item_id, owner=request.user)
        if not ticket.consume(confirmation_name=request.data.get("confirmation_name", ""), current_item=current):
            return Response({"detail": "目标已变化、票据过期或名称不匹配"}, status=409)
        execute_deletion.delay(ticket.pk)
        return Response({"status": "submitted"}, status=202)


class AuditEventViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = AuditEventSerializer

    def get_queryset(self):
        return AuditEvent.objects.filter(owner=self.request.user)


class ImportBatchViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ImportBatchSerializer

    def get_queryset(self):
        return ImportBatch.objects.filter(owner=self.request.user).order_by("-created_at")

    def create(self, request):
        uploaded = request.FILES.get("file")
        if not uploaded or not uploaded.name.lower().endswith(".xlsx") or uploaded.size > 5 * 1024 * 1024:
            return Response({"detail": "请上传不超过 5MB 的 .xlsx 文件"}, status=400)
        content = uploaded.read()
        try:
            preview = ImportService.preview(content)
        except (ValidationError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=400)
        uploaded.seek(0)
        batch = ImportBatch.objects.create(owner=request.user, original_name=uploaded.name, source_file=uploaded, row_count=len(preview), valid_count=sum(1 for row in preview if row["valid"]), error_count=sum(1 for row in preview if not row["valid"]), preview_payload=preview)
        return Response(self.get_serializer(batch).data, status=201)

    @action(detail=True, methods=("post",), url_path="confirm")
    def confirm(self, request, pk=None):
        batch = self.get_object()
        if batch.status != "preview":
            return Response({"detail": "该导入批次已经确认"}, status=409)
        connection = get_object_or_404(DriveConnection, pk=request.data.get("connection"), owner=request.user, active=True)
        target_directory = str(request.data.get("target_directory", "")).strip().strip("/")
        if not target_directory:
            return Response({"detail": "目标目录不能为空"}, status=400)
        task_ids = []
        for row in batch.preview_payload:
            if not row["valid"]:
                continue
            task = TransferTask.create_idempotent(owner=request.user, connection=connection, share_url=row["share_url"], target_directory=target_directory, target_name=row["target_name"], source="excel")
            if row.get("extract_code"):
                task.set_extract_code(row["extract_code"])
                task.save(update_fields=("encrypted_extract_code", "updated_at"))
            execute_transfer.delay(task.pk)
            task_ids.append(task.pk)
        batch.status = "submitted"
        batch.save(update_fields=("status", "updated_at"))
        return Response({"status": "submitted", "task_ids": task_ids}, status=202)

    @action(detail=True, methods=("get",), url_path="result")
    def result(self, request, pk=None):
        batch = self.get_object()
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "转存结果"
        sheet.append(ImportService.HEADERS)
        for row in batch.preview_payload:
            task = TransferTask.objects.filter(owner=request.user, share_url=row["share_url"], source="excel").order_by("-created_at").first()
            sheet.append([row["target_date"], row["game_type"], row["share_url"], "***" if row.get("extract_code") else "", row["target_name"], task.get_status_display() if task else "未确认", task.result_message if task else "; ".join(row["errors"]), task.completed_at if task else None])
        output = BytesIO()
        workbook.save(output)
        response = HttpResponse(output.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response["Content-Disposition"] = f'attachment; filename="import-{batch.pk}-result.xlsx"'
        return response


class BaiduOAuthStartView(APIView):
    def get(self, request):
        browser_request = request.accepted_renderer.media_type == "text/html"
        if not settings.BAIDU_CLIENT_ID or not settings.BAIDU_REDIRECT_URI.startswith("https://"):
            if browser_request:
                messages.error(request._request, "百度网盘尚未配置：请先设置 App Key、Secret Key 和 HTTPS 回调地址。")
                return redirect("dashboard")
            return Response({"detail": "百度 OAuth 尚未配置 HTTPS 回调"}, status=503)
        state = secrets.token_urlsafe(32)
        request.session["baidu_oauth_state"] = state
        query = urlencode({"response_type": "code", "client_id": settings.BAIDU_CLIENT_ID, "redirect_uri": settings.BAIDU_REDIRECT_URI, "scope": "basic,netdisk", "display": "page", "state": state})
        authorization_url = f"https://openapi.baidu.com/oauth/2.0/authorize?{query}"
        if browser_request:
            return redirect(authorization_url)
        return Response({"authorization_url": authorization_url})


class BaiduOAuthCallbackView(APIView):
    def get(self, request):
        if not request.query_params.get("state") or not secrets.compare_digest(request.query_params["state"], request.session.pop("baidu_oauth_state", "")):
            return Response({"detail": "OAuth state 校验失败"}, status=400)
        code = request.query_params.get("code")
        if not code:
            return Response({"detail": "缺少授权码"}, status=400)
        response = httpx.get("https://openapi.baidu.com/oauth/2.0/token", params={"grant_type": "authorization_code", "code": code, "client_id": settings.BAIDU_CLIENT_ID, "client_secret": settings.BAIDU_CLIENT_SECRET, "redirect_uri": settings.BAIDU_REDIRECT_URI}, timeout=20.0)
        response.raise_for_status()
        tokens = response.json()
        if "access_token" not in tokens:
            return Response({"detail": "百度授权失败"}, status=400)
        connection = DriveConnection.objects.create(owner=request.user, label="百度网盘")
        connection.set_credentials({"access_token": tokens["access_token"], "refresh_token": tokens.get("refresh_token", "")})
        connection.save()
        return Response(DriveConnectionSerializer(connection).data, status=201)


class InvitationViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = InvitationSerializer

    def get_queryset(self):
        if not self.request.user.is_staff:
            return Invitation.objects.none()
        return Invitation.objects.filter(owner=self.request.user).order_by("-created_at")

    def create(self, request):
        if not request.user.is_staff:
            return Response({"detail": "仅管理员可以邀请成员"}, status=403)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        invitation = Invitation.issue(owner=request.user, email=serializer.validated_data["email"])
        data = self.get_serializer(invitation).data
        data["token"] = invitation.raw_token
        return Response(data, status=201)


class AcceptInvitationView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    def post(self, request, token):
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        with transaction.atomic():
            invitation = Invitation.objects.select_for_update().filter(token_hash=token_hash).first()
            if not invitation or invitation.accepted_at or invitation.expires_at <= timezone.now():
                return Response({"detail": "邀请已失效"}, status=410)
            username = str(request.data.get("username", "")).strip()
            password = str(request.data.get("password", ""))
            if not username or len(password) < 12:
                return Response({"detail": "用户名不能为空，密码至少 12 位"}, status=400)
            if get_user_model().objects.filter(username=username).exists():
                return Response({"detail": "用户名已存在"}, status=400)
            user = get_user_model().objects.create_user(username=username, email=invitation.email, password=password)
            invitation.accepted_at = timezone.now()
            invitation.save(update_fields=("accepted_at", "updated_at"))
        return Response({"id": user.pk, "username": user.username}, status=201)

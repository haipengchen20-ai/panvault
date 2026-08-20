from django.contrib.auth.decorators import login_required
from django.db import connection
from django.http import JsonResponse
from django.shortcuts import render

from .models import DriveConnection, ImportBatch, MonitorItem, MonitorRule, TransferTask


@login_required
def dashboard(request):
    transfers = TransferTask.objects.filter(owner=request.user).select_related("connection")[:12]
    groups = MonitorItem.duplicate_groups(owner=request.user)[:8]
    context = {
        "connections": DriveConnection.objects.filter(owner=request.user, active=True),
        "transfers": transfers,
        "transfer_count": TransferTask.objects.filter(owner=request.user).count(),
        "pending_count": TransferTask.objects.filter(owner=request.user, status__in=("pending", "running", "submitted")).count(),
        "monitor_rules": MonitorRule.objects.filter(owner=request.user).select_related("connection"),
        "duplicate_groups": groups,
        "duplicate_count": len(MonitorItem.duplicate_groups(owner=request.user)),
        "latest_import": ImportBatch.objects.filter(owner=request.user).order_by("-created_at").first(),
    }
    return render(request, "driveops/dashboard.html", context)


def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        cursor.fetchone()
    return JsonResponse({"status": "ok", "database": "ok"})

from django.contrib import admin

from .models import AuditEvent, DeletionTicket, DriveConnection, ImportBatch, Invitation, MonitorItem, MonitorRule, TransferTask

admin.site.register((DriveConnection, TransferTask, ImportBatch, MonitorRule, MonitorItem, DeletionTicket, AuditEvent, Invitation))

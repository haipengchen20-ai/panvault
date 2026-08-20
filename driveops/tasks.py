from celery import shared_task
from .models import DeletionTicket, DriveConnection, MonitorRule, TransferTask
from .providers import BaiduApiProvider, BdpanCliProvider, ProviderError
from .services import DeletionService, MonitorService, TransferService


def provider_for(connection: DriveConnection):
    credentials = connection.get_credentials()
    if credentials.get("bdpan_config_path"):
        return BdpanCliProvider(config_path=credentials["bdpan_config_path"])
    return BaiduApiProvider(credentials.get("access_token", ""))


@shared_task(bind=True, autoretry_for=(ProviderError,), retry_backoff=True, retry_kwargs={"max_retries": 3})
def execute_transfer(self, task_id):
    task = TransferTask.objects.select_related("connection", "owner").get(pk=task_id)
    return TransferService(provider_for(task.connection)).execute(task).status


@shared_task
def scan_monitor_rule(rule_id):
    rule = MonitorRule.objects.select_related("connection", "owner").get(pk=rule_id)
    return MonitorService(provider_for(rule.connection)).scan(rule).snapshot_version


@shared_task(name="driveops.scan_enabled_rules")
def scan_enabled_rules():
    for rule_id in MonitorRule.objects.filter(enabled=True).values_list("id", flat=True):
        scan_monitor_rule.delay(rule_id)


@shared_task
def execute_deletion(ticket_id):
    ticket = DeletionTicket.objects.select_related("connection", "item", "owner").get(pk=ticket_id)
    if ticket.outcome != "authorized":
        return "not-authorized"
    if ticket.item.rule.scope == MonitorRule.Scope.FULL:
        ticket.outcome = "manual_browser_required"
        ticket.save(update_fields=("outcome", "updated_at"))
        return ticket.outcome
    return DeletionService(provider_for(ticket.connection)).execute(ticket).outcome

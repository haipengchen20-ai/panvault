from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .api import AcceptInvitationView, AuditEventViewSet, BaiduOAuthCallbackView, BaiduOAuthStartView, DeletionTicketViewSet, DriveConnectionViewSet, DuplicateGroupView, ImportBatchViewSet, InvitationViewSet, MonitorRuleViewSet, TransferTaskViewSet
from .views import dashboard, health

router = DefaultRouter()
router.register("drive-connections", DriveConnectionViewSet)
router.register("transfers", TransferTaskViewSet)
router.register("monitor-rules", MonitorRuleViewSet)
router.register("deletion-tickets", DeletionTicketViewSet, basename="deletion-ticket")
router.register("audit-events", AuditEventViewSet, basename="audit-event")
router.register("imports", ImportBatchViewSet, basename="import")
router.register("invitations", InvitationViewSet, basename="invitation")

urlpatterns = [
    path("", dashboard, name="dashboard"),
    path("healthz/", health, name="health"),
    path("accept-invitation/<str:token>/", AcceptInvitationView.as_view(), name="accept-invitation"),
    path("api/v1/", include(router.urls)),
    path("api/v1/duplicate-groups/", DuplicateGroupView.as_view(), name="duplicate-groups"),
    path("api/v1/oauth/baidu/start/", BaiduOAuthStartView.as_view(), name="baidu-oauth-start"),
    path("api/v1/oauth/baidu/callback/", BaiduOAuthCallbackView.as_view(), name="baidu-oauth-callback"),
]

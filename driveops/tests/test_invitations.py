import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from driveops.models import Invitation


pytestmark = pytest.mark.django_db


def test_only_staff_can_create_invitation():
    member = get_user_model().objects.create_user("member")
    admin = get_user_model().objects.create_user("admin", is_staff=True)
    member_client = APIClient()
    member_client.force_authenticate(member)
    admin_client = APIClient()
    admin_client.force_authenticate(admin)

    assert member_client.post("/api/v1/invitations/", {"email": "new@example.com"}).status_code == 403
    response = admin_client.post("/api/v1/invitations/", {"email": "new@example.com"})
    assert response.status_code == 201
    assert response.json()["token"]


def test_invitation_can_create_one_member_account():
    admin = get_user_model().objects.create_user("admin", is_staff=True)
    invitation = Invitation.issue(owner=admin, email="new@example.com")
    client = APIClient()

    response = client.post(f"/accept-invitation/{invitation.raw_token}/", {"username": "new-member", "password": "safe-pass-12345"})

    assert response.status_code == 201
    assert get_user_model().objects.filter(username="new-member", email="new@example.com").exists()
    assert client.post(f"/accept-invitation/{invitation.raw_token}/", {"username": "other", "password": "safe-pass-12345"}).status_code == 410

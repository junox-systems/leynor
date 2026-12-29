"""Tests for Organization API key issue/revoke UI and delegated RBAC."""

from django.test import TestCase
from django.urls import reverse

from apps.orgs import rbac
from apps.orgs.models import ADMIN, MEMBER, OWNER, Membership, OrgApiKey, Organization, Role
from apps.users.models import User


class OrgApiKeyUITests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="owner@example.com", username="owner", password="pw"
        )
        self.admin = User.objects.create_user(
            email="admin@example.com", username="admin", password="pw"
        )
        self.member = User.objects.create_user(
            email="member@example.com", username="member", password="pw"
        )
        self.outsider = User.objects.create_user(
            email="outsider@example.com", username="outsider", password="pw"
        )
        self.org = Organization.create_with_owner("Key Org", self.owner).organization

        self.owner_role = Role.objects.get(name=OWNER)
        self.admin_role = Role.objects.get(name=ADMIN)
        self.member_role = Role.objects.get(name=MEMBER)

        admin_m = Membership.objects.create(organization=self.org, user=self.admin)
        rbac.assign_user(admin_m, self.admin_role)
        member_m = Membership.objects.create(organization=self.org, user=self.member)
        rbac.assign_user(member_m, self.member_role)

    def test_owner_issues_sees_once_uses_and_revokes(self):
        self.client.force_login(self.owner)
        issue_url = reverse("org_api_key_issue", args=[self.org.pk])
        res = self.client.post(
            issue_url,
            {"name": "Deploy CLI", "role": str(self.member_role.pk), "expires_in": "90"},
            follow=True,
        )
        assert res.status_code == 200
        assert res.headers.get("Cache-Control") == "no-store"
        key = OrgApiKey.objects.get(organization=self.org, name="Deploy CLI")
        assert key.expires_at is not None
        raw = res.context["new_api_key"]["token"]
        assert raw.startswith("lyn_")
        assert raw.encode() in res.content

        # Second load never reveals raw token again.
        res2 = self.client.get(reverse("org_detail", args=[self.org.pk]))
        assert raw.encode() not in res2.content
        assert key.prefix.encode() in res2.content

        # Token works against DMR REST API without session cookies.
        self.client.logout()
        api_res = self.client.get(
            reverse("api-context-library-list"),
            HTTP_AUTHORIZATION=f"Bearer {raw}",
        )
        assert api_res.status_code == 200

        # Owner revokes key; token stops working immediately.
        self.client.force_login(self.owner)
        rev_res = self.client.post(
            reverse("org_api_key_revoke", args=[self.org.pk, key.pk]),
            follow=True,
        )
        assert rev_res.status_code == 200
        assert b"Revoked" in rev_res.content
        self.client.logout()
        assert (
            self.client.get(
                reverse("api-context-library-list"),
                HTTP_AUTHORIZATION=f"Bearer {raw}",
            ).status_code
            == 401
        )

    def test_delegated_rbac_for_admin_member_and_outsider(self):
        owner_key, _ = OrgApiKey.issue(
            organization=self.org, role=self.owner_role, name="Root Key"
        )
        admin_key, _ = OrgApiKey.issue(
            organization=self.org, role=self.admin_role, name="Admin Key"
        )

        # Admin can issue member key, cannot issue owner key, cannot revoke owner key.
        self.client.force_login(self.admin)
        assert (
            self.client.post(
                reverse("org_api_key_issue", args=[self.org.pk]),
                {"name": "Bot", "role": str(self.member_role.pk)},
            ).status_code
            == 302
        )
        assert OrgApiKey.objects.filter(organization=self.org, name="Bot").exists()

        # Owner role is not in admin's administrable_roles queryset -> invalid form, not created.
        self.client.post(
            reverse("org_api_key_issue", args=[self.org.pk]),
            {"name": "Escalated", "role": str(self.owner_role.pk)},
        )
        assert not OrgApiKey.objects.filter(organization=self.org, name="Escalated").exists()

        assert (
            self.client.post(
                reverse("org_api_key_revoke", args=[self.org.pk, owner_key.pk])
            ).status_code
            == 403
        )
        assert (
            self.client.post(
                reverse("org_api_key_revoke", args=[self.org.pk, admin_key.pk])
            ).status_code
            == 302
        )

        # Member sees no API keys card and gets 403 on issue/revoke.
        self.client.force_login(self.member)
        detail = self.client.get(reverse("org_detail", args=[self.org.pk]))
        assert b"Issue API key" not in detail.content
        assert (
            self.client.post(
                reverse("org_api_key_issue", args=[self.org.pk]),
                {"name": "X", "role": str(self.member_role.pk)},
            ).status_code
            == 403
        )
        assert (
            self.client.post(
                reverse("org_api_key_revoke", args=[self.org.pk, owner_key.pk])
            ).status_code
            == 403
        )

        # Outsider gets 404.
        self.client.force_login(self.outsider)
        assert (
            self.client.post(
                reverse("org_api_key_issue", args=[self.org.pk]),
                {"name": "X", "role": str(self.member_role.pk)},
            ).status_code
            == 404
        )

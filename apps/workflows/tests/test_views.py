import json

from django.test import TestCase
from django.urls import reverse

from apps.orgs.models import MEMBER, Organization, Role
from apps.orgs.rbac import assign_user
from apps.users.models import User
from apps.workflows import services


class WorkflowViewsTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="ui_owner",
            email="ui_owner@example.com",
            password="pw",
        )
        self.other = User.objects.create_user(
            username="ui_other",
            email="ui_other@example.com",
            password="pw",
        )
        self.org = Organization.create_with_owner("UI Org", self.owner).organization
        self.other_org = Organization.create_with_owner("Other UI Org", self.other).organization
        self.wf = services.save_workflow(
            self.org,
            name="UI Flow",
            graph={
                "nodes": [
                    {
                        "step_key": "s1",
                        "kind": "sandbox",
                        "config": {"code": "x * 2"},
                        "input_bindings": {"x": "input.x"},
                    }
                ]
            },
        )

    def test_index_creator_start_run_and_run_detail(self):
        self.client.force_login(self.owner)

        idx = self.client.get(reverse("workflows"))
        assert idx.status_code == 200
        assert b"UI Flow" in idx.content

        creator = self.client.get(reverse("workflow_new"))
        assert creator.status_code == 200
        assert b"workflows/WorkflowCreator" in creator.content
        assert b"h-[calc(100dvh-3.5rem)]" in creator.content
        assert b"run_start_template" in creator.content
        assert b"run_detail_template" in creator.content

        edit = self.client.get(reverse("workflow_edit", kwargs={"slug": self.wf.slug}))
        assert edit.status_code == 200
        assert b"workflow-creator-props" in edit.content

        with self.captureOnCommitCallbacks(execute=True):
            start = self.client.post(
                reverse("workflow_run_start", kwargs={"slug": self.wf.slug}),
                data={"inputs_json": json.dumps({"x": 11})},
            )
        assert start.status_code == 302
        detail = self.client.get(start.url)
        assert detail.status_code == 200
        assert b"workflows/RunMonitor" in detail.content
        assert b"22" in detail.content

    def test_cross_org_run_detail_returns_404(self):
        with self.captureOnCommitCallbacks(execute=True):
            run = services.start_run(self.org, workflow=self.wf, inputs={"x": 5})
        self.client.force_login(self.other)
        res = self.client.get(reverse("workflow_run_detail", kwargs={"run_id": run.id}))
        assert res.status_code == 404

    def test_member_cannot_open_creator_or_delete(self):
        member_user = User.objects.create_user(
            username="ui_member",
            email="ui_member@example.com",
            password="pw",
        )
        m = self.org.memberships.create(user=member_user)
        assign_user(m, Role.objects.get(name=MEMBER))
        self.client.force_login(member_user)
        assert self.client.get(reverse("workflows")).status_code == 200
        assert self.client.get(reverse("workflow_new")).status_code == 403
        assert (
            self.client.post(
                reverse("workflow_delete", kwargs={"slug": self.wf.slug})
            ).status_code
            == 403
        )

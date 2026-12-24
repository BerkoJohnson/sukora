"""Staff can take back an exeat request they made, while it is undecided (D31)."""

from unittest.mock import patch

from django.urls import reverse

from core.models import AcademicTerm, AuditEvent, Exeat, SMSDelivery, StaffRole
from core.services.exeat_workflow import withdraw_exeat
from core.services.guardian_decisions import (
    LINK_CLOSED,
    LINK_LIVE,
    GuardianDecisionError,
    decision_link_status,
    issue_decision_link,
    record_guardian_decision,
)
from core.test_role_flows import RoleFlowFixture

SMS = "core.services.exeat_workflow.enqueue_exeat_event_sms"


class WithdrawExeatTests(RoleFlowFixture):
    def setUp(self):
        super().setUp()
        self.tutor = self.staff("tutor", StaffRole.HOUSE_TUTOR, house=self.house)
        self.exeat = self.make_exeat(self.tutor)

    def url(self, name, exeat=None):
        return reverse(f"core:{name}", args=[(exeat or self.exeat).pk])

    def withdraw(self, client, exeat=None):
        with patch(SMS) as sms:
            response = client.post(self.url("exeat_withdraw", exeat), follow=True)
        return response, sms

    def assert_status(self, status, exeat=None):
        exeat = exeat or self.exeat
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, status)

    def test_requester_withdraws_and_everything_is_recorded(self):
        client = self.signed_in(self.tutor)
        page = client.get(self.url("exeat_detail"))
        self.assertContains(page, self.url("exeat_withdraw"))
        response, sms = self.withdraw(client)
        self.assertContains(response, "was withdrawn")
        self.assertContains(response, "Withdrawn by <strong>tutor</strong>")
        self.assertNotContains(response, self.url("exeat_withdraw"))
        self.assert_status(Exeat.Status.CANCELLED)
        event = AuditEvent.objects.get(action=AuditEvent.Action.EXEAT_CANCELLED)
        self.assertEqual(event.actor, self.tutor)
        self.assertEqual(event.summary, f"Withdrew {self.exeat.exeat_number}")
        self.assertEqual(event.before, {"status": "Pending"})
        self.assertEqual(sms.call_args.args[1], SMSDelivery.EventType.CANCELLED)

    def test_every_kind_of_requester_can_withdraw_in_their_own_workspace(self):
        senior = self.staff("senior", StaffRole.SENIOR_HOUSEMASTER, senior=True)
        teacher = self.staff("teacher", StaffRole.TEACHER, teaches=True)
        head = self.staff("head", StaffRole.ACADEMIC_HEAD, teaches=True)
        for user, workspace in (
            (senior, "boarding"), (teacher, "teaching"), (head, "teaching"),
        ):
            with self.subTest(user.username):
                exeat = self.make_exeat(user)
                client = self.signed_in(user, workspace)
                self.assertContains(
                    client.get(self.url("exeat_detail", exeat)),
                    "Withdraw request" if user != senior else "Cancel",
                )
                self.withdraw(client, exeat)
                self.assert_status(Exeat.Status.CANCELLED, exeat)

    def test_form_master_can_withdraw_own_request(self):
        master = self.staff("master", StaffRole.FORM_MASTER)
        exeat = self.make_exeat(master)
        client = self.signed_in(master)
        self.withdraw(client, exeat)
        self.assert_status(Exeat.Status.CANCELLED, exeat)

    def test_nobody_else_can_withdraw_it(self):
        colleague = self.staff("colleague", StaffRole.HOUSE_TUTOR, house=self.house)
        client = self.signed_in(colleague)
        page = client.get(self.url("exeat_detail"))
        self.assertNotContains(page, "Withdraw request")
        response, sms = self.withdraw(client)
        self.assertContains(response, "Only the person who made this request")
        sms.assert_not_called()
        self.assert_status(Exeat.Status.PENDING)

    def test_a_decided_request_cannot_be_withdrawn(self):
        for status in (Exeat.Status.APPROVED, Exeat.Status.REJECTED):
            with self.subTest(status):
                Exeat.objects.filter(pk=self.exeat.pk).update(status=status)
                client = self.signed_in(self.tutor)
                self.assertNotContains(
                    client.get(self.url("exeat_detail")), "Withdraw request"
                )
                self.withdraw(client)
                self.assert_status(status)

    def test_a_request_from_a_closed_term_can_be_withdrawn(self):
        AcademicTerm.objects.update(is_current=False)
        self.exeat.refresh_from_db()
        with patch(SMS):
            withdraw_exeat(self.exeat, actor=self.tutor)
        self.assert_status(Exeat.Status.CANCELLED)

    def test_guardian_link_stops_working(self):
        token = issue_decision_link(self.exeat, origin="https://school.example").token
        self.assertEqual(decision_link_status(token), LINK_LIVE)
        self.withdraw(self.signed_in(self.tutor))
        self.assertEqual(decision_link_status(token), LINK_CLOSED)
        self.exeat.refresh_from_db()
        with self.assertRaises(GuardianDecisionError):
            record_guardian_decision(
                self.exeat, Exeat.GuardianDecision.APPROVED
            )

    def test_a_link_cannot_withdraw(self):
        client = self.signed_in(self.tutor)
        self.assertEqual(client.get(self.url("exeat_withdraw")).status_code, 405)
        self.assert_status(Exeat.Status.PENDING)

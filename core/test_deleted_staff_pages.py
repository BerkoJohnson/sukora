"""Pages must keep working after the staff member named on a record is deleted."""
from __future__ import annotations

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import create_staff
from core.models import (
    ConfigurationAuditLog,
    DisciplinaryRecord,
    DisputeCase,
    DormitoryCapacityException,
    ExeatReview,
    ExeatScheduleChange,
    GroupSMSCampaign,
    SMSConfiguration,
    SMSOptOut,
    StaffRole,
    TeacherIncidentReport,
    WhatsAppConfiguration,
    WhatsAppConversation,
    WhatsAppMessage,
)
from core.services.group_sms import (
    decide_emergency_sms_review,
    send_emergency_sms_campaign,
)
from core.test_campus_access_control import CampusAcademicsBaseTestCase


class DeletedStaffPageTests(CampusAcademicsBaseTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        leaver = create_staff("leaver", role=StaffRole.ADMIN)
        now = timezone.now()
        WhatsAppConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})

        ExeatScheduleChange.objects.create(
            exeat=cls.exeat_a,
            previous_departure=now,
            previous_return=now + timedelta(days=1),
            new_departure=now,
            new_return=now + timedelta(days=2),
            reason="Moved by leaver",
            changed_by=leaver,
        )
        ExeatReview.objects.update(authorized_by=leaver)
        DormitoryCapacityException.objects.update(approved_by=leaver)
        cls.dispute = DisputeCase.objects.create(
            student=cls.student_a,
            category=DisputeCase.Category.OTHER,
            details="Raised by leaver",
            raised_by=leaver,
            status=DisputeCase.Status.RESOLVED,
            outcome=DisputeCase.Outcome.UPHELD,
            decision_notes="Checked",
            resolved_by=leaver,
            resolved_at=now,
        )
        SMSOptOut.objects.create(
            phone_number="+233240000901", reason="Asked", recorded_by=leaver
        )
        SMSOptOut.objects.create(
            phone_number="+233240000902",
            reason="Asked",
            recorded_by=leaver,
            active=False,
            revoked_by=leaver,
            revoked_at=now,
        )
        chat = WhatsAppConversation.objects.create(
            phone_number="+233240000903", last_inbound_at=now
        )
        WhatsAppMessage.objects.create(
            conversation=chat,
            direction=WhatsAppMessage.Direction.OUTBOUND,
            sender_type=WhatsAppMessage.SenderType.STAFF,
            sent_by=leaver,
            body="Reply from leaver",
        )
        ConfigurationAuditLog.objects.create(
            actor=leaver,
            event=ConfigurationAuditLog.Event.SMS_STATE_CHANGED,
            description="Changed by leaver",
        )
        cls.record = DisciplinaryRecord.objects.filter(student=cls.student_a).first()
        report = cls._incident(cls, cls.student_a)
        TeacherIncidentReport.objects.filter(pk=report.pk).update(
            reported_by=leaver,
            reported_by_name_snapshot="Leaver Snapshot",
            disciplinary_record=cls.record,
        )
        get_user_model().objects.get(pk=leaver.pk).delete()

    def _assert_page(self, text, name, *args, headers=None, **params):
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse(f"core:{name}", args=args), params, headers=headers
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, text)

    def test_exeat_pages(self):
        self._assert_page("Moved by leaver", "exeat_reschedule", self.exeat_a.pk)
        self._assert_page("Former user", "exeat_review_queue")
        self._assert_page("Former user", "exeat_review_decision", self.review_a.pk)

    def test_operations_pages(self):
        self._assert_page("Raised by leaver", "dispute_cases", status="resolved")
        self._assert_page("Raised by leaver", "dispute_detail", self.dispute.pk)
        self._assert_page("Former user", "dormitory_capacity_exceptions")

    def test_messaging_pages(self):
        self._assert_page("Consent restored", "sms_opt_out", status="all")
        self._assert_page("Reply from leaver", "whatsapp_inbox")

    def test_configuration_and_conduct_pages(self):
        self._assert_page("Changed by leaver", "configuration")
        self._assert_page(
            "Leaver Snapshot",
            "incident_detail",
            self.record.pk,
            headers={"HX-Request": "true"},
        )
        self._assert_page("Leaver Snapshot", "academic_head_dashboard")

    def test_an_emergency_review_stays_finished(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        reviewer = create_staff("sms_leaver", role=StaffRole.ADMIN)
        campaign = send_emergency_sms_campaign(
            actor=self.admin,
            scope=GroupSMSCampaign.Scope.ALL_BOARDERS,
            house=None,
            message="Urgent",
            reason="Flood warning",
        )
        decide_emergency_sms_review(
            campaign_id=campaign.pk,
            actor=reviewer,
            outcome=GroupSMSCampaign.ReviewOutcome.UPHELD,
        )
        get_user_model().objects.get(pk=reviewer.pk).delete()

        self.client.force_login(self.admin)
        response = self.client.get(reverse("core:group_sms"))
        self.assertEqual(list(response.context["pending_reviews"]), [])
        self.assertEqual(list(response.context["reviewed_broadcasts"]), [campaign])
        self.assertContains(response, "by Former user on")

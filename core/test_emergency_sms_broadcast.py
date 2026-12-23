"""Tests for the break-glass emergency guardian broadcast lane.

A real incident (a sick student, a blocked road, a power failure) can find one
senior account on duty at 2am, and today's group SMS path needs a *second*
Headmaster account to tap approve. This lane sends now with a mandatory reason
and is reviewed by another senior account within 24 hours, which is the shape
D2 already approved for emergency pass overrides.

Approved 2026-11-05 with three deliberate constraints: the opt-out register is
still honoured, the monthly quota is still enforced, and the sender can never
review their own broadcast.
"""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AuditEvent,
    Dormitory,
    GroupSMSCampaign,
    Guardian,
    House,
    Programme,
    SMSConfiguration,
    SMSDelivery,
    StaffNotification,
    StaffRole,
    Student,
    UserProfile,
)
from core.services.group_sms import (
    decide_emergency_sms_review,
    get_group_sms_recipients_with_holdbacks,
    send_emergency_sms_campaign,
)
from core.services.sms_optout import record_opt_out
from core.testing import create_active_calendar

User = get_user_model()

GUARDIAN_PRIMARY = "+233240000000"
GUARDIAN_ALTERNATE = "+233240000001"
MESSAGE = "South block closes today. Collect your ward before 5 pm."
REASON = "Cholera case confirmed - infirmary asked for an immediate notice."


class _SeniorStaffFixture(TestCase):
    """Two boarding students under one guardian, plus the senior accounts."""

    def setUp(self):
        # No test here needs a real broker; the deliveries themselves are the
        # behaviour under test.
        patcher = patch("core.services.group_sms.enqueue_sms_delivery_task")
        self.queue_task = patcher.start()
        self.addCleanup(patcher.stop)
        create_active_calendar()
        self.house = House.objects.create(name="Lions")
        self.other_house = House.objects.create(name="Eagles")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Block A",
            gender=Dormitory.GenderBlock.MALE,
            capacity=10,
        )
        self.programme = Programme.objects.create(name="General Arts", code="GA")
        self.guardian = Guardian.objects.create(
            full_name="Ama Mensah",
            phone_number=GUARDIAN_PRIMARY[1:],
            alt_phone_number=GUARDIAN_ALTERNATE,
        )
        self.student = Student.objects.create(
            admission_no="EMG001",
            index_number="EMGI001",
            full_name="Kofi Mensah",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dormitory,
            guardian=self.guardian,
        )
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})

    def _headmaster(self, username="headmaster"):
        return User.objects.create_superuser(username=username, password="password123")

    def _senior_housemaster(self, username="senior-hm"):
        user = User.objects.create_user(username=username, password="password123")
        UserProfile.objects.update_or_create(
            user=user, defaults={"role": StaffRole.SENIOR_HOUSEMASTER}
        )
        return user

    def _domestic_head(self, username="domestic-head"):
        user = User.objects.create_user(username=username, password="password123")
        UserProfile.objects.update_or_create(
            user=user, defaults={"role": StaffRole.DOMESTIC_HEAD}
        )
        return user

    def _housemaster(self, username="housemaster-plain"):
        user = User.objects.create_user(username=username, password="password123")
        UserProfile.objects.update_or_create(
            user=user, defaults={"role": StaffRole.HOUSEMASTER}
        )
        return user

    def _send(self, actor, **overrides):
        kwargs = {
            "actor": actor,
            "scope": GroupSMSCampaign.Scope.ALL_BOARDERS,
            "house": None,
            "message": MESSAGE,
            "reason": REASON,
        }
        kwargs.update(overrides)
        with self.captureOnCommitCallbacks(execute=True):
            return send_emergency_sms_campaign(**kwargs)


class EmergencySendTests(_SeniorStaffFixture):
    def test_one_senior_account_can_broadcast_without_a_second_approver(self):
        actor = self._domestic_head()

        campaign = self._send(actor)

        self.assertEqual(campaign.status, GroupSMSCampaign.Status.EMERGENCY_SENT)
        self.assertEqual(campaign.emergency_reason, REASON)
        self.assertEqual(campaign.created_by, actor)
        self.assertIsNone(campaign.decided_by)
        self.assertEqual(campaign.recipient_count, 2)
        self.assertEqual(
            [
                campaign.get_status_display()
            ],
            ["Sent under emergency authorization"],
        )

    def test_senior_housemaster_cannot_fire_emergency_broadcast(self):
        actor = self._senior_housemaster()

        with self.assertRaises(PermissionDenied):
            self._send(actor)

        self.assertFalse(GroupSMSCampaign.objects.exists())

    def test_the_broadcast_is_actually_queued_to_the_guardian_numbers(self):
        campaign = self._send(self._headmaster())

        deliveries = list(campaign.deliveries.order_by("phone_number"))
        self.assertEqual(
            [delivery.phone_number for delivery in deliveries],
            [GUARDIAN_PRIMARY, GUARDIAN_ALTERNATE],
        )
        self.assertEqual(self.queue_task.call_count, 2)
        for delivery in deliveries:
            self.assertEqual(delivery.event_type, SMSDelivery.EventType.GROUP)
            self.assertEqual(delivery.status, SMSDelivery.Status.QUEUED)
            self.assertEqual(delivery.dedupe_key, f"group:{campaign.pk}:{delivery.phone_number}")

    def test_a_reason_is_not_optional(self):
        actor = self._domestic_head()

        for blank in ("", "   "):
            with self.subTest(reason=repr(blank)):
                with self.assertRaisesMessage(ValidationError, "reason"):
                    self._send(actor, reason=blank)
        self.assertFalse(GroupSMSCampaign.objects.exists())

    def test_an_ordinary_housemaster_cannot_fire_a_broadcast(self):
        actor = self._housemaster()

        with self.assertRaises(PermissionDenied):
            self._send(actor)

        self.assertFalse(GroupSMSCampaign.objects.exists())
        self.assertEqual(SMSDelivery.objects.count(), 0)

    def test_a_broadcast_is_not_sent_when_sms_is_paused(self):
        SMSConfiguration.objects.update(enabled=False)

        with self.assertRaisesMessage(ValidationError, "disabled"):
            self._send(self._headmaster())

        self.assertEqual(SMSDelivery.objects.count(), 0)

    @override_settings(SMS_ENABLED=True)
    @patch("core.services.group_sms.sms_quota_allows", return_value=False)
    def test_the_monthly_quota_is_not_bypassed_by_urgency(self, _quota):
        actor = self._headmaster()

        with self.assertRaisesMessage(ValidationError, "quota"):
            self._send(actor)

        self.assertEqual(SMSDelivery.objects.count(), 0)

    def test_opted_out_guardians_are_still_left_out_and_counted(self):
        record_opt_out(
            phone_number=GUARDIAN_PRIMARY,
            reason="Guardian asked to stop all SMS.",
            actor=self._headmaster("registrar"),
        )

        campaign = self._send(self._domestic_head())

        self.assertEqual(campaign.recipient_count, 1)
        self.assertEqual(
            list(campaign.deliveries.values_list("phone_number", flat=True)),
            [GUARDIAN_ALTERNATE],
        )
        recipients, withheld = get_group_sms_recipients_with_holdbacks(
            GroupSMSCampaign.Scope.ALL_BOARDERS
        )
        self.assertEqual(withheld, {GUARDIAN_PRIMARY})
        self.assertEqual(list(recipients), [GUARDIAN_ALTERNATE])

    def test_a_broadcast_with_no_reachable_guardian_is_refused(self):
        registrar = self._headmaster("registrar-two")
        for number in (GUARDIAN_PRIMARY, GUARDIAN_ALTERNATE):
            record_opt_out(
                phone_number=number, reason="Opted out.", actor=registrar
            )

        with self.assertRaisesMessage(ValidationError, "opted out of SMS"):
            self._send(self._domestic_head())

    def test_the_broadcast_is_written_to_the_audit_trail(self):
        actor = self._domestic_head()

        campaign = self._send(actor)

        event = AuditEvent.objects.get(
            action=AuditEvent.Action.EMERGENCY_OVERRIDE,
            target_type="GroupSMSCampaign",
            target_id=campaign.pk,
        )
        self.assertEqual(event.actor, actor)
        self.assertIn("emergency", event.summary.lower())

    def test_every_senior_account_is_told_the_moment_it_goes_out(self):
        headmaster = self._headmaster("loud-headmaster")
        sender = self._domestic_head("loud-sender")

        self._send(sender)

        alerts = StaffNotification.objects.filter(
            kind=StaffNotification.Kind.EMERGENCY_BROADCAST,
        )
        notified = set(alerts.values_list("user_id", flat=True))
        self.assertEqual(notified, {headmaster.pk, sender.pk})
        alert = alerts.get(user=headmaster)
        self.assertIn("2 guardians", alert.message)
        self.assertEqual(alert.url, reverse("core:group_sms"))


class EmergencyReviewTests(_SeniorStaffFixture):
    def _sent(self, actor=None):
        return self._send(actor or self._domestic_head())

    def test_the_sender_cannot_clear_their_own_broadcast(self):
        sender = self._domestic_head("self-reviewer")
        campaign = self._sent(sender)

        with self.assertRaisesMessage(ValidationError, "different"):
            decide_emergency_sms_review(
                campaign_id=campaign.pk,
                actor=sender,
                outcome=GroupSMSCampaign.ReviewOutcome.UPHELD,
            )

        campaign.refresh_from_db()
        self.assertIsNone(campaign.reviewed_by)

    def test_a_second_senior_account_records_the_outcome(self):
        campaign = self._sent(self._domestic_head("upholder-sender"))
        reviewer = self._headmaster("upholder")

        reviewed = decide_emergency_sms_review(
            campaign_id=campaign.pk,
            actor=reviewer,
            outcome=GroupSMSCampaign.ReviewOutcome.UPHELD,
            note="Correct call. Infirmary log matches.",
        )

        self.assertEqual(reviewed.reviewed_by, reviewer)
        self.assertIsNotNone(reviewed.reviewed_at)
        self.assertEqual(
            reviewed.review_outcome, GroupSMSCampaign.ReviewOutcome.UPHELD
        )
        self.assertEqual(reviewed.review_note, "Correct call. Infirmary log matches.")

    def test_a_recorded_review_cannot_be_replaced(self):
        campaign = self._sent(self._domestic_head("final-sender"))
        reviewer = self._headmaster("final-reviewer")
        decide_emergency_sms_review(
            campaign_id=campaign.pk,
            actor=reviewer,
            outcome=GroupSMSCampaign.ReviewOutcome.REJECTED,
            note="Not justified.",
        )

        with self.assertRaisesMessage(ValidationError, "already been reviewed"):
            decide_emergency_sms_review(
                campaign_id=campaign.pk,
                actor=reviewer,
                outcome=GroupSMSCampaign.ReviewOutcome.UPHELD,
            )

        campaign.refresh_from_db()
        self.assertEqual(
            campaign.review_outcome, GroupSMSCampaign.ReviewOutcome.REJECTED
        )
        self.assertEqual(campaign.review_note, "Not justified.")

    def test_an_ordinary_housemaster_cannot_review_a_broadcast(self):
        campaign = self._sent()

        with self.assertRaises(PermissionDenied):
            decide_emergency_sms_review(
                campaign_id=campaign.pk,
                actor=self._housemaster(),
                outcome=GroupSMSCampaign.ReviewOutcome.UPHELD,
            )

    def test_escalating_a_broadcast_needs_an_explanation(self):
        campaign = self._sent()

        with self.assertRaisesMessage(ValidationError, "reason"):
            decide_emergency_sms_review(
                campaign_id=campaign.pk,
                actor=self._headmaster("escalator"),
                outcome=GroupSMSCampaign.ReviewOutcome.ESCALATED,
                note="",
            )

    def test_only_unreviewed_broadcasts_are_awaiting_a_review(self):
        reviewer = self._headmaster("pending-checker")
        first = self._sent(self._domestic_head("pending-sender-one"))
        self._sent(self._domestic_head("pending-sender-two"))

        decide_emergency_sms_review(
            campaign_id=first.pk,
            actor=reviewer,
            outcome=GroupSMSCampaign.ReviewOutcome.UPHELD,
        )

        pending = GroupSMSCampaign.objects.filter(
            status=GroupSMSCampaign.Status.EMERGENCY_SENT,
            reviewed_by__isnull=True,
        )
        self.assertEqual(list(pending), [p for p in pending if p.pk != first.pk])
        self.assertEqual(pending.count(), 1)


class EmergencyBroadcastPageTests(_SeniorStaffFixture):
    def _login(self, user):
        self.client.force_login(user)
        return reverse("core:group_sms")

    def test_a_senior_housemaster_can_open_the_broadcast_page(self):
        url = self._login(self._domestic_head("page-senior"))

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Emergency broadcast")
        self.assertContains(
            response,
            'data-confirm-message="This emergency broadcast will be sent immediately and cannot be undone. Send it now?"',
        )
        self.assertContains(response, 'data-confirm-title="Send Emergency Broadcast"')
        self.assertContains(response, 'data-confirm-button="Send Now"')

    def test_sending_from_the_page_stamps_the_account_that_sent_it(self):
        sender = self._domestic_head("page-sender")
        url = self._login(sender)

        response = self.client.post(
            url,
            {
                "action": "emergency_send",
                "emergency-scope": GroupSMSCampaign.Scope.ALL_BOARDERS,
                "emergency-message": MESSAGE,
                "emergency-reason": REASON,
            },
        )

        self.assertEqual(response.status_code, 302)
        campaign = GroupSMSCampaign.objects.get()
        self.assertEqual(campaign.status, GroupSMSCampaign.Status.EMERGENCY_SENT)
        self.assertEqual(campaign.created_by, sender)

    def test_an_unreviewed_broadcast_shows_up_awaiting_review(self):
        url = self._login(self._headmaster("page-reviewer"))
        self._send(self._domestic_head("page-broadcaster"))

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Awaiting 24-hour review")
        self.assertContains(response, REASON)

    def test_reviewing_from_the_page_clears_it_from_the_pending_table(self):
        sender = self._domestic_head("page-review-sender")
        campaign = self._send(sender)
        url = self._login(self._headmaster("page-review-actor"))

        response = self.client.post(
            url,
            {
                "action": "review",
                "campaign_id": str(campaign.pk),
                "review_outcome": GroupSMSCampaign.ReviewOutcome.UPHELD,
                "review_note": "Justified.",
            },
        )

        self.assertEqual(response.status_code, 302)
        campaign.refresh_from_db()
        self.assertEqual(campaign.review_outcome, GroupSMSCampaign.ReviewOutcome.UPHELD)

        response = self.client.get(url)
        self.assertNotContains(response, "Awaiting 24-hour review")

    def test_a_reviewed_broadcast_stays_readable_on_the_page(self):
        """Break-glass history is the point of the review, so it must not vanish."""
        campaign = self._send(self._domestic_head("stay-visible-sender"))
        reviewer = self._headmaster("stay-visible-reviewer")
        url = self._login(reviewer)
        decide_emergency_sms_review(
            campaign_id=campaign.pk,
            actor=reviewer,
            outcome=GroupSMSCampaign.ReviewOutcome.ESCALATED,
            note="Infirmary was not consulted.",
        )

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Reviewed emergency broadcasts")
        self.assertContains(response, "Infirmary was not consulted.")

    def test_a_senior_housemaster_still_needs_a_second_person_to_send_normally(self):
        """The emergency lane must not loosen the ordinary group path."""
        sender = self._domestic_head("page-ordinary")
        url = self._login(sender)

        submit_resp = self.client.post(
            url,
            {
                "action": "submit",
                "scope": GroupSMSCampaign.Scope.ALL_BOARDERS,
                "message": MESSAGE,
            },
        )
        self.assertEqual(submit_resp.status_code, 302)
        campaign = GroupSMSCampaign.objects.get()
        self.assertEqual(campaign.status, GroupSMSCampaign.Status.PENDING)
        self.assertEqual(SMSDelivery.objects.count(), 0)

        approve_resp = self.client.post(
            url,
            {
                "action": "approve",
                "campaign_id": str(campaign.pk),
            },
        )
        self.assertEqual(approve_resp.status_code, 302)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, GroupSMSCampaign.Status.PENDING)
        self.assertEqual(SMSDelivery.objects.count(), 0)

    def test_the_broadcast_message_is_checked_before_it_is_sent(self):
        url = self._login(self._headmaster("page-blank-message"))

        response = self.client.post(
            url,
            {
                "action": "emergency_send",
                "emergency-scope": GroupSMSCampaign.Scope.ALL_BOARDERS,
                "emergency-message": "",
                "emergency-reason": REASON,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(GroupSMSCampaign.objects.exists())
        self.assertContains(response, "This field is required")

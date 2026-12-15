"""Tests for the manual SMS opt-out register required by DECISIONS.md D6.

D6 lets the school send SMS only while it can honour "stop texting me", and
until inbound STOP handling exists the register has to be maintained by hand.
These tests cover the register itself, the two outbound paths that must consult
it, and the page a Headmaster uses to keep it.
"""

import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AuditEvent,
    Dormitory,
    Exeat,
    GroupSMSCampaign,
    Guardian,
    House,
    HouseMaster,
    SMSConfiguration,
    SMSDelivery,
    SMSOptOut,
    StaffRole,
    Student,
    UserProfile,
)
from core.services.group_sms import (
    create_group_sms_campaign,
    decide_group_sms_campaign,
    get_group_sms_recipients,
)
from core.services.sms import enqueue_exeat_event_sms
from core.services.sms_optout import (
    is_opted_out,
    opted_out_numbers,
    process_inbound_sms_keyword,
    record_opt_out,
    revoke_opt_out,
)
from core.testing import create_active_calendar

User = get_user_model()

GUARDIAN_PRIMARY = "0240000000"
GUARDIAN_ALTERNATE = "+233240000001"
HOUSEMASTER_PHONE = "0240000002"


class _School(TestCase):
    """One boarding student, one guardian with two numbers, one housemaster."""

    def setUp(self):
        create_active_calendar()
        self.house = House.objects.create(name="Lions")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Block A",
            gender=Dormitory.GenderBlock.MALE,
            capacity=10,
        )
        from core.models import Programme

        self.programme = Programme.objects.create(name="General Arts", code="GA")
        self.guardian = Guardian.objects.create(
            full_name="Ama Mensah",
            phone_number=GUARDIAN_PRIMARY,
            alt_phone_number=GUARDIAN_ALTERNATE,
        )
        self.student = Student.objects.create(
            admission_no="OPT001",
            index_number="OPTI001",
            full_name="Kofi Mensah",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dormitory,
            guardian=self.guardian,
        )
        self.housemaster = HouseMaster.objects.create(
            full_name="Yaw Boateng",
            staff_id="OPT-HM-001",
            phone_number=HOUSEMASTER_PHONE,
            house=self.house,
        )
        now = timezone.now()
        self.exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Family visit",
            destination="Accra",
            expected_departure=now - timezone.timedelta(days=1),
            expected_return=now + timezone.timedelta(hours=2),
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})

    def _admin(self, username):
        return User.objects.create_superuser(
            username=username, password="password123"
        )


class OptOutRegisterTests(_School):
    def test_recording_an_opt_out_stores_the_number_the_sender_needs(self):
        entry = record_opt_out(
            phone_number="024 000 0000",
            reason="Guardian asked the school to stop sending messages.",
            actor=self._admin("register-one"),
        )

        self.assertEqual(entry.phone_number, "+233240000000")
        self.assertTrue(entry.active)

    def test_the_register_keeps_who_recorded_it_and_why(self):
        actor = self._admin("register-two")

        entry = record_opt_out(
            phone_number=GUARDIAN_ALTERNATE,
            reason="Guardian says the phone is shared with work.",
            actor=actor,
        )

        self.assertEqual(entry.recorded_by, actor)
        self.assertEqual(
            entry.reason, "Guardian says the phone is shared with work."
        )
        self.assertIsNotNone(entry.created_at)

    def test_a_number_that_cannot_be_dialled_cannot_be_registered(self):
        actor = self._admin("register-three")

        with self.assertRaises(ValidationError):
            record_opt_out(
                phone_number="not-a-phone", reason="Test", actor=actor
            )

    def test_an_opt_out_without_a_reason_is_refused(self):
        """A blank register tells nobody why the guardian was silenced."""
        actor = self._admin("register-four")

        with self.assertRaises(ValidationError):
            record_opt_out(phone_number=GUARDIAN_PRIMARY, reason="  ", actor=actor)

    def test_registering_the_same_number_twice_updates_one_entry(self):
        actor = self._admin("register-five")
        first = record_opt_out(
            phone_number=GUARDIAN_PRIMARY, reason="No longer wanted.", actor=actor
        )

        entry = record_opt_out(
            phone_number=GUARDIAN_PRIMARY,
            reason="Guardian repeated the request by phone.",
            actor=actor,
        )

        self.assertEqual(SMSOptOut.objects.count(), 1)
        self.assertEqual(entry.pk, first.pk)
        self.assertEqual(entry.reason, "Guardian repeated the request by phone.")

    def test_revoking_an_opt_out_puts_the_number_back_in_the_pool(self):
        actor = self._admin("register-six")
        record_opt_out(
            phone_number=GUARDIAN_PRIMARY, reason="No longer wanted.", actor=actor
        )

        entry = revoke_opt_out(
            phone_number=GUARDIAN_PRIMARY,
            actor=actor,
        )

        self.assertFalse(entry.active)
        self.assertEqual(entry.revoked_by, actor)
        self.assertIsNotNone(entry.revoked_at)
        self.assertFalse(is_opted_out(GUARDIAN_PRIMARY))
        self.assertTrue(
            SMSOptOut.objects.filter(phone_number="+233240000000").exists(),
            "The withdrawn entry must stay for the audit trail.",
        )

    def test_consenting_again_to_a_number_never_registered_is_rejected(self):
        """Stops a typo in a revoke from silently doing nothing."""
        actor = self._admin("register-seven")

        with self.assertRaises(ValidationError):
            revoke_opt_out(phone_number="0200000000", actor=actor)

    def test_registering_a_withdrawn_number_silences_it_again(self):
        actor = self._admin("register-ten")
        entry = record_opt_out(
            phone_number=GUARDIAN_PRIMARY, reason="Stopped.", actor=actor
        )
        revoke_opt_out(phone_number=GUARDIAN_PRIMARY, actor=actor)

        revived = record_opt_out(
            phone_number=GUARDIAN_PRIMARY,
            reason="Guardian asked again a month later.",
            actor=actor,
        )

        self.assertEqual(revived.pk, entry.pk)
        self.assertTrue(revived.active)
        self.assertIsNone(revived.revoked_at)
        self.assertEqual(SMSOptOut.objects.count(), 1)

    def test_lookups_accept_the_formats_staff_and_records_write(self):
        actor = self._admin("register-eight")
        record_opt_out(phone_number=GUARDIAN_PRIMARY, reason="Stopped.", actor=actor)

        self.assertTrue(is_opted_out("+233 24 000 0000"))
        self.assertTrue(is_opted_out("024-000-0000"))
        self.assertFalse(is_opted_out(GUARDIAN_ALTERNATE))
        self.assertEqual(
            opted_out_numbers([GUARDIAN_PRIMARY, GUARDIAN_ALTERNATE, "junk"]),
            {"+233240000000"},
        )

    def test_withdrawn_entries_do_not_suppress_anything(self):
        actor = self._admin("register-nine")
        record_opt_out(phone_number=GUARDIAN_PRIMARY, reason="Stopped.", actor=actor)
        revoke_opt_out(phone_number=GUARDIAN_PRIMARY, actor=actor)

        self.assertEqual(opted_out_numbers([GUARDIAN_PRIMARY]), set())


class GroupSMSOptOutTests(_School):
    def test_an_opted_out_number_is_left_out_of_the_recipient_group(self):
        record_opt_out(
            phone_number=GUARDIAN_PRIMARY,
            reason="Guardian opted out of group messages.",
            actor=self._admin("group-one"),
        )

        recipients = get_group_sms_recipients(GroupSMSCampaign.Scope.ALL_BOARDERS)

        self.assertNotIn("+233240000000", recipients)
        self.assertIn("+233240000001", recipients)

    def test_a_group_whose_guardians_all_opted_out_cannot_be_sent(self):
        actor = self._admin("group-two")
        for number in (GUARDIAN_PRIMARY, GUARDIAN_ALTERNATE):
            record_opt_out(phone_number=number, reason="Opted out.", actor=actor)

        with self.assertRaisesMessage(
            ValidationError, "opted out of SMS"
        ):
            get_group_sms_recipients(GroupSMSCampaign.Scope.ALL_BOARDERS)

    @override_settings(SMS_ENABLED=True)
    @patch("core.services.group_sms.enqueue_sms_delivery_task")
    def test_an_approved_campaign_queues_nothing_for_an_opted_out_number(
        self, queue_delivery
    ):
        requester = self._admin("group-three")
        approver = self._admin("group-four")
        record_opt_out(
            phone_number=GUARDIAN_PRIMARY, reason="Opted out.", actor=requester
        )

        campaign = create_group_sms_campaign(
            actor=requester,
            scope=GroupSMSCampaign.Scope.ALL_BOARDERS,
            house=None,
            message="School closes at 3 pm today.",
        )
        self.assertEqual(campaign.recipient_count, 1)

        with self.captureOnCommitCallbacks(execute=True):
            approved = decide_group_sms_campaign(
                campaign_id=campaign.pk, actor=approver, approve=True
            )

        phones = list(approved.deliveries.values_list("phone_number", flat=True))
        self.assertEqual(phones, ["+233240000001"])
        self.assertEqual(queue_delivery.call_count, 1)


class ExeatSMSTests(_School):
    @override_settings(SMS_ENABLED=True)
    @patch("core.services.sms.enqueue_sms_delivery_task")
    def test_an_opted_out_guardian_is_not_sent_the_exeat_news(self, queue_task):
        record_opt_out(
            phone_number=GUARDIAN_PRIMARY,
            reason="Guardian does not want pass updates.",
            actor=self._admin("exeat-one"),
        )

        deliveries = enqueue_exeat_event_sms(
            self.exeat, SMSDelivery.EventType.APPROVED
        )

        phones = {delivery.phone_number for delivery in deliveries}
        self.assertNotIn("+233240000000", phones)
        self.assertIn("+233240000001", phones, "Only the number registered is silenced.")
        self.assertIn("+233240000002", phones)

    @override_settings(SMS_ENABLED=True)
    @patch("core.services.sms.enqueue_sms_delivery_task")
    def test_a_guardian_who_withdrew_the_opt_out_is_reached_again(self, queue_task):
        actor = self._admin("exeat-two")
        record_opt_out(phone_number=GUARDIAN_PRIMARY, reason="Stop.", actor=actor)
        revoke_opt_out(phone_number=GUARDIAN_PRIMARY, actor=actor)

        deliveries = enqueue_exeat_event_sms(
            self.exeat, SMSDelivery.EventType.APPROVED
        )

        self.assertIn(
            "+233240000000", {delivery.phone_number for delivery in deliveries}
        )

    @override_settings(SMS_ENABLED=True)
    @patch("core.services.sms.enqueue_sms_delivery_task")
    def test_registering_every_number_leaves_an_exeat_event_unsent(self, queue_task):
        actor = self._admin("exeat-three")
        for number in (GUARDIAN_PRIMARY, GUARDIAN_ALTERNATE, HOUSEMASTER_PHONE):
            record_opt_out(phone_number=number, reason="Opted out.", actor=actor)

        deliveries = enqueue_exeat_event_sms(
            self.exeat, SMSDelivery.EventType.APPROVED
        )

        self.assertEqual(deliveries, [])
        self.assertEqual(SMSDelivery.objects.count(), 0)
        queue_task.assert_not_called()


class OptOutRegisterPageTests(_School):
    url_name = "core:sms_opt_out"

    def _post(self, actor, data):
        self.client.force_login(actor)
        return self.client.post(reverse(self.url_name), data)

    def test_the_register_page_shows_what_has_been_recorded(self):
        actor = self._admin("page-one")
        record_opt_out(
            phone_number=GUARDIAN_PRIMARY,
            reason="Guardian asked to stop messages.",
            actor=actor,
        )

        self.client.force_login(actor)
        response = self.client.get(reverse(self.url_name))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "+233240000000")
        self.assertContains(response, "Guardian asked to stop messages.")

    def test_recording_from_the_page_names_the_person_who_did_it(self):
        actor = self._admin("page-two")

        response = self._post(
            actor,
            {
                "action": "record",
                "phone_number": "024 000 0000",
                "reason": "Guardian called the office.",
            },
        )

        self.assertEqual(response.status_code, 302)
        entry = SMSOptOut.objects.get(phone_number="+233240000000")
        self.assertEqual(entry.recorded_by, actor)
        self.assertTrue(entry.active)

    def test_the_page_refuses_a_number_that_cannot_be_dialled(self):
        actor = self._admin("page-three")

        self.client.force_login(actor)
        response = self.client.post(
            reverse(self.url_name),
            {"action": "record", "phone_number": "abc", "reason": "Test."},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "valid phone number")
        self.assertFalse(SMSOptOut.objects.exists())

    def test_revoking_from_the_page_keeps_the_entry_and_records_the_person(self):
        recorder = self._admin("page-four")
        revoker = self._admin("page-five")
        entry = record_opt_out(
            phone_number=GUARDIAN_PRIMARY, reason="Stop.", actor=recorder
        )

        self._post(
            revoker, {"action": "revoke", "opt_out_id": str(entry.pk)}
        )

        entry.refresh_from_db()
        self.assertFalse(entry.active)
        self.assertEqual(entry.revoked_by, revoker)

    def test_a_housemaster_cannot_open_the_register(self):
        teacher = User.objects.create_user(
            username="page-six", password="password123"
        )
        UserProfile.objects.update_or_create(
            user=teacher, defaults={"role": StaffRole.SENIOR_HOUSEMASTER}
        )
        self.client.force_login(teacher)

        response = self.client.get(reverse(self.url_name))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("core:dashboard"))


class InboundSMSOptOutTests(_School):
    def test_stop_keywords_are_normalized_and_audited_once(self):
        for phone, keyword in (
            (GUARDIAN_PRIMARY, "STOP"),
            ("0240000003", " unsubscribe "),
        ):
            with self.subTest(keyword=keyword):
                result = process_inbound_sms_keyword(
                    sender_phone=phone,
                    message_text=keyword,
                )
                self.assertEqual(result, "opted_out")
                self.assertEqual(
                    process_inbound_sms_keyword(
                        sender_phone=phone,
                        message_text="STOP",
                    ),
                    "already_opted_out",
                )

        self.assertEqual(SMSOptOut.objects.filter(active=True).count(), 2)
        self.assertEqual(
            AuditEvent.objects.filter(action=AuditEvent.Action.SMS_OPT_OUT).count(),
            2,
        )

    def test_start_keywords_revoke_active_opt_out_and_are_idempotent(self):
        for phone, keyword in (
            (GUARDIAN_PRIMARY, "START"),
            ("0240000003", "UNSTOP"),
        ):
            with self.subTest(keyword=keyword):
                process_inbound_sms_keyword(
                    sender_phone=phone,
                    message_text="STOP",
                )
                self.assertEqual(
                    process_inbound_sms_keyword(
                        sender_phone=phone,
                        message_text=keyword,
                    ),
                    "opted_in",
                )
                self.assertEqual(
                    process_inbound_sms_keyword(
                        sender_phone=phone,
                        message_text="START",
                    ),
                    "not_opted_out",
                )

        self.assertFalse(SMSOptOut.objects.filter(active=True).exists())
        self.assertEqual(
            AuditEvent.objects.filter(action=AuditEvent.Action.SMS_OPT_IN).count(),
            2,
        )

    def test_unknown_keyword_is_ignored_and_invalid_sender_is_rejected(self):
        self.assertEqual(
            process_inbound_sms_keyword(
                sender_phone=GUARDIAN_PRIMARY,
                message_text="HELP",
            ),
            "ignored",
        )
        with self.assertRaises(ValidationError):
            process_inbound_sms_keyword(sender_phone="not-a-phone", message_text="STOP")

    @override_settings(SMS_WEBHOOK_SECRET="test-inbound-secret")
    def test_webhook_authenticates_and_processes_keyword_payload(self):
        response = self.client.post(
            reverse("core:sms_inbound_webhook"),
            data=json.dumps(
                {
                    "sender_phone": GUARDIAN_PRIMARY,
                    "message_text": "STOP",
                }
            ),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer test-inbound-secret",
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {"status": "opted_out"})
        self.assertTrue(is_opted_out(GUARDIAN_PRIMARY))

    def test_webhook_fails_closed_when_secret_missing_or_invalid(self):
        with self.settings(SMS_WEBHOOK_SECRET=""):
            missing = self.client.post(reverse("core:sms_inbound_webhook"))
        with self.settings(SMS_WEBHOOK_SECRET="configured-secret"):
            invalid = self.client.post(
                reverse("core:sms_inbound_webhook"),
                HTTP_AUTHORIZATION="Bearer wrong-secret",
            )

        self.assertEqual(missing.status_code, 503)
        self.assertEqual(invalid.status_code, 403)

    @override_settings(SMS_WEBHOOK_SECRET="test-inbound-secret")
    @patch("tenancy.entitlements.is_subscription_read_only", return_value=True)
    def test_authenticated_webhook_is_not_blocked_by_read_only_mode(
        self, _read_only
    ):
        self.client.force_login(self._admin("inbound-read-only"))
        response = self.client.post(
            reverse("core:sms_inbound_webhook"),
            data=json.dumps(
                {
                    "sender_phone": GUARDIAN_PRIMARY,
                    "message_text": "STOP",
                }
            ),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer test-inbound-secret",
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(is_opted_out(GUARDIAN_PRIMARY))

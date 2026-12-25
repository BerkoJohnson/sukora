"""Guardian web consent on a pending exeat request.

A guardian taps a link in the REQUESTED SMS and records Approve/Reject against
the pending request. The decision is consent only: the pass stays Pending until
a Housemaster approves it, and a guardian rejection blocks that approval.
"""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import (
    auth,
    create_guardian,
    create_house,
    create_school,
    create_staff,
    create_student,
    login,
    token_from,
)
from core.models import (
    AcademicTerm,
    AuditEvent,
    Exeat,
    ExeatCategory,
    ExeatConfirmation,
    ExeatReview,
    Guardian,
    SMSConfiguration,
    SMSDelivery,
    StaffNotification,
    StaffRole,
    WhatsAppConfiguration,
    WhatsAppDelivery,
)
from core.services.exeat_policy import evaluate_exeat_policy
from core.services.guardian_decisions import (
    LINK_ANSWERED,
    GuardianDecisionError,
    decision_link_status,
    issue_decision_link,
    issue_decision_link_for_request,
    record_guardian_decision,
    record_guardian_phone_decision,
    reissue_guardian_decision_link,
    resolve_decision_link,
)
from core.services.exeat_workflow import (
    approve_exeat,
    approve_with_override,
    decide_exeat_confirmation,
    cancel_exeat,
    reschedule_exeat,
)
from core.services.sms import (
    enqueue_exeat_event_sms,
    enqueue_secondary_guardian_fallback,
)
from core.testing import ensure_active_calendar


class GuardianDecisionLinkTests(TestCase):
    def setUp(self):
        create_school()
        self.year, self.term = ensure_active_calendar()
        self.house = create_house("Unity House")
        self.guardian = create_guardian(phone_number="+233200000222")
        self.student = create_student(
            "GD-001",
            full_name="Akosua Danso",
            house=self.house,
            guardian=self.guardian,
        )
        self.now = timezone.now()

    def _exeat(self, **overrides):
        fields = {
            "student": self.student,
            "academic_term": self.term,
            "exeat_type": Exeat.ExeatType.TOWN,
            "reason": "Dental appointment",
            "destination": "Cape Coast",
            "expected_departure": self.now + timedelta(hours=2),
            "expected_return": self.now + timedelta(hours=6),
            "status": Exeat.Status.PENDING,
        }
        fields.update(overrides)
        return Exeat.objects.create(**fields)

    def _token_from(self, link):
        return link.url.rstrip("/").split("/")[-1]

    def test_existing_request_can_be_updated_after_term_rollover(self):
        exeat = self._exeat()
        next_term = AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_2,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=self.term.end_date,
            end_date=self.year.end_date,
            is_current=True,
        )

        exeat.reason = "Updated after term rollover"
        exeat.save()

        self.assertEqual(exeat.academic_term_id, self.term.pk)
        self.assertTrue(next_term.is_current)

    def test_link_is_stored_hashed_and_the_raw_token_resolves_the_exeat(self):
        """Only the hash is persisted, yet the token in the SMS still resolves."""
        exeat = self._exeat()
        link = issue_decision_link(exeat, origin="https://unity.example.gh")

        exeat.refresh_from_db()
        self.assertNotEqual(exeat.guardian_decision_token_hash, link.token)
        self.assertEqual(len(exeat.guardian_decision_token_hash), 64)
        self.assertEqual(
            resolve_decision_link(link.token).pk,
            exeat.pk,
        )

    def test_link_is_served_from_the_request_origin_not_the_marketing_domain(self):
        exeat = self._exeat()
        link = issue_decision_link(exeat, origin="https://unity.example.gh")
        self.assertTrue(
            link.url.startswith("https://unity.example.gh/"),
            link.url,
        )

    def test_link_expiry_is_capped_at_the_expected_departure(self):
        """A pass leaving in an hour must not leave a live link for two days."""
        exeat = self._exeat(
            expected_departure=self.now + timedelta(hours=1),
            expected_return=self.now + timedelta(hours=3),
        )
        with override_settings(GUARDIAN_DECISION_TTL_HOURS=48):
            issue_decision_link(exeat, origin="https://unity.example.gh")

        exeat.refresh_from_db()
        self.assertLessEqual(
            exeat.guardian_decision_expires_at,
            exeat.expected_departure + timedelta(seconds=1),
        )

    def test_expired_link_no_longer_resolves(self):
        exeat = self._exeat()
        link = issue_decision_link(exeat, origin="https://unity.example.gh")
        exeat.guardian_decision_expires_at = timezone.now() - timedelta(minutes=1)
        exeat.save()

        self.assertIsNone(resolve_decision_link(link.token))

    def test_recording_a_rejection_keeps_the_pass_pending_and_consumes_the_link(self):
        """The guardian consents or refuses; the school still decides."""
        exeat = self._exeat()
        link = issue_decision_link(exeat, origin="https://unity.example.gh")

        record_guardian_decision(exeat, Exeat.GuardianDecision.REJECTED)

        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.PENDING)
        self.assertIsNone(exeat.decided_at)
        self.assertEqual(exeat.guardian_decision, Exeat.GuardianDecision.REJECTED)
        self.assertIsNotNone(exeat.guardian_decided_at)
        self.assertEqual(exeat.guardian_decision_phone, "+233200000222")
        self.assertNotEqual(exeat.guardian_decision_token_hash, "")
        self.assertEqual(decision_link_status(link.token), LINK_ANSWERED)
        self.assertIsNone(resolve_decision_link(link.token))

    def test_a_second_decision_on_the_same_exeat_is_rejected(self):
        exeat = self._exeat()
        link = issue_decision_link(exeat, origin="https://unity.example.gh")
        record_guardian_decision(exeat, Exeat.GuardianDecision.APPROVED)

        with self.assertRaises(GuardianDecisionError):
            record_guardian_decision(
                resolve_decision_link(link.token) or exeat,
                Exeat.GuardianDecision.REJECTED,
            )

    def test_a_stale_exeat_instance_cannot_overwrite_a_guardian_answer(self):
        exeat = self._exeat()
        issue_decision_link(exeat, origin="https://unity.example.gh")
        stale_exeat = Exeat.objects.get(pk=exeat.pk)
        record_guardian_decision(exeat, Exeat.GuardianDecision.APPROVED)

        with self.assertRaises(GuardianDecisionError):
            record_guardian_decision(stale_exeat, Exeat.GuardianDecision.REJECTED)

        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, Exeat.GuardianDecision.APPROVED)


class GuardianDecisionPageTests(TestCase):
    """The guardian taps the SMS link on a phone, so it must survive a browser."""

    def setUp(self):
        create_school()
        self.year, self.term = ensure_active_calendar()
        self.house = create_house("Unity House")
        self.guardian = create_guardian(phone_number="+233200000222")
        self.student = create_student(
            "GD-100",
            full_name="Akosua Danso",
            house=self.house,
            guardian=self.guardian,
        )
        self.now = timezone.now()
        cache.clear()

    def _link(self, **overrides):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Dental appointment",
            destination="Cape Coast",
            expected_departure=now + timedelta(hours=2),
            expected_return=now + timedelta(hours=6),
            status=Exeat.Status.PENDING,
            **overrides,
        )
        link = issue_decision_link(exeat, origin="http://testserver")
        return exeat, link

    def _page(self, link):
        return f"/gd/{link.token}/"

    def test_opening_the_link_shows_the_request_and_records_nothing(self):
        exeat, link = self._link()
        response = self.client.get(self._page(link))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Akosua Danso")
        self.assertContains(response, "I consent to this leave")
        self.assertContains(response, "I do not consent")
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, "")
        self.assertNotEqual(exeat.guardian_decision_token_hash, "")

    def test_a_prefetched_link_cannot_record_a_decision(self):
        """A link scanner or prefetch must not spend the guardian's one answer."""
        exeat, link = self._link()
        response = self.client.get(self._page(link), {"decision": "reject"})

        self.assertEqual(response.status_code, 200)
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, "")

    def test_approving_records_consent_and_keeps_the_pass_pending(self):
        exeat, link = self._link()
        response = self.client.post(
            self._page(link), {"decision": "approved"}
        )

        self.assertEqual(response.status_code, 200)
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, Exeat.GuardianDecision.APPROVED)
        self.assertEqual(exeat.status, Exeat.Status.PENDING)
        self.assertContains(response, "recorded")

    def test_rejecting_records_the_guardian_refusal(self):
        exeat, link = self._link()
        self.client.post(self._page(link), {"decision": "rejected"})

        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, Exeat.GuardianDecision.REJECTED)
        self.assertEqual(exeat.guardian_decision_phone, "+233200000222")

    def test_using_the_link_twice_reports_already_answered_and_blocks_replay(self):
        exeat, link = self._link()
        self.client.post(self._page(link), {"decision": "approved"})

        response = self.client.post(
            self._page(link), {"decision": "rejected"}
        )
        self.assertEqual(response.status_code, 410)
        self.assertContains(response, "already been answered", status_code=410)
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, Exeat.GuardianDecision.APPROVED)

    def test_an_expired_link_explains_that_and_records_nothing(self):
        exeat, link = self._link()
        Exeat.objects.filter(pk=exeat.pk).update(
            guardian_decision_expires_at=timezone.now() - timedelta(minutes=1)
        )

        response = self.client.get(self._page(link))
        self.assertEqual(response.status_code, 410)
        self.assertContains(response, "expired", status_code=410)
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, "")

    def test_a_decision_post_without_a_csrf_token_is_refused(self):
        exeat, link = self._link()
        csrf_client = Client(enforce_csrf_checks=True)

        response = csrf_client.post(
            self._page(link), {"decision": "approved"}
        )
        self.assertEqual(response.status_code, 403)
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, "")

    @override_settings(GUARDIAN_DECISION_RATE_LIMIT=1)
    def test_repeated_decision_attempts_from_one_device_are_refused(self):
        exeat, link = self._link()
        self.client.post(self._page(link), {"decision": "approved"})

        response = self.client.post(
            self._page(link), {"decision": "rejected"}
        )
        self.assertEqual(response.status_code, 429)
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, Exeat.GuardianDecision.APPROVED)

    def test_a_post_without_a_usable_decision_is_refused(self):
        exeat, link = self._link()
        response = self.client.post(self._page(link), {"decision": "maybe"})

        self.assertEqual(response.status_code, 400)
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, "")

    def test_guardian_decision_remains_available_after_the_calendar_closes(self):
        """A pending exeat can be answered after the calendar is closed."""
        exeat, link = self._link()
        self.term.is_current = False
        self.term.save()

        response = self.client.post(self._page(link), {"decision": "approved"})

        self.assertEqual(response.status_code, 200)
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, Exeat.GuardianDecision.APPROVED)
        self.assertIsNone(resolve_decision_link(link.token))
        self.assertEqual(decision_link_status(link.token), LINK_ANSWERED)


# Production tenancy runs with ALLOWED_HOSTS = ["*"] and validates the host
# against the Domain table instead, which is what lets a link be built from
# whichever school host received the request.
@override_settings(ALLOWED_HOSTS=["*"])
class GuardianDecisionMessageTests(TestCase):
    """The link rides in the REQUESTED SMS the school already sends."""

    def setUp(self):
        feature_patcher = patch(
            "tenancy.entitlements.feature_enabled",
            return_value=True,
        )
        feature_patcher.start()
        self.addCleanup(feature_patcher.stop)
        create_school()
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        self.year, self.term = ensure_active_calendar()
        self.house = create_house("Unity House")
        self.guardian = create_guardian(phone_number="+233200000222")
        self.student = create_student(
            "GD-200",
            full_name="Akosua Danso",
            house=self.house,
            guardian=self.guardian,
        )
        self.hm = create_staff("hm", role=StaffRole.HOUSEMASTER, house=self.house)

    def _exeat(self, student=None):
        now = timezone.now()
        return Exeat.objects.create(
            student=student or self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Dental appointment",
            destination="Cape Coast",
            expected_departure=now + timedelta(hours=2),
            expected_return=now + timedelta(hours=6),
            status=Exeat.Status.PENDING,
        )

    def _request(self, host="unity.example.gh"):
        return RequestFactory().get("/", SERVER_NAME=host, secure=True)

    def test_the_requested_guardian_message_carries_a_live_decision_link(self):
        exeat = self._exeat()
        link = issue_decision_link_for_request(exeat, self._request())

        enqueue_exeat_event_sms(
            exeat, SMSDelivery.EventType.REQUESTED, decision_link=link.url
        )

        guardian_message = SMSDelivery.objects.get(
            phone_number="+233200000222"
        ).message
        self.assertIn(link.url, guardian_message)
        self.assertEqual(resolve_decision_link(link.token).pk, exeat.pk)

    def test_only_the_primary_guardian_number_receives_the_decision_link(self):
        self.guardian.alt_phone_number = "+233200000223"
        self.guardian.save(update_fields=["alt_phone_number"])
        exeat = self._exeat()
        link = issue_decision_link_for_request(exeat, self._request())

        enqueue_exeat_event_sms(
            exeat, SMSDelivery.EventType.REQUESTED, decision_link=link.url
        )

        primary_message = SMSDelivery.objects.get(
            phone_number="+233200000222"
        ).message
        alternate_message = SMSDelivery.objects.get(
            phone_number="+233200000223"
        ).message
        self.assertIn(link.url, primary_message)
        self.assertNotIn(link.url, alternate_message)
        self.assertIn("Please ask the primary guardian", alternate_message)

    def test_secondary_guardian_fallback_carries_link_while_pass_is_pending_unanswered(self):
        secondary = Guardian.objects.create(
            full_name="Secondary Guardian",
            phone_number="+233200000224",
        )
        self.student.secondary_guardian = secondary
        self.student.save(update_fields=["secondary_guardian"])
        exeat = self._exeat()
        link = issue_decision_link_for_request(exeat, self._request())
        enqueue_exeat_event_sms(
            exeat, SMSDelivery.EventType.REQUESTED, decision_link=link.url
        )
        primary_delivery = SMSDelivery.objects.get(phone_number="+233200000222")

        fallback = enqueue_secondary_guardian_fallback(primary_delivery)

        self.assertIsNotNone(fallback)
        self.assertIn(link.url, fallback.message)

    def test_secondary_guardian_fallback_omits_link_when_pass_already_answered(self):
        secondary = Guardian.objects.create(
            full_name="Secondary Guardian 2",
            phone_number="+233200000225",
        )
        self.student.secondary_guardian = secondary
        self.student.save(update_fields=["secondary_guardian"])
        exeat = self._exeat()
        link = issue_decision_link_for_request(exeat, self._request())
        enqueue_exeat_event_sms(
            exeat, SMSDelivery.EventType.REQUESTED, decision_link=link.url
        )
        record_guardian_decision(exeat, Exeat.GuardianDecision.APPROVED)
        primary_delivery = SMSDelivery.objects.get(phone_number="+233200000222")

        fallback = enqueue_secondary_guardian_fallback(primary_delivery)

        self.assertIsNotNone(fallback)
        self.assertNotIn(link.url, fallback.message)
        self.assertIn("Please ask the primary guardian or contact the school", fallback.message)

    def test_the_housemaster_copy_does_not_carry_the_link(self):
        exeat = self._exeat()
        link = issue_decision_link_for_request(exeat, self._request())

        enqueue_exeat_event_sms(
            exeat, SMSDelivery.EventType.REQUESTED, decision_link=link.url
        )

        staff_message = SMSDelivery.objects.exclude(
            phone_number="+233200000222"
        ).first().message
        self.assertNotIn(link.token, staff_message)

    def test_only_the_one_requested_message_is_queued_per_guardian_number(self):
        exeat = self._exeat()
        link = issue_decision_link_for_request(exeat, self._request())

        enqueue_exeat_event_sms(
            exeat, SMSDelivery.EventType.REQUESTED, decision_link=link.url
        )

        self.assertEqual(
            SMSDelivery.objects.filter(phone_number="+233200000222").count(), 1
        )

    def test_the_link_is_built_from_the_school_host_that_received_the_request(self):
        exeat = self._exeat()
        link = issue_decision_link_for_request(exeat, self._request("ebono.example.gh"))

        self.assertTrue(link.url.startswith("https://ebono.example.gh/gd/"), link.url)

    def test_a_localhost_request_does_not_issue_an_unusable_guardian_link(self):
        exeat = self._exeat()

        link = issue_decision_link_for_request(
            exeat,
            self._request("atebubu-shs.localhost:8000"),
        )

        self.assertIsNone(link)
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision_token_hash, "")

    def test_an_insecure_request_does_not_issue_a_guardian_link(self):
        exeat = self._exeat()
        request = RequestFactory().get(
            "/",
            SERVER_NAME="unity.example.gh",
            secure=False,
        )

        link = issue_decision_link_for_request(exeat, request)

        self.assertIsNone(link)

    @override_settings(TENANCY_ENABLED=True)
    @patch("tenancy.models.Domain.objects")
    def test_tenant_link_uses_a_verified_school_domain_instead_of_localhost(
        self,
        domain_objects,
    ):
        exeat = self._exeat()
        domain_objects.filter.return_value.order_by.return_value.values_list.return_value = [
            "unity.example.org"
        ]
        request = self._request("atebubu-shs.localhost:8000")
        request.tenant = SimpleNamespace(pk=42)

        link = issue_decision_link_for_request(exeat, request)

        self.assertTrue(link.url.startswith("https://unity.example.org/gd/"), link.url)
        domain_objects.filter.assert_called_once_with(
            tenant_id=42,
            tenant__is_active=True,
            is_verified=True,
            folder="",
        )

    @override_settings(TENANCY_ENABLED=True)
    def test_tenant_request_without_tenant_does_not_trust_incoming_host(self):
        exeat = self._exeat()

        link = issue_decision_link_for_request(
            exeat,
            self._request("unity.example.org"),
        )

        self.assertIsNone(link)

    def test_a_request_without_a_guardian_number_still_queues_the_staff_copy(self):
        day_student = create_student(
            "GD-201", full_name="No Guardian", house=self.house, guardian=None
        )
        exeat = self._exeat(student=day_student)

        self.assertIsNone(issue_decision_link_for_request(exeat, self._request()))
        enqueue_exeat_event_sms(exeat, SMSDelivery.EventType.REQUESTED)

        self.assertEqual(SMSDelivery.objects.count(), 1)
        self.assertEqual(exeat.guardian_decision_token_hash, "")


@override_settings(ALLOWED_HOSTS=["*"])
class GuardianDecisionCreateTests(TestCase):
    """Creating a request is what puts the link in the guardian's hands."""

    def setUp(self):
        cache.clear()
        create_school()
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        self.year, self.term = ensure_active_calendar()
        self.house = create_house("Unity House")
        self.guardian = create_guardian(phone_number="+233200000222")
        self.student = create_student(
            "GD-300",
            full_name="Kofi Mensah",
            house=self.house,
            guardian=self.guardian,
        )
        self.hm = create_staff("hm", role=StaffRole.HOUSEMASTER, house=self.house)
        self.category, _ = ExeatCategory.objects.get_or_create(
            code="town",
            defaults={
                "name": "Town Leave",
                "legacy_exeat_type": Exeat.ExeatType.TOWN,
                "is_active": True,
            },
        )

    def test_creating_a_request_queues_a_guardian_link_on_the_school_host(self):
        now = (timezone.now() + timedelta(days=1)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        payload = {
            "student_id": str(self.student.pk),
            "exeat_type": Exeat.ExeatType.TOWN,
            "expected_departure": (now + timedelta(hours=2)).isoformat(),
            "expected_return": (now + timedelta(hours=6)).isoformat(),
            "destination": "Cape Coast",
            "reason": "Dental appointment",
        }
        token = token_from(login(self.client, "hm"))
        response = self.client.post(
            "/api/v1/exeats/",
            data=json.dumps(payload),
            content_type="application/json",
            secure=True,
            **auth(token),
            HTTP_HOST="unity.example.gh",
        )

        self.assertEqual(response.status_code, 201, response.content)
        exeat = Exeat.objects.get(pk=response.json()["data"]["id"])
        guardian_message = SMSDelivery.objects.get(
            phone_number="+233200000222"
        ).message
        self.assertIn("https://unity.example.gh/gd/", guardian_message)
        token_in_link = guardian_message.rsplit("/gd/", 1)[1].split("/")[0]
        self.assertEqual(resolve_decision_link(token_in_link).pk, exeat.pk)

    def test_web_create_warns_about_domain_when_no_public_origin(self):
        departure = (timezone.now() + timedelta(days=1)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        expected_return = departure.replace(hour=14)
        self.client.force_login(self.hm)
        response = self.client.post(
            "/exeats/new/",
            data={
                "student": str(self.student.pk),
                "exeat_type": Exeat.ExeatType.TOWN,
                "expected_departure": departure.strftime("%Y-%m-%dT%H:%M"),
                "expected_return": expected_return.strftime("%Y-%m-%dT%H:%M"),
                "destination": "Cape Coast",
                "reason": "Dental appointment",
            },
            HTTP_HOST="localhost:8000",
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        messages_text = " ".join(str(m) for m in response.context["messages"])
        self.assertIn("verified public HTTPS school domain", messages_text)

    def test_web_create_warns_about_past_departure_when_origin_is_valid(self):
        # A departure a few minutes ago is still accepted, but its link has expired.
        past_departure = timezone.localtime() - timedelta(minutes=2)
        past_return = past_departure + timedelta(hours=4)
        self.client.force_login(self.hm)
        response = self.client.post(
            "/exeats/new/",
            data={
                "student": str(self.student.pk),
                "exeat_type": Exeat.ExeatType.TOWN,
                "expected_departure": past_departure.strftime("%Y-%m-%dT%H:%M"),
                "expected_return": past_return.strftime("%Y-%m-%dT%H:%M"),
                "destination": "Cape Coast",
                "reason": "Dental appointment",
            },
            secure=True,
            HTTP_HOST="unity.example.gh",
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        messages_text = " ".join(str(m) for m in response.context["messages"])
        self.assertIn("scheduled departure time has already passed", messages_text)
        self.assertNotIn("verified public HTTPS school domain", messages_text)


class _AnsweredRequest:
    """Shared fixture: a pending request a guardian has answered over SMS."""

    def setUp(self):
        create_school()
        self.year, self.term = ensure_active_calendar()
        self.house = create_house("Unity House")
        self.guardian = create_guardian(phone_number="+233200000222")
        self.student = create_student(
            "GD-400",
            full_name="Yaw Boateng",
            house=self.house,
            guardian=self.guardian,
        )
        self.hm = create_staff("hm", role=StaffRole.HOUSEMASTER, house=self.house)
        self.admin = create_staff("admin", role=StaffRole.ADMIN)
        cache.clear()

    def _answered(self, decision, exeat_type=Exeat.ExeatType.TOWN):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=exeat_type,
            reason="Family visit",
            destination="Kokrobito",
            expected_departure=now + timedelta(hours=2),
            expected_return=now + timedelta(hours=6),
            status=Exeat.Status.PENDING,
        )
        issue_decision_link(exeat, origin="http://testserver")
        if decision:
            record_guardian_decision(exeat, decision)
        return exeat


class GuardianRejectionApprovalBlockTests(_AnsweredRequest, TestCase):
    """A guardian rejection stops the ordinary approval without ending the case."""

    @override_settings(SMS_ENABLED=True)
    @patch("core.services.sms.enqueue_sms_delivery_task")
    def test_emergency_override_queues_approved_sms_for_guardian_and_housemaster(
        self, enqueue_delivery
    ):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        exeat = self._answered(
            Exeat.GuardianDecision.REJECTED,
            exeat_type=Exeat.ExeatType.EMERGENCY,
        )

        with self.captureOnCommitCallbacks(execute=True):
            approve_with_override(
                exeat,
                actor=self.admin,
                reason="Immediate safety concern.",
            )

        deliveries = SMSDelivery.objects.filter(
            exeat=exeat,
            event_type=SMSDelivery.EventType.APPROVED,
        )
        self.assertEqual(
            set(deliveries.values_list("phone_number", flat=True)),
            {"+233200000222", "+233200000001"},
        )
        self.assertEqual(enqueue_delivery.call_count, 2)

    def test_a_guardian_rejection_blocks_the_housemaster_approval(self):
        exeat = self._answered(Exeat.GuardianDecision.REJECTED)
        self.client.force_login(self.hm)

        response = self.client.post(
            reverse("core:exeat_action", args=[exeat.pk, "approve"]), follow=True
        )

        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.PENDING)
        self.assertContains(response, "guardian rejected")

    def test_a_guardian_rejection_does_not_block_the_housemaster_rejection(self):
        exeat = self._answered(Exeat.GuardianDecision.REJECTED)
        self.client.force_login(self.hm)

        self.client.post(
            reverse("core:exeat_action", args=[exeat.pk, "reject"]),
            {"approval_remarks": "Guardian declined, student stays on campus."},
        )

        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.REJECTED)

    def test_a_guardian_approval_leaves_the_ordinary_approval_open(self):
        exeat = self._answered(Exeat.GuardianDecision.APPROVED)
        self.client.force_login(self.hm)

        self.client.post(reverse("core:exeat_action", args=[exeat.pk, "approve"]))

        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)

    def test_no_guardian_answer_does_not_block_ordinary_approval(self):
        exeat = self._answered("")
        self.client.force_login(self.hm)

        self.client.post(reverse("core:exeat_action", args=[exeat.pk, "approve"]))

        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, "")
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)

    @patch("core.services.exeat_workflow.enqueue_exeat_event_sms")
    def test_emergency_override_audit_records_guardian_rejection_context(
        self, enqueue_sms
    ):
        exeat = self._answered(
            Exeat.GuardianDecision.REJECTED,
            exeat_type=Exeat.ExeatType.EMERGENCY,
        )

        approve_with_override(
            exeat,
            actor=self.admin,
            reason="Immediate safety concern.",
        )
        enqueue_sms.assert_called_once_with(
            exeat,
            SMSDelivery.EventType.APPROVED,
        )

        event = AuditEvent.objects.get(
            action=AuditEvent.Action.EMERGENCY_OVERRIDE,
            target_id=str(exeat.pk),
        )
        self.assertEqual(
            event.before["guardian_consent"]["decision"],
            Exeat.GuardianDecision.REJECTED,
        )
        self.assertIsNotNone(event.before["guardian_consent"]["decided_at"])
        self.assertEqual(
            event.before["guardian_consent"]["phone"],
            "+233200000222",
        )

    def test_the_review_page_refuses_an_approval_the_guardian_rejected(self):
        exeat = self._answered(Exeat.GuardianDecision.REJECTED)
        self.client.force_login(self.hm)

        response = self.client.post(
            reverse("core:exeat_review", args=[exeat.pk]),
            {
                "status": Exeat.Status.APPROVED,
                "approved_by": self.hm.housemaster.pk,
                "approval_remarks": "",
            },
            follow=True,
        )

        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.PENDING)
        self.assertContains(response, "guardian rejected")

    def test_the_api_refuses_an_approval_the_guardian_rejected(self):
        exeat = self._answered(Exeat.GuardianDecision.REJECTED)
        token = token_from(login(self.client, "hm"))

        response = self.client.post(
            f"/api/v1/exeats/{exeat.pk}/approve/",
            data=json.dumps({}),
            content_type="application/json",
            **auth(token),
        )

        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.json()["error"]["code"], "guardian_rejected")
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.PENDING)

    def test_the_emergency_override_still_opens_after_a_guardian_rejection(self):
        exeat = self._answered(
            Exeat.GuardianDecision.REJECTED, exeat_type=Exeat.ExeatType.EMERGENCY
        )
        token = token_from(login(self.client, "admin"))

        response = self.client.post(
            f"/api/v1/exeats/{exeat.pk}/override/",
            data=json.dumps({"reason": "Uncle collected him; guardian unreachable."}),
            content_type="application/json",
            **auth(token),
        )

        self.assertEqual(response.status_code, 200, response.content)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)
        self.assertTrue(exeat.is_emergency_override)


class GuardianDecisionStaffNotificationTests(_AnsweredRequest, TestCase):
    """The answer has to reach the desk on its own; staff must not poll for it."""

    def setUp(self):
        super().setUp()
        self.other_hm = create_staff(
            "other-hm", role=StaffRole.HOUSEMASTER, house=create_house("Ebono House")
        )

    def _answer(self, exeat, decision):
        link = issue_decision_link(exeat, origin="http://testserver")
        return self.client.post(self._page(link), {"decision": decision})

    @staticmethod
    def _page(link):
        return f"/gd/{link.token}/"

    def test_the_students_housemaster_is_told_when_the_guardian_answers(self):
        exeat = self._answered("")

        response = self._answer(exeat, "rejected")

        self.assertEqual(response.status_code, 200, response.content)
        notification = StaffNotification.objects.get(user=self.hm)
        self.assertEqual(notification.kind, StaffNotification.Kind.GUARDIAN_DECISION)
        self.assertIn("Guardian declined consent", notification.title)
        self.assertIn(exeat.exeat_number, notification.message)
        self.assertEqual(
            notification.url, reverse("core:exeat_detail", args=[exeat.pk])
        )

    def test_an_administrator_is_told_about_the_guardians_answer(self):
        exeat = self._answered("")

        self._answer(exeat, "approved")

        self.assertTrue(
            StaffNotification.objects.filter(
                user=self.admin,
                kind=StaffNotification.Kind.GUARDIAN_DECISION,
            ).exists()
        )

    def test_a_housemaster_from_another_house_is_not_told(self):
        exeat = self._answered("")

        self._answer(exeat, "rejected")

        self.assertFalse(StaffNotification.objects.filter(user=self.other_hm).exists())

    @patch("core.services.guardian_decisions.StaffNotification")
    def test_the_guardians_answer_survives_a_broken_notification_bell(
        self, notification_model
    ):
        """A missing bell must never cost the guardian their one answer."""
        notification_model.objects.bulk_create.side_effect = RuntimeError("bell broke")
        exeat = self._answered("")

        response = self._answer(exeat, "rejected")

        self.assertEqual(response.status_code, 200, response.content)
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, Exeat.GuardianDecision.REJECTED)


class GuardianDecisionStaffVisibilityTests(_AnsweredRequest, TestCase):
    """The approver has to see the guardian's answer before, not after, deciding."""

    def test_the_approvals_hub_names_a_guardian_rejection(self):
        self._answered(Exeat.GuardianDecision.REJECTED)
        self.client.force_login(self.hm)

        response = self.client.get("/exeats/pending-approvals/")

        self.assertContains(response, "Guardian declined consent")

    def test_the_approvals_hub_shows_guardian_consent(self):
        self._answered(Exeat.GuardianDecision.APPROVED)
        self.client.force_login(self.hm)

        response = self.client.get("/exeats/pending-approvals/")

        self.assertContains(response, "Guardian consented")

    def test_the_approvals_hub_says_when_the_guardian_has_not_answered_yet(self):
        self._answered("")
        self.client.force_login(self.hm)

        response = self.client.get("/exeats/pending-approvals/")

        self.assertContains(response, "Awaiting online consent link")

    def test_the_exeat_page_shows_the_guardians_answer(self):
        exeat = self._answered(Exeat.GuardianDecision.REJECTED)
        self.client.force_login(self.hm)

        response = self.client.get(f"/exeats/{exeat.pk}/")

        self.assertContains(response, "Guardian declined consent")

    def test_the_exeat_page_keeps_consent_visible_after_school_approval(self):
        exeat = self._answered(Exeat.GuardianDecision.APPROVED)
        exeat.status = Exeat.Status.APPROVED
        exeat.approved_by = self.hm.housemaster
        exeat.save()
        self.client.force_login(self.hm)

        response = self.client.get(f"/exeats/{exeat.pk}/")

        self.assertContains(response, "Guardian Consent")
        self.assertContains(response, "Guardian consented")
        self.assertContains(response, "does not approve or issue the pass")

    def test_the_exeat_page_keeps_consent_visible_after_school_rejection(self):
        exeat = self._answered(Exeat.GuardianDecision.APPROVED)
        exeat.status = Exeat.Status.REJECTED
        exeat.approved_by_user = self.admin
        exeat.approval_remarks = "School declined the request."
        exeat.save()
        self.client.force_login(self.hm)

        response = self.client.get(f"/exeats/{exeat.pk}/")

        self.assertContains(response, "Guardian consent")
        self.assertContains(response, "Guardian consented")

    def test_the_exeat_page_keeps_consent_visible_after_cancellation(self):
        exeat = self._answered(Exeat.GuardianDecision.APPROVED)
        cancel_exeat(exeat, actor=self.admin)
        self.client.force_login(self.hm)

        response = self.client.get(f"/exeats/{exeat.pk}/")

        self.assertContains(response, "Guardian consent")
        self.assertContains(response, "Guardian consented")

    def test_the_review_page_shows_the_guardians_answer(self):
        exeat = self._answered(Exeat.GuardianDecision.REJECTED)
        self.client.force_login(self.hm)

        response = self.client.get(reverse("core:exeat_review", args=[exeat.pk]))

        self.assertContains(response, "Guardian declined consent")

    def test_the_exeat_register_table_shows_guardian_consent_and_inline_reject_remarks(self):
        exeat = self._answered(Exeat.GuardianDecision.REJECTED)
        self.client.force_login(self.hm)

        response = self.client.get(reverse("core:exeat_list"))

        self.assertContains(response, "Guardian declined consent")
        self.assertContains(response, 'name="approval_remarks"')
        self.assertContains(response, "Confirm Reject")

        reject_response = self.client.post(
            reverse("core:exeat_action", args=[exeat.pk, "reject"]),
            {"approval_remarks": "Declined by guardian."},
            HTTP_REFERER=reverse("core:exeat_list"),
        )
        self.assertEqual(reject_response.status_code, 302)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.REJECTED)
        self.assertEqual(exeat.approval_remarks, "Declined by guardian.")


class GuardianDecisionBellTests(_AnsweredRequest, TestCase):
    """An alert nobody can see is not an alert."""

    def _bell(self, user):
        from core.context_processors import header_context

        request = RequestFactory().get("/")
        request.user = user
        return header_context(request)

    def test_the_staff_bell_shows_the_guardians_answer(self):
        exeat = self._answered(Exeat.GuardianDecision.REJECTED)

        titles = [item["title"] for item in self._bell(self.hm)["notifications"]]

        self.assertIn(f"Guardian declined consent — {exeat.exeat_number}", titles)

    def test_the_bell_badge_counts_the_guardians_answer(self):
        exeat = self._answered("")
        before = self._bell(self.hm)["notification_count"]

        record_guardian_decision(exeat, Exeat.GuardianDecision.APPROVED)

        self.assertEqual(self._bell(self.hm)["notification_count"], before + 1)

    def test_the_bell_alert_opens_the_pass_it_is_about(self):
        exeat = self._answered(Exeat.GuardianDecision.REJECTED)
        self.client.force_login(self.hm)

        response = self.client.get("/")

        self.assertContains(
            response,
            reverse("core:notification_read", args=[
                StaffNotification.objects.get(user=self.hm).pk
            ]),
        )
        alert = next(
            item
            for item in self._bell(self.hm)["notifications"]
            if item["title"].startswith("Guardian declined consent")
        )
        self.assertEqual(
            alert["url"], reverse("core:exeat_detail", args=[exeat.pk])
        )

    def test_notification_read_rejects_an_external_redirect_target(self):
        self._answered(Exeat.GuardianDecision.REJECTED)
        notification = StaffNotification.objects.get(user=self.hm)
        notification.url = "https://attacker.example/"
        notification.save(update_fields=["url"])
        self.client.force_login(self.hm)

        response = self.client.post(
            reverse("core:notification_read", args=[notification.pk])
        )

        self.assertRedirects(response, reverse("core:notifications"))

    def test_a_read_alert_leaves_the_staff_bell(self):
        exeat = self._answered(Exeat.GuardianDecision.REJECTED)
        before = self._bell(self.hm)["notification_count"]
        notification = StaffNotification.objects.get(user=self.hm)
        notification.read_at = timezone.now()
        notification.save(update_fields=["read_at"])
        from core.context_processors import invalidate_header_context_cache

        invalidate_header_context_cache(self.hm)

        context = self._bell(self.hm)

        self.assertNotIn(
            f"Guardian declined consent — {exeat.exeat_number}",
            [item["title"] for item in context["notifications"]],
        )
        self.assertLess(context["notification_count"], before)


class GuardianConsentPhase2WorkflowTests(_AnsweredRequest, TestCase):
    """Phase 2: Enforce category consent, audited decision update, reissuance, and reschedule."""

    def setUp(self):
        super().setUp()
        self.category, _ = ExeatCategory.objects.get_or_create(
            code="medical",
            defaults={
                "name": "Medical",
                "legacy_exeat_type": "Medical",
                "allows_restricted_override": True,
                "guardian_consent_required": True,
                "is_active": True,
            },
        )
        if not self.category.guardian_consent_required:
            self.category.guardian_consent_required = True
            self.category.save(update_fields=["guardian_consent_required"])
        # Approves the requests that self.hm makes (D37).
        self.senior = create_staff("senior", role=StaffRole.SENIOR_HOUSEMASTER)

    def _medical_sign_off(self, exeat):
        decide_exeat_confirmation(
            exeat,
            confirmation_type="medical",
            status=ExeatConfirmation.Status.CONFIRMED,
            actor=self.admin,
        )

    def test_category_guardian_consent_required_blocks_ordinary_single_approval(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            category=self.category,
            exeat_type=Exeat.ExeatType.MEDICAL,
            reason="Hospital checkup",
            destination="Hospital",
            expected_departure=now + timedelta(hours=2),
            expected_return=now + timedelta(hours=6),
            status=Exeat.Status.PENDING,
        )

        with self.assertRaises(ValueError) as ctx:
            approve_exeat(exeat, actor=self.hm)
        self.assertIn("Guardian consent is required", str(ctx.exception))

        # Through web action view
        self.client.force_login(self.hm)
        response = self.client.post(
            reverse("core:exeat_action", args=[exeat.pk, "approve"]),
            follow=True,
        )
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.PENDING)

    def test_category_guardian_consent_required_blocks_bulk_approval(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            category=self.category,
            exeat_type=Exeat.ExeatType.MEDICAL,
            reason="Hospital checkup",
            destination="Hospital",
            expected_departure=now + timedelta(hours=2),
            expected_return=now + timedelta(hours=6),
            status=Exeat.Status.PENDING,
        )
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("core:exeat_bulk_approve"),
            {"exeat_ids": [str(exeat.pk)]},
            follow=True,
        )
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.PENDING)
        messages_text = " ".join(str(m) for m in response.context["messages"])
        self.assertIn("require guardian consent before approval", messages_text)

    @override_settings(SMS_ENABLED=False, ALLOWED_HOSTS=["unity.example.gh", "testserver", "localhost"])
    def test_both_channels_disabled_unblocks_create_policy_and_approvals(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        WhatsAppConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        departure = (timezone.now() + timedelta(days=1)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        expected_return = departure.replace(hour=14)
        self.client.force_login(self.hm)

        create_response = self.client.post(
            "/exeats/new/",
            data={
                "student": str(self.student.pk),
                "category": str(self.category.pk),
                "exeat_type": Exeat.ExeatType.MEDICAL,
                "expected_departure": departure.strftime("%Y-%m-%dT%H:%M"),
                "expected_return": expected_return.strftime("%Y-%m-%dT%H:%M"),
                "destination": "Clinic",
                "reason": "Routine checkup",
            },
            HTTP_HOST="unity.example.gh",
            secure=True,
            follow=True,
        )
        self.assertEqual(create_response.status_code, 200)
        messages_text = " ".join(str(m) for m in create_response.context["messages"])
        self.assertNotIn("No online guardian consent link", messages_text)

        exeat = Exeat.objects.latest("created_at")
        self.assertEqual(exeat.guardian_decision_token_hash, "")
        policy = evaluate_exeat_policy(exeat)
        self.assertFalse(policy["missing_guardian_consent"])
        self.assertTrue(policy["guardian_consent_waived_channels_disabled"])

        detail_response = self.client.get(reverse("core:exeat_detail", args=[exeat.pk]))
        self.assertContains(detail_response, "ordinary approval is not blocked")
        self.assertNotContains(detail_response, "Issue Consent Link")

        self._medical_sign_off(exeat)
        self.client.force_login(self.senior)
        self.client.post(reverse("core:exeat_action", args=[exeat.pk, "approve"]))
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)

        # Create a second medical request and verify bulk approval also succeeds.
        second = Exeat.objects.create(
            student=create_student(
                "GD-401",
                full_name="Ama Mensah",
                house=self.house,
                guardian=self.guardian,
            ),
            academic_term=self.term,
            category=self.category,
            exeat_type=Exeat.ExeatType.MEDICAL,
            reason="Follow-up visit",
            destination="Clinic",
            expected_departure=departure,
            expected_return=expected_return,
            status=Exeat.Status.PENDING,
        )
        self._medical_sign_off(second)
        self.client.force_login(self.admin)
        self.client.post(
            reverse("core:exeat_bulk_approve"),
            {"exeat_ids": [str(second.pk)]},
        )
        second.refresh_from_db()
        self.assertEqual(second.status, Exeat.Status.APPROVED)

    @override_settings(SMS_ENABLED=False)
    def test_both_channels_disabled_still_blocks_when_guardian_rejected_by_phone(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        WhatsAppConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            category=self.category,
            exeat_type=Exeat.ExeatType.MEDICAL,
            reason="Hospital checkup",
            destination="Hospital",
            expected_departure=now + timedelta(hours=2),
            expected_return=now + timedelta(hours=6),
            status=Exeat.Status.PENDING,
        )
        record_guardian_phone_decision(
            exeat,
            Exeat.GuardianDecision.REJECTED,
            actor=self.hm,
            notes="Guardian asked to reschedule.",
        )

        with self.assertRaises(ValueError) as ctx:
            approve_exeat(exeat, actor=self.hm)
        self.assertIn("guardian rejection", str(ctx.exception).lower())

        self.client.force_login(self.hm)
        self.client.post(reverse("core:exeat_action", args=[exeat.pk, "approve"]))
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.PENDING)

    @override_settings(
        TENANCY_ENABLED=False,
        SMS_ENABLED=False,
        ALLOWED_HOSTS=["unity.example.gh", "testserver", "localhost"],
        WHATSAPP_ACCESS_TOKEN="test-token",
        WHATSAPP_PHONE_NUMBER_ID="123456789",
        WHATSAPP_APP_SECRET="test-app-secret",
        WHATSAPP_VERIFY_TOKEN="test-verify-token",
        WHATSAPP_GRAPH_API_VERSION="v21.0",
        WHATSAPP_TEMPLATE_LANGUAGE="en_US",
    )
    def test_whatsapp_only_with_opted_in_guardian_sends_consent_and_blocks_until_answered(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        WhatsAppConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        self.guardian.whatsapp_opt_in = True
        self.guardian.save(update_fields=["whatsapp_opt_in"])

        departure = (timezone.now() + timedelta(days=1)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        expected_return = departure.replace(hour=14)
        self.client.force_login(self.hm)

        create_response = self.client.post(
            "/exeats/new/",
            data={
                "student": str(self.student.pk),
                "category": str(self.category.pk),
                "exeat_type": Exeat.ExeatType.MEDICAL,
                "expected_departure": departure.strftime("%Y-%m-%dT%H:%M"),
                "expected_return": expected_return.strftime("%Y-%m-%dT%H:%M"),
                "destination": "Regional Hospital",
                "reason": "Specialist checkup",
            },
            HTTP_HOST="unity.example.gh",
            secure=True,
            follow=True,
        )
        self.assertEqual(create_response.status_code, 200)

        exeat = Exeat.objects.latest("created_at")
        self.assertTrue(exeat.guardian_decision_token_hash)
        self.assertFalse(SMSDelivery.objects.filter(exeat=exeat).exists())
        wa_delivery = WhatsAppDelivery.objects.get(
            exeat=exeat,
            event_type=WhatsAppDelivery.EventType.REQUESTED,
        )
        self.assertEqual(wa_delivery.template_name, "school_exeat_consent")
        self.assertEqual(len(wa_delivery.template_parameters), 6)
        consent_url = wa_delivery.template_parameters[5]
        self.assertIn("https://unity.example.gh/gd/", consent_url)

        policy = evaluate_exeat_policy(exeat)
        self.assertTrue(policy["missing_guardian_consent"])
        self.assertTrue(policy["online_consent_channel_available"])
        self.assertFalse(policy["guardian_consent_waived_channels_disabled"])

        with self.assertRaises(ValueError):
            approve_exeat(exeat, actor=self.hm)

        self.client.force_login(self.admin)
        self.client.post(
            reverse("core:exeat_bulk_approve"),
            {"exeat_ids": [str(exeat.pk)]},
        )
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.PENDING)

        self.client.force_login(self.hm)
        detail_response = self.client.get(reverse("core:exeat_detail", args=[exeat.pk]))
        self.assertContains(detail_response, "Consent link WhatsApp queued")
        self.assertContains(detail_response, "Resend Consent Link")

        reissue_response = self.client.post(
            reverse("core:exeat_reissue_guardian_link", args=[exeat.pk]),
            HTTP_HOST="unity.example.gh",
            secure=True,
            follow=True,
        )
        self.assertEqual(reissue_response.status_code, 200)
        self.assertContains(reissue_response, "queued via WhatsApp")
        self.assertEqual(
            WhatsAppDelivery.objects.filter(
                exeat=exeat,
                event_type=WhatsAppDelivery.EventType.REQUESTED,
                template_name="school_exeat_consent",
            ).count(),
            2,
        )

        latest_wa = WhatsAppDelivery.objects.filter(
            exeat=exeat,
            event_type=WhatsAppDelivery.EventType.REQUESTED,
            template_name="school_exeat_consent",
        ).latest("created_at")
        token_in_link = latest_wa.template_parameters[5].rstrip("/").split("/")[-1]
        consent_post = Client().post(
            f"/gd/{token_in_link}/",
            {"decision": Exeat.GuardianDecision.APPROVED},
        )
        self.assertEqual(consent_post.status_code, 200)
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, Exeat.GuardianDecision.APPROVED)

        self._medical_sign_off(exeat)
        approve_exeat(exeat, actor=self.senior)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)

    @override_settings(
        TENANCY_ENABLED=False,
        SMS_ENABLED=False,
        ALLOWED_HOSTS=["unity.example.gh", "testserver", "localhost"],
    )
    def test_whatsapp_enabled_without_guardian_opt_in_does_not_block_approval(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        WhatsAppConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        self.guardian.whatsapp_opt_in = False
        self.guardian.save(update_fields=["whatsapp_opt_in"])

        departure = (timezone.now() + timedelta(days=1)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        expected_return = departure.replace(hour=14)
        self.client.force_login(self.hm)
        response = self.client.post(
            "/exeats/new/",
            data={
                "student": str(self.student.pk),
                "category": str(self.category.pk),
                "exeat_type": Exeat.ExeatType.MEDICAL,
                "expected_departure": departure.strftime("%Y-%m-%dT%H:%M"),
                "expected_return": expected_return.strftime("%Y-%m-%dT%H:%M"),
                "destination": "Clinic",
                "reason": "Lab review",
            },
            HTTP_HOST="unity.example.gh",
            secure=True,
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        messages_text = " ".join(str(m) for m in response.context["messages"])
        self.assertNotIn("No online guardian consent link", messages_text)

        exeat = Exeat.objects.latest("created_at")
        self.assertEqual(exeat.guardian_decision_token_hash, "")
        self.assertFalse(WhatsAppDelivery.objects.filter(exeat=exeat).exists())
        policy = evaluate_exeat_policy(exeat)
        self.assertFalse(policy["missing_guardian_consent"])
        self.assertTrue(policy["guardian_consent_waived_channels_disabled"])

        self._medical_sign_off(exeat)
        approve_exeat(exeat, actor=self.senior)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)

    def test_category_guardian_consent_required_allows_emergency_override(self):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            category=self.category,
            exeat_type=Exeat.ExeatType.MEDICAL,
            reason="Acute pain referral",
            destination="Emergency Ward",
            expected_departure=now + timedelta(hours=1),
            expected_return=now + timedelta(hours=5),
            status=Exeat.Status.PENDING,
        )
        approved, review = approve_with_override(
            exeat, actor=self.admin, reason="Immediate acute treatment needed."
        )
        self.assertEqual(approved.status, Exeat.Status.APPROVED)
        self.assertTrue(approved.is_emergency_override)
        self.assertIsInstance(review, ExeatReview)

    def test_updating_existing_guardian_decision_restricted_to_admin_with_notes(self):
        exeat = self._answered(Exeat.GuardianDecision.APPROVED)

        # 1. Housemaster cannot update
        with self.assertRaises(GuardianDecisionError) as ctx:
            record_guardian_phone_decision(
                exeat,
                Exeat.GuardianDecision.REJECTED,
                actor=self.hm,
                notes="Mother revoked consent verbally.",
                allow_update=True,
            )
        self.assertIn(
            "Only an Administrator, Assistant Headmaster (Domestic), "
            "or Senior Housemaster",
            str(ctx.exception),
        )

        # 2. Admin cannot update without notes
        with self.assertRaises(GuardianDecisionError) as ctx:
            record_guardian_phone_decision(
                exeat,
                Exeat.GuardianDecision.REJECTED,
                actor=self.admin,
                notes="   ",
                allow_update=True,
            )
        self.assertIn("Provide call notes explaining why", str(ctx.exception))

        # 3. Admin updates with notes
        updated = record_guardian_phone_decision(
            exeat,
            Exeat.GuardianDecision.REJECTED,
            actor=self.admin,
            notes="Mother phoned back: travel plans cancelled.",
            allow_update=True,
        )
        self.assertEqual(updated.guardian_decision, Exeat.GuardianDecision.REJECTED)
        audit = AuditEvent.objects.filter(
            action=AuditEvent.Action.GUARDIAN_DECISION_RECORDED,
            target_id=str(exeat.pk),
        ).latest("created_at")
        self.assertTrue(audit.metadata.get("updated_existing"))
        self.assertEqual(audit.metadata.get("previous_decision"), Exeat.GuardianDecision.APPROVED)
        self.assertEqual(audit.before.get("decision"), Exeat.GuardianDecision.APPROVED)

    @override_settings(SMS_ENABLED=True, ALLOWED_HOSTS=["unity.example.gh", "testserver", "localhost"])
    def test_reissue_guardian_decision_link_queues_sms_with_unique_dedupe_key(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Shopping",
            destination="Town",
            expected_departure=now + timedelta(hours=3),
            expected_return=now + timedelta(hours=6),
            status=Exeat.Status.PENDING,
        )
        issue_decision_link(exeat, origin="http://testserver")
        initial_hash = exeat.guardian_decision_token_hash

        # Initial request SMS
        enqueue_exeat_event_sms(exeat, SMSDelivery.EventType.REQUESTED)
        initial_count = SMSDelivery.objects.filter(
            exeat=exeat, event_type=SMSDelivery.EventType.REQUESTED
        ).count()

        # Reissue link via web view
        self.client.force_login(self.hm)
        response = self.client.post(
            reverse("core:exeat_reissue_guardian_link", args=[exeat.pk]),
            HTTP_HOST="unity.example.gh",
            secure=True,
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        exeat.refresh_from_db()
        self.assertNotEqual(exeat.guardian_decision_token_hash, initial_hash)

        reissued_count = SMSDelivery.objects.filter(
            exeat=exeat, event_type=SMSDelivery.EventType.REQUESTED
        ).count()
        self.assertGreater(reissued_count, initial_count)

    @override_settings(SMS_ENABLED=True, ALLOWED_HOSTS=["unity.example.gh", "testserver", "localhost"])
    def test_reissue_guardian_decision_link_is_blocked_when_sms_is_paused(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Shopping",
            destination="Town",
            expected_departure=now + timedelta(hours=3),
            expected_return=now + timedelta(hours=6),
            status=Exeat.Status.PENDING,
        )
        issue_decision_link(exeat, origin="http://testserver")
        initial_hash = exeat.guardian_decision_token_hash

        self.client.force_login(self.hm)
        response = self.client.post(
            reverse("core:exeat_reissue_guardian_link", args=[exeat.pk]),
            HTTP_HOST="unity.example.gh",
            secure=True,
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision_token_hash, initial_hash)
        self.assertFalse(
            SMSDelivery.objects.filter(
                exeat=exeat,
                event_type=SMSDelivery.EventType.REQUESTED,
            ).exists()
        )
        self.assertContains(response, "SMS dispatch is disabled")

    def test_reschedule_pending_exeat_refreshes_token_expiry_and_logs_audit(self):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Family event",
            destination="Home",
            expected_departure=now + timedelta(hours=2),
            expected_return=now + timedelta(hours=6),
            status=Exeat.Status.PENDING,
        )
        issue_decision_link(exeat, origin="http://testserver")
        old_expiry = exeat.guardian_decision_expires_at

        new_departure = now + timedelta(hours=10)
        new_return = now + timedelta(hours=15)
        reschedule_exeat(
            exeat,
            new_departure=new_departure,
            new_return=new_return,
            reason="Bus schedule delayed",
            actor=self.hm,
        )
        exeat.refresh_from_db()
        self.assertGreater(exeat.guardian_decision_expires_at, old_expiry)
        audit = AuditEvent.objects.filter(
            action=AuditEvent.Action.EXEAT_RESCHEDULED, target_id=str(exeat.pk)
        ).latest("created_at")
        self.assertTrue(audit.metadata.get("guardian_link_expiry_refreshed"))

    def test_cancel_approved_pass_before_departure_allows_cancellation(self):
        exeat = self._answered(Exeat.GuardianDecision.APPROVED)
        approve_exeat(exeat, actor=self.hm)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)

        self.client.force_login(self.hm)
        response = self.client.post(
            reverse("core:exeat_action", args=[exeat.pk, "cancel"]),
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.CANCELLED)


class GuardianConsentPhase3WorkflowTests(_AnsweredRequest, TestCase):
    """Phase 3: SMS delivery transparency, fallback link delivery, and cancellation SMS."""

    @override_settings(SMS_ENABLED=True)
    def test_cancel_exeat_enqueues_cancelled_sms(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        exeat = self._answered(Exeat.GuardianDecision.APPROVED)
        approve_exeat(exeat, actor=self.hm)
        exeat.refresh_from_db()

        cancel_exeat(exeat, actor=self.hm)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.CANCELLED)

        deliveries = SMSDelivery.objects.filter(
            exeat=exeat,
            event_type=SMSDelivery.EventType.CANCELLED,
        )
        self.assertTrue(deliveries.exists())
        guardian_sms = deliveries.get(phone_number="+233200000222")
        self.assertIn("cancelled", guardian_sms.message)
        self.assertIn("remains on campus", guardian_sms.message)

    def test_detail_view_shows_honest_sms_failure_state(self):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Market",
            destination="Town",
            expected_departure=now + timedelta(hours=2),
            expected_return=now + timedelta(hours=6),
            status=Exeat.Status.PENDING,
        )
        issue_decision_link(exeat, origin="http://testserver")

        # Record a failed delivery
        SMSDelivery.objects.create(
            exeat=exeat,
            phone_number="+233200000222",
            event_type=SMSDelivery.EventType.REQUESTED,
            status=SMSDelivery.Status.FAILED,
            last_error="Provider network error 503",
            message="Test message",
            dedupe_key=f"requested:{exeat.pk}:+233200000222:test",
        )

        self.client.force_login(self.hm)
        response = self.client.get(reverse("core:exeat_detail", args=[exeat.pk]))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Primary SMS to +233200000222 failed", content)
        self.assertIn("Provider network error", content)
        self.assertNotIn("Decision link sent to", content)

    def test_detail_view_shows_secondary_guardian_fallback_trace(self):
        now = timezone.now()
        secondary = Guardian.objects.create(
            full_name="Secondary Parent",
            phone_number="+233200000888",
        )
        self.student.secondary_guardian = secondary
        self.student.save(update_fields=["secondary_guardian"])

        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Doctor",
            destination="Clinic",
            expected_departure=now + timedelta(hours=2),
            expected_return=now + timedelta(hours=6),
            status=Exeat.Status.PENDING,
        )
        issue_decision_link(exeat, origin="http://testserver")

        primary_failed = SMSDelivery.objects.create(
            exeat=exeat,
            phone_number="+233200000222",
            event_type=SMSDelivery.EventType.REQUESTED,
            status=SMSDelivery.Status.FAILED,
            last_error="Unreachable",
            message="Primary msg",
            dedupe_key=f"requested:{exeat.pk}:+233200000222:fail",
        )
        SMSDelivery.objects.create(
            exeat=exeat,
            fallback_for=primary_failed,
            phone_number="+233200000888",
            event_type=SMSDelivery.EventType.REQUESTED,
            status=SMSDelivery.Status.QUEUED,
            message="Secondary fallback msg",
            dedupe_key=f"fallback:{primary_failed.pk}",
        )

        self.client.force_login(self.hm)
        response = self.client.get(reverse("core:exeat_detail", args=[exeat.pk]))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Secondary guardian fallback (+233200000888)", content)

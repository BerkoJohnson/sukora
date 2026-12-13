"""The pending-approvals hub must render for every role that may approve exeats.

Regression under test: ``get_exeat_queue_stats`` passed a ``Q`` object into
``student__house_id__in`` for administrator and senior-housemaster accounts,
which PostgreSQL rejects, so the hub 500ed for exactly the accounts that run it.
"""

from html.parser import HTMLParser
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AcademicTerm,
    AcademicYear,
    Dormitory,
    Exeat,
    ExeatCategory,
    ExeatConfirmation,
    ExeatMovement,
    House,
    HouseMaster,
    Programme,
    SMSDelivery,
    StaffRole,
    Student,
    get_user_profile,
)
from core.services.exeat_workflow import (
    MAX_BULK_APPROVALS,
    approve_exeat,
    cancel_exeat,
)

User = get_user_model()


class FormNestingParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.form_depth = 0
        self.nested_form = False

    def handle_starttag(self, tag, attrs):
        if tag == "form":
            self.nested_form |= self.form_depth > 0
            self.form_depth += 1

    def handle_endtag(self, tag):
        if tag == "form" and self.form_depth:
            self.form_depth -= 1


class ApprovalsHubFixture:
    def setUp(self):
        self.year = AcademicYear.objects.create(
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=300),
            is_current=True,
        )
        self.term = AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=90),
            is_current=True,
        )
        self.house = House.objects.create(name="Volta House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Volta Block A",
            gender=Dormitory.GenderBlock.MALE,
            capacity=60,
        )
        self.programme = Programme.objects.create(name="General Arts", code="GA")
        self.student = self.make_student(
            "SHS-2026-HUB-1",
            "Kwabena Osei",
            Student.Gender.MALE,
            self.house,
            self.dormitory,
        )
        self.exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=timezone.now() + timezone.timedelta(hours=1),
            expected_return=timezone.now() + timezone.timedelta(hours=4),
            destination="Town",
            reason="Weekend leave",
            status=Exeat.Status.PENDING,
        )

    def make_student(self, admission_no, full_name, gender, house, dormitory):
        return Student.objects.create(
            admission_no=admission_no,
            index_number=f"IDX-{admission_no}",
            full_name=full_name,
            gender=gender,
            date_of_birth=timezone.now().date() - timezone.timedelta(days=365 * 16),
            programme=self.programme,
            residency=Student.ResidencyStatus.BOARDING,
            house=house,
            dormitory=dormitory,
        )

    def log_in(self, username, role, house=None):
        user = User.objects.create_user(username=username, password="password123")
        profile = get_user_profile(user)
        profile.role = role
        profile.save(update_fields=["role"])
        if house is not None:
            HouseMaster.objects.create(
                user=user,
                full_name=f"Mr {username}",
                staff_id=f"HM-{username}",
                phone_number="0244000001",
                house=house,
            )
        self.client.force_login(user)
        return user


class ApprovalsHubApproverRoleTests(ApprovalsHubFixture, TestCase):
    def test_malformed_house_filter_returns_bad_request(self):
        self.log_in("hub_bad_house_filter", StaffRole.ADMIN)

        response = self.client.get(
            "/exeats/pending-approvals/",
            {"house": "not-a-uuid"},
        )

        self.assertEqual(response.status_code, 400)

    def test_get_does_not_create_confirmation_rows_and_queue_is_paginated(self):
        category, _ = ExeatCategory.objects.update_or_create(
            code="town",
            defaults={
                "name": "Town",
                "legacy_exeat_type": Exeat.ExeatType.TOWN,
                "required_confirmation_roles": ["medical"],
            },
        )
        self.exeat.category = category
        self.exeat.save(update_fields=["category"])
        self.log_in("hub_read_only_admin", StaffRole.ADMIN)

        response = self.client.get("/exeats/pending-approvals/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(ExeatConfirmation.objects.count(), 0)
        self.assertEqual(response.context["exeats_page"].paginator.per_page, 25)

    def test_approval_hub_renders_no_nested_forms(self):
        self.log_in("hub_form_admin", StaffRole.ADMIN)

        response = self.client.get("/exeats/pending-approvals/")

        parser = FormNestingParser()
        parser.feed(response.content.decode())
        self.assertFalse(parser.nested_form)
        self.assertEqual(parser.form_depth, 0)

    def test_admin_sees_the_pending_pass_in_the_approvals_hub(self):
        self.log_in("hub_admin", StaffRole.ADMIN)

        response = self.client.get("/exeats/pending-approvals/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.exeat.exeat_number)
        self.assertContains(
            response,
            'id="bulk-approve-submit" type="submit" disabled',
        )

    def test_senior_housemaster_sees_the_pending_pass_in_the_approvals_hub(self):
        self.log_in("hub_senior", StaffRole.SENIOR_HOUSEMASTER)

        response = self.client.get("/exeats/pending-approvals/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.exeat.exeat_number)

    def test_superuser_sees_the_pending_pass_in_the_approvals_hub(self):
        user = User.objects.create_superuser(
            username="hub_root", email="hub-root@example.com", password="password123"
        )
        self.client.force_login(user)

        response = self.client.get("/exeats/pending-approvals/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.exeat.exeat_number)

    def test_approvals_hub_shows_its_empty_state(self):
        self.exeat.delete()
        self.log_in("hub_empty_state_admin", StaffRole.ADMIN)

        response = self.client.get("/exeats/pending-approvals/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Desk is clear")


@override_settings(EXEAT_ALLOWED_START_HOUR=0, EXEAT_ALLOWED_END_HOUR=24)
class ApprovalsHubOverdueScopingTests(ApprovalsHubFixture, TestCase):
    """The overdue-returns card keeps school-wide authority, house masters see their own."""

    def setUp(self):
        super().setUp()
        self.other_house = House.objects.create(name="Anany House")
        other_dormitory = Dormitory.objects.create(
            house=self.other_house,
            name="Anany Block B",
            gender=Dormitory.GenderBlock.FEMALE,
            capacity=60,
        )
        approver = HouseMaster.objects.create(
            full_name="Mr Approver",
            staff_id="HM-HUB-APPROVER",
            phone_number="0244000009",
            house=self.other_house,
        )
        overdue = Exeat.objects.create(
            student=self.make_student(
                "SHS-2026-HUB-2",
                "Ama Serwaa",
                Student.Gender.FEMALE,
                self.other_house,
                other_dormitory,
            ),
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=timezone.now() - timezone.timedelta(hours=6),
            expected_return=timezone.now() - timezone.timedelta(hours=2),
            destination="Town",
            reason="Market run",
            status=Exeat.Status.APPROVED,
            approved_by=approver,
        )
        ExeatMovement.objects.create(
            exeat=overdue,
            actual_departure=timezone.now() - timezone.timedelta(hours=6),
        )

    def test_housemaster_overdue_count_excludes_other_houses(self):
        self.log_in("hub_hm", StaffRole.HOUSEMASTER, house=self.house)

        response = self.client.get("/exeats/pending-approvals/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["stats"]["overdue_returns"], 0)

    def test_admin_overdue_count_covers_every_house(self):
        self.log_in("hub_admin_2", StaffRole.ADMIN)

        response = self.client.get("/exeats/pending-approvals/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["stats"]["overdue_returns"], 1)


class ExeatBulkApproveTests(ApprovalsHubFixture, TestCase):
    def test_bulk_approval_rejects_more_than_the_shared_batch_limit(self):
        self.log_in(
            "bulk_limit_approver",
            StaffRole.HOUSEMASTER,
            house=self.house,
        )

        response = self.client.post(
            reverse("core:exeat_bulk_approve"),
            {"exeat_ids": [str(self.exeat.pk)] * (MAX_BULK_APPROVALS + 1)},
        )

        self.assertRedirects(response, reverse("core:exeat_approvals"))
        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.status, Exeat.Status.PENDING)
        self.assertFalse(ExeatMovement.objects.filter(exeat=self.exeat).exists())
        self.assertEqual(
            [str(message) for message in get_messages(response.wsgi_request)],
            [
                f"Approve no more than {MAX_BULK_APPROVALS} requests at a time."
            ],
        )

    def test_unknown_quick_action_is_reported_without_changing_the_pass(self):
        self.log_in(
            "unknown_action_approver",
            StaffRole.HOUSEMASTER,
            house=self.house,
        )

        response = self.client.post(
            reverse(
                "core:exeat_action",
                args=[self.exeat.pk, "unknown"],
            )
        )

        self.assertRedirects(response, reverse("core:dashboard"))
        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.status, Exeat.Status.PENDING)
        self.assertEqual(
            [str(message) for message in get_messages(response.wsgi_request)],
            ["Unknown exeat action."],
        )

    @patch("core.services.exeat_workflow.enqueue_exeat_event_sms")
    def test_bulk_approval_records_approver_and_creates_gate_movement(self, enqueue_sms):
        user = self.log_in("bulk_approver", StaffRole.HOUSEMASTER, house=self.house)

        response = self.client.post(
            reverse("core:exeat_bulk_approve"),
            {"exeat_ids": [str(self.exeat.pk)]},
        )

        self.assertRedirects(response, reverse("core:exeat_approvals"))
        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.status, Exeat.Status.APPROVED)
        self.assertEqual(self.exeat.approved_by.user, user)
        self.assertEqual(self.exeat.approved_by_user, user)
        self.assertTrue(ExeatMovement.objects.filter(exeat=self.exeat).exists())
        enqueue_sms.assert_called_once_with(
            self.exeat,
            SMSDelivery.EventType.APPROVED,
        )

    @patch("core.services.exeat_workflow.enqueue_exeat_event_sms")
    def test_review_form_uses_atomic_transition(self, enqueue_sms):
        user = self.log_in("review_approver", StaffRole.HOUSEMASTER, house=self.house)

        response = self.client.post(
            reverse("core:exeat_review", args=[self.exeat.pk]),
            {
                "status": Exeat.Status.APPROVED,
                "approved_by": str(user.housemaster.pk),
                "approval_remarks": "Return by 18:00.",
            },
        )

        self.assertRedirects(
            response,
            reverse("core:exeat_detail", args=[self.exeat.pk]),
        )
        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.status, Exeat.Status.APPROVED)
        self.assertEqual(self.exeat.approved_by_user, user)
        self.assertTrue(ExeatMovement.objects.filter(exeat=self.exeat).exists())
        enqueue_sms.assert_called_once_with(
            self.exeat,
            SMSDelivery.EventType.APPROVED,
        )

    @patch("core.services.exeat_workflow.enqueue_exeat_event_sms")
    def test_quick_approval_uses_atomic_transition(self, enqueue_sms):
        user = self.log_in("quick_approver", StaffRole.HOUSEMASTER, house=self.house)

        response = self.client.post(
            reverse("core:exeat_action", args=[self.exeat.pk, "approve"])
        )

        self.assertRedirects(response, reverse("core:dashboard"))
        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.status, Exeat.Status.APPROVED)
        self.assertEqual(self.exeat.approved_by_user, user)
        self.assertTrue(ExeatMovement.objects.filter(exeat=self.exeat).exists())
        enqueue_sms.assert_called_once_with(
            self.exeat,
            SMSDelivery.EventType.APPROVED,
        )

    @patch(
        "core.services.exeat_workflow.enqueue_exeat_event_sms",
        side_effect=RuntimeError("SMS outbox unavailable"),
    )
    def test_approval_rolls_back_pass_and_movement_if_sms_enqueue_fails(
        self, _enqueue_sms
    ):
        user = self.log_in("atomic_approver", StaffRole.HOUSEMASTER, house=self.house)

        with self.assertRaisesMessage(RuntimeError, "SMS outbox unavailable"):
            approve_exeat(self.exeat, actor=user)

        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.status, Exeat.Status.PENDING)
        self.assertFalse(ExeatMovement.objects.filter(exeat=self.exeat).exists())

    def test_bulk_approval_skips_emergency_requests(self):
        self.exeat.exeat_type = Exeat.ExeatType.EMERGENCY
        self.exeat.save(update_fields=["exeat_type"])
        self.log_in("bulk_emergency_approver", StaffRole.HOUSEMASTER, house=self.house)

        response = self.client.post(
            reverse("core:exeat_bulk_approve"),
            {"exeat_ids": [str(self.exeat.pk)]},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.status, Exeat.Status.PENDING)
        self.assertContains(response, "emergency request(s) were skipped")

    def test_bulk_approval_respects_guardian_rejection(self):
        self.exeat.guardian_decision = Exeat.GuardianDecision.REJECTED
        self.exeat.save(update_fields=["guardian_decision"])
        self.log_in(
            "bulk_guardian_rejection",
            StaffRole.HOUSEMASTER,
            house=self.house,
        )

        response = self.client.post(
            reverse("core:exeat_bulk_approve"),
            {"exeat_ids": [str(self.exeat.pk)]},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.status, Exeat.Status.PENDING)
        self.assertContains(response, "guardian rejected them")

    @override_settings(EXEAT_ALLOWED_START_HOUR=5, EXEAT_ALLOWED_END_HOUR=18)
    def test_bulk_approval_skips_legacy_night_scheduled_request(self):
        from core.services.exeat_times import exeat_timezone

        tomorrow = timezone.localtime(
            timezone.now(), exeat_timezone()
        ) + timezone.timedelta(days=1)
        departure = tomorrow.replace(hour=4, minute=0, second=0, microsecond=0)
        expected_return = departure.replace(hour=17)
        Exeat.objects.filter(pk=self.exeat.pk).update(
            expected_departure=departure,
            expected_return=expected_return,
        )
        self.log_in(
            "bulk_night_window_approver",
            StaffRole.HOUSEMASTER,
            house=self.house,
        )

        response = self.client.post(
            reverse("core:exeat_bulk_approve"),
            {"exeat_ids": [str(self.exeat.pk)]},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.status, Exeat.Status.PENDING)
        self.assertContains(response, "fall outside the 05:00-18:00 exeat hours window")


class ExeatApprovalAttributionTests(ApprovalsHubFixture, TestCase):
    def test_housemaster_name_match_does_not_authorize_an_unlinked_account(self):
        user = User.objects.create_user(
            username="Unlinked Housemaster",
            email="unlinked-housemaster@example.com",
            password="test-password",
        )
        profile = get_user_profile(user)
        profile.role = StaffRole.HOUSEMASTER
        profile.save(update_fields=["role"])
        HouseMaster.objects.create(
            full_name=user.username,
            staff_id="UNLINKED-HM",
            phone_number="0244000006",
            house=self.house,
        )

        with self.assertRaisesMessage(ValueError, "not authorized"):
            approve_exeat(self.exeat, actor=user)

        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.status, Exeat.Status.PENDING)

    def test_cancelled_pass_shows_the_staff_decision_actor(self):
        user = self.log_in("cancelling_admin", StaffRole.ADMIN)

        cancel_exeat(self.exeat, actor=user)

        response = self.client.get(reverse("core:exeat_detail", args=[self.exeat.pk]))

        self.assertContains(response, "Cancelled by")
        self.assertContains(response, "cancelling_admin")

    def test_user_only_approver_is_shown_in_approval_status(self):
        user = self.log_in("medical_authorizer", StaffRole.ADMIN)
        self.exeat.status = Exeat.Status.APPROVED
        self.exeat.approved_by_user = user
        self.exeat.save()

        response = self.client.get(reverse("core:exeat_detail", args=[self.exeat.pk]))

        self.assertContains(response, "Signed off by")
        self.assertContains(response, "medical_authorizer")

    def test_approved_by_user_fallback_survives_deleting_both_authorizer_records(self):
        user = self.log_in("snapshot_admin", StaffRole.ADMIN)
        housemaster = HouseMaster.objects.create(
            full_name="Mr Snapshot Approver",
            staff_id="HM-SNAPSHOT-APPROVER",
            phone_number="0244000002",
            house=self.house,
        )
        self.exeat.status = Exeat.Status.APPROVED
        self.exeat.approved_by = housemaster
        self.exeat.approved_by_user = user
        self.exeat.save()

        response = self.client.get(reverse("core:exeat_detail", args=[self.exeat.pk]))

        self.assertContains(response, "Signed off by")
        self.assertContains(response, "Mr Snapshot Approver")
        housemaster.delete()
        user.delete()
        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.approver_display, "Mr Snapshot Approver")

    def test_rejected_pass_shows_decision_actor_not_housemaster_signatory(self):
        user = self.log_in("rejecting_admin", StaffRole.ADMIN)
        self.exeat.status = Exeat.Status.REJECTED
        self.exeat.approved_by = HouseMaster.objects.create(
            full_name="Mr Not The Approver",
            staff_id="HM-NOT-APPROVER",
            phone_number="0244000003",
            house=self.house,
        )
        self.exeat.approved_by_user = user
        self.exeat.approval_remarks = "Insufficient notice."
        self.exeat.save()

        response = self.client.get(reverse("core:exeat_detail", args=[self.exeat.pk]))

        self.exeat.refresh_from_db()
        self.assertIsNone(self.exeat.approved_by_id)
        self.assertContains(response, "Rejected by")
        self.assertContains(response, "rejecting_admin")
        self.assertNotContains(response, "Signed off by")

    def test_model_rejects_ordinary_approval_after_guardian_rejection(self):
        self.exeat.guardian_decision = Exeat.GuardianDecision.REJECTED
        self.exeat.save(update_fields=["guardian_decision"])
        self.exeat.status = Exeat.Status.APPROVED
        self.exeat.approved_by = HouseMaster.objects.create(
            full_name="Mr Guardian Check",
            staff_id="HM-GUARDIAN-CHECK",
            phone_number="0244000004",
            house=self.house,
        )

        with self.assertRaises(ValidationError):
            self.exeat.save()

    def test_database_rejects_approval_after_guardian_rejection(self):
        self.exeat.guardian_decision = Exeat.GuardianDecision.REJECTED
        self.exeat.save(update_fields=["guardian_decision"])

        with self.assertRaises(IntegrityError), transaction.atomic():
            Exeat.objects.filter(pk=self.exeat.pk).update(status=Exeat.Status.APPROVED)

    def test_override_can_approve_after_guardian_rejection(self):
        self.exeat.guardian_decision = Exeat.GuardianDecision.REJECTED
        self.exeat.save(update_fields=["guardian_decision"])
        self.exeat.status = Exeat.Status.APPROVED
        self.exeat.approved_by = HouseMaster.objects.create(
            full_name="Mr Override Approver",
            staff_id="HM-OVERRIDE-APPROVER",
            phone_number="0244000005",
            house=self.house,
        )
        self.exeat.is_emergency_override = True
        self.exeat.save()

        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.status, Exeat.Status.APPROVED)
        self.assertTrue(self.exeat.is_emergency_override)
        self.assertEqual(self.exeat.guardian_decision, Exeat.GuardianDecision.REJECTED)

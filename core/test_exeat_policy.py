from datetime import date, datetime, timedelta

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import (
    create_house,
    create_school,
    create_staff,
    create_student,
)
from core.models import (
    AcademicPeriod,
    AcademicTerm,
    AuditEvent,
    ClassGroup,
    Dormitory,
    Exeat,
    ExeatCategory,
    ExeatConfirmation,
    ExeatReview,
    House,
    Programme,
    SMSConfiguration,
    StaffRole,
    Student,
    WhatsAppConfiguration,
)
from core.services.exeat_policy import active_periods, evaluate_exeat_policy
from core.services.exeat_workflow import (
    approve_exeat,
    approve_with_override,
    decide_exeat_confirmation,
)
from core.testing import create_active_calendar


class ExeatAcademicPeriodPolicyTests(TestCase):
    def setUp(self):
        self.year, self.term = create_active_calendar(
            start_date=date(2026, 9, 18),
            end_date=date(2026, 12, 15),
        )
        self.house = House.objects.create(name="Policy Test House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Policy Test Dorm",
            gender=Dormitory.GenderBlock.MALE,
        )
        programme = Programme.objects.create(name="Policy Test Programme")
        self.student = Student.objects.create(
            admission_no="POLICY-001",
            index_number="POLICY-IDX-001",
            full_name="Policy Test Student",
            gender=Student.Gender.MALE,
            programme=programme,
            house=self.house,
            dormitory=self.dormitory,
        )
        self.category, _ = ExeatCategory.objects.get_or_create(
            code="medical",
            defaults={
                "name": "Medical",
                "legacy_exeat_type": "Medical",
                "allows_restricted_override": True,
                "required_confirmation_roles": ["medical"],
                "maximum_duration_hours": 72,
                "guardian_consent_required": True,
                "is_active": True,
            },
        )
        AcademicPeriod.objects.create(
            academic_year=self.year,
            academic_term=self.term,
            name="Term 1",
            period_type=AcademicPeriod.PeriodType.TERM,
            start_date=self.term.start_date,
            end_date=self.term.end_date,
        )
        self.exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            category=self.category,
            exeat_type=Exeat.ExeatType.MEDICAL,
            reason="Medical appointment",
            destination="Regional Hospital",
            expected_departure=timezone.make_aware(datetime(2026, 11, 8, 5)),
            expected_return=timezone.make_aware(datetime(2026, 11, 9, 17)),
            status=Exeat.Status.PENDING,
        )

    def test_regular_term_does_not_require_a_restricted_period_exception(self):
        policy = evaluate_exeat_policy(self.exeat)

        self.assertEqual(policy["status"], "allowed")
        self.assertTrue(policy["allowed"])
        self.assertEqual(policy["conflicts"], [])

    def test_explicit_restricted_period_still_requires_an_exception(self):
        AcademicPeriod.objects.create(
            academic_year=self.year,
            academic_term=self.term,
            name="Final examinations",
            period_type=AcademicPeriod.PeriodType.EXAMINATION,
            start_date=date(2026, 11, 8),
            end_date=date(2026, 11, 9),
        )

        policy = evaluate_exeat_policy(self.exeat)

        self.assertEqual(policy["status"], "exception_required")
        self.assertFalse(policy["allowed"])
        self.assertEqual(
            [period["name"] for period in policy["conflicts"]],
            ["Final examinations"],
        )
        self.assertEqual(policy["missing_confirmations"], ["medical"])

    def test_only_periods_for_this_request_count(self):
        other_term = AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_2,
            start_date=date(2027, 1, 5),
            end_date=date(2027, 4, 5),
        )
        first, last = date(2026, 11, 8), date(2026, 11, 9)

        def period(name, start, end, **changes):
            values = {"academic_term": self.term, "applies_to_level": "ALL"}
            AcademicPeriod.objects.create(
                academic_year=self.year,
                name=name,
                period_type=AcademicPeriod.PeriodType.EXAMINATION,
                start_date=start,
                end_date=end,
                **{**values, **changes},
            )

        period("Ends on departure day", date(2026, 11, 1), first)
        period("Starts on return day", last, date(2026, 11, 20))
        period("Whole year", first, last, academic_term=None)
        period("Day before", date(2026, 11, 1), date(2026, 11, 7))
        period("Day after", date(2026, 11, 10), date(2026, 11, 20))
        period("Other level", first, last, applies_to_level="SHS3")
        period("Switched off", first, last, is_active=False)
        AcademicPeriod.objects.bulk_create(
            [
                AcademicPeriod(
                    academic_year=self.year,
                    academic_term=other_term,
                    name="Other term",
                    period_type=AcademicPeriod.PeriodType.EXAMINATION,
                    start_date=first,
                    end_date=last,
                )
            ]
        )

        policy = evaluate_exeat_policy(self.exeat)
        self.assertEqual(
            [conflict["name"] for conflict in policy["conflicts"]],
            ["Ends on departure day", "Whole year", "Starts on return day"],
        )
        periods = active_periods()
        self.assertEqual(evaluate_exeat_policy(self.exeat, periods=periods), policy)
        self.exeat.academic_term_id = str(self.term.pk)
        self.assertEqual(evaluate_exeat_policy(self.exeat, periods=periods), policy)


@override_settings(EXEAT_ALLOWED_START_HOUR=0, EXEAT_ALLOWED_END_HOUR=24)
class ExeatSignOffTests(TestCase):
    """Approval waits for the sign-offs a category lists, at any time of term."""

    CONFIRMED = ExeatConfirmation.Status.CONFIRMED
    DECLINED = ExeatConfirmation.Status.DECLINED

    def setUp(self):
        cache.clear()
        create_school()
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        WhatsAppConfiguration.objects.update_or_create(
            pk=1, defaults={"enabled": False}
        )
        self.house = create_house("Sign-off House")
        self.class_group = ClassGroup.objects.create(name="Sign-off 1A")
        self.student = create_student(
            "SIGN-001",
            full_name="Sign Off Student",
            house=self.house,
            class_group=self.class_group,
        )
        self.hm = create_staff(
            "sign-hm", role=StaffRole.HOUSEMASTER, house=self.house
        )
        self.senior = create_staff("sign-senior", role=StaffRole.SENIOR_HOUSEMASTER)
        self.medic = create_staff("sign-medic", role=StaffRole.MEDICAL)
        self.teacher = create_staff("sign-teacher", role=StaffRole.TEACHER)
        self.other_teacher = create_staff("sign-other", role=StaffRole.TEACHER)
        self.form_master = create_staff("sign-form", role=StaffRole.FORM_MASTER)
        self.class_group.form_master = self.teacher.profile
        self.class_group.save(update_fields=["form_master"])

    def _request(self, code="medical", **overrides):
        now = timezone.now()
        fields = {
            "student": self.student,
            "category": ExeatCategory.objects.get(code=code),
            "exeat_type": (
                Exeat.ExeatType.MEDICAL if code == "medical" else Exeat.ExeatType.TOWN
            ),
            "reason": "Appointment",
            "destination": "Town",
            "expected_departure": now + timedelta(hours=1),
            "expected_return": now + timedelta(hours=4),
        }
        fields.update(overrides)
        return Exeat.objects.create(**fields)

    def _sign(self, exeat, actor, status=CONFIRMED, kind="medical"):
        return decide_exeat_confirmation(
            exeat, confirmation_type=kind, status=status, actor=actor
        )

    def _post_sign_off(self, user, exeat, kind="medical", status="confirmed"):
        self.client.force_login(user)
        return self.client.post(
            reverse("core:exeat_confirmation", args=[exeat.pk]),
            {"confirmation_type": kind, "status": status},
        )

    def test_medical_pass_waits_for_the_medical_sign_off(self):
        exeat = self._request()
        for actor in (self.hm, self.senior):
            with self.subTest(actor=actor.username), self.assertRaisesMessage(
                ValueError, "Sign-off needed before approval: Medical."
            ):
                approve_exeat(exeat, actor=actor)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.PENDING)

        self._sign(exeat, self.senior)
        approved, _created = approve_exeat(exeat, actor=self.hm)
        self.assertEqual(approved.status, Exeat.Status.APPROVED)

    def test_medical_leads_approval_records_the_medical_sign_off(self):
        exeat = self._request()

        approved, _created = approve_exeat(exeat, actor=self.medic)

        self.assertEqual(approved.status, Exeat.Status.APPROVED)
        self.assertEqual(approved.policy_evaluation["missing_confirmations"], [])
        sign_off = exeat.confirmations.get()
        self.assertEqual(sign_off.status, self.CONFIRMED)
        self.assertEqual(sign_off.confirmed_by, self.medic)
        self.assertTrue(
            AuditEvent.objects.filter(
                target_type="ExeatConfirmation", target_id=sign_off.pk
            ).exists()
        )

    def test_medical_leads_approval_keeps_an_earlier_sign_off(self):
        exeat = self._request()
        self._sign(exeat, self.senior)

        approve_exeat(exeat, actor=self.medic)

        self.assertEqual(exeat.confirmations.get().confirmed_by, self.senior)

    def test_medical_leads_approval_does_not_give_the_teacher_sign_off(self):
        category = ExeatCategory.objects.get(code="medical")
        category.required_confirmation_roles = ["medical", "teacher"]
        category.save(update_fields=["required_confirmation_roles"])
        exeat = self._request()

        with self.assertRaisesMessage(
            ValueError, "Sign-off needed before approval: Teacher."
        ):
            approve_exeat(exeat, actor=self.medic)
        self.assertFalse(exeat.confirmations.filter(status=self.CONFIRMED).exists())

    def test_declined_sign_off_blocks_everyone_until_it_is_changed(self):
        exeat = self._request()
        self._sign(exeat, self.senior, status=self.DECLINED)
        for actor in (self.hm, self.medic, self.senior):
            with self.subTest(actor=actor.username), self.assertRaisesMessage(
                ValueError, "Medical (declined)"
            ):
                approve_exeat(exeat, actor=actor)

        self._sign(exeat, self.medic)
        approve_exeat(exeat, actor=self.hm)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)

    def test_change_of_sign_off_is_audited_with_the_previous_answer(self):
        exeat = self._request()
        self._sign(exeat, self.senior, status=self.DECLINED)
        sign_off, _policy = self._sign(exeat, self.medic)

        answers = {
            (event.before["status"], event.after["status"])
            for event in AuditEvent.objects.filter(target_id=sign_off.pk)
        }
        self.assertEqual(
            answers, {("pending", "declined"), ("declined", "confirmed")}
        )

    def test_sign_off_cannot_change_once_the_pass_is_decided(self):
        exeat = self._request()
        approve_exeat(exeat, actor=self.medic)

        with self.assertRaisesMessage(ValueError, "while the request is pending"):
            self._sign(exeat, self.senior, status=self.DECLINED)
        self.assertEqual(exeat.confirmations.get().status, self.CONFIRMED)

    def test_teacher_sign_off_is_limited_to_the_students_class(self):
        exeat = self._request("academic_activity")
        with self.assertRaisesMessage(ValueError, "Teacher"):
            approve_exeat(exeat, actor=self.hm)
        for actor in (self.other_teacher, self.form_master, self.medic, self.hm):
            with self.subTest(actor=actor.username), self.assertRaises(ValueError):
                self._sign(exeat, actor, kind="teacher")

        self._sign(exeat, self.teacher, kind="teacher")
        approve_exeat(exeat, actor=self.hm)

    def test_category_without_sign_offs_is_unchanged(self):
        exeat = self._request("town")

        approved, _created = approve_exeat(exeat, actor=self.hm)

        self.assertEqual(approved.status, Exeat.Status.APPROVED)
        self.assertFalse(exeat.confirmations.exists())

    def test_override_works_without_a_sign_off_and_is_reviewed(self):
        exeat = self._request()

        approved, _review = approve_with_override(
            exeat, actor=self.senior, reason="Ambulance is waiting"
        )

        self.assertEqual(approved.status, Exeat.Status.APPROVED)
        self.assertTrue(ExeatReview.objects.filter(exeat=exeat).exists())
        self.assertFalse(exeat.confirmations.filter(status=self.CONFIRMED).exists())

    def test_web_sign_off_buttons_show_only_to_staff_who_may_use_them(self):
        exeat = self._request()
        url = reverse("core:exeat_detail", args=[exeat.pk])
        action = reverse("core:exeat_confirmation", args=[exeat.pk])
        for user, allowed in (
            (self.medic, True),
            (self.senior, True),
            (self.hm, False),
        ):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.get(url)
                self.assertContains(response, "Medical confirmation")
                self.assertEqual(action in response.content.decode(), allowed)

        self._post_sign_off(self.medic, exeat)
        self.assertEqual(exeat.confirmations.get().confirmed_by, self.medic)
        approve_exeat(exeat, actor=self.hm)
        self.assertNotContains(self.client.get(url), action)

    def test_web_form_master_can_sign_off_for_their_class(self):
        self.class_group.form_master = self.form_master.profile
        self.class_group.save(update_fields=["form_master"])
        exeat = self._request("academic_activity")

        self._post_sign_off(self.form_master, exeat, kind="teacher")

        self.assertEqual(exeat.confirmations.get().confirmed_by, self.form_master)

    def test_web_approval_explains_the_missing_sign_off(self):
        exeat = self._request()
        self.client.force_login(self.hm)
        hub = reverse("core:exeat_approvals")
        needed = "Sign-off needed before approval: Medical"

        self.assertContains(self.client.get(hub), needed)
        response = self.client.post(
            reverse("core:exeat_action", args=[exeat.pk, "approve"]), follow=True
        )
        self.assertContains(response, needed)
        response = self.client.post(
            reverse("core:exeat_bulk_approve"),
            {"exeat_ids": [str(exeat.pk)]},
            follow=True,
        )
        self.assertContains(
            response, "1 request(s) need a medical or teacher sign-off"
        )
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.PENDING)

        self.client.force_login(self.medic)
        response = self.client.get(hub)
        self.assertNotContains(response, needed)
        self.assertContains(response, "Your approval will record the medical sign-off")
        self.client.post(
            reverse("core:exeat_bulk_approve"), {"exeat_ids": [str(exeat.pk)]}
        )
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)

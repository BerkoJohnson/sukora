"""Tests for O-008 / D11 campus-scoped access control across helpers, Web, and API."""
from __future__ import annotations

import io
import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from core.api.tests.factories import (
    auth,
    create_guardian,
    create_school,
    create_staff,
    create_student,
    login,
    token_from,
)
from core.api.views import timetable as timetable_api
from core.forms import ClassGroupForm, HouseForm
from core.models import (
    AcademicTerm,
    AcademicYear,
    AdmissionApplication,
    AssessmentReminder,
    Campus,
    ClassGroup,
    Department,
    DisciplinaryCode,
    DisciplinaryRecord,
    Dormitory,
    DormitoryCapacityException,
    DormitoryRoom,
    Exeat,
    ExeatCategory,
    ExeatMovement,
    ExeatReview,
    FormMasterAssignment,
    GateVisitorLog,
    GroupSMSCampaign,
    House,
    ParallelSubjectGroup,
    Period,
    Programme,
    RollCallCorrection,
    RollCallEntry,
    RollCallSession,
    Schedule,
    ScheduledReportEmail,
    SickBayVisit,
    SMSConfiguration,
    StaffNotification,
    StaffRole,
    Student,
    Subject,
    TeacherAttendance,
    TeacherClassification,
    TeacherIncidentReport,
    TimeSlot,
    TimeTable,
    TimetableGenerationReport,
    UserProfile,
    WhatsAppConfiguration,
    WhatsAppConversation,
    get_exeat_queue_stats,
)
from core.permissions import (
    can_access_campus,
    campus_filter_q,
    filter_queryset_by_campus,
    filter_queryset_by_house,
    filter_queryset_by_roll_call_dormitory,
    get_campus_scope,
)
from core.services.group_sms import (
    create_group_sms_campaign,
    decide_group_sms_campaign,
    send_emergency_sms_campaign,
)
from core.services.reports import get_boarding_demographics, get_boarding_kpi_pack
from core.services.teacher_conduct import (
    _notify_pending,
    _review_queryset,
    teacher_incidents_for_user,
)
from core.services.teacher_lookup import teacher_students
from core.services.timetable import configure_yearly_bell_schedule
from core.services.whatsapp import enqueue_group_campaign_whatsapp

User = get_user_model()

def _png_bytes():
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(buffer, "PNG")
    return buffer.getvalue()


_TINY_PNG = _png_bytes()


def issue_token(user):
    return token_from(login(Client(), user.username))


class CampusScopeBaseTestCase(TestCase):
    """Shared two-campus school fixture."""

    @classmethod
    def setUpTestData(cls):
        cache.clear()
        cls.school = create_school()
        cls.year = AcademicYear.objects.get(is_current=True)
        cls.term = AcademicTerm.objects.filter(is_current=True).first()
        cls.programme = Programme.objects.create(name="General Science", code="GSCI")
        cls.guardian = create_guardian()
        cls.category, _ = ExeatCategory.objects.get_or_create(
            code="medical",
            defaults={
                "name": "Medical Leave",
                "legacy_exeat_type": Exeat.ExeatType.MEDICAL,
                "guardian_consent_required": False,
                "is_active": True,
            },
        )

        cls.campus_a = Campus.objects.create(name="North Campus", code="NORTH", is_main=True)
        cls.campus_b = Campus.objects.create(name="South Campus", code="SOUTH", is_main=False)

        cls.house_a = House.objects.create(name="North House", campus=cls.campus_a)
        cls.house_b = House.objects.create(name="South House", campus=cls.campus_b)
        cls.dorm_a = Dormitory.objects.create(
            house=cls.house_a,
            name="North Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=40,
        )
        cls.dorm_b = Dormitory.objects.create(
            house=cls.house_b,
            name="South Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=40,
        )
        cls.room_a = DormitoryRoom.objects.create(dormitory=cls.dorm_a, name="N1", capacity=4)
        cls.room_b = DormitoryRoom.objects.create(dormitory=cls.dorm_b, name="S1", capacity=4)
        cls.class_a = ClassGroup.objects.create(
            name="1GSCI1",
            programme=cls.programme,
            school_level="SHS",
            grade_number=1,
            stream="1",
            campus=cls.campus_a,
        )
        cls.class_b = ClassGroup.objects.create(
            name="1GSCI2",
            programme=cls.programme,
            school_level="SHS",
            grade_number=1,
            stream="2",
            campus=cls.campus_b,
        )

        cls.student_a = create_student(
            "CMP-A-001",
            full_name="Ama Campus North",
            house=cls.house_a,
            dormitory=cls.dorm_a,
            room=cls.room_a,
            class_group=cls.class_a,
            programme=cls.programme,
            guardian=cls.guardian,
            photo=SimpleUploadedFile("a.png", _TINY_PNG, content_type="image/png"),
        )
        cls.student_a.campus = cls.campus_a
        cls.student_a.save(update_fields=["campus"])

        cls.student_b = create_student(
            "CMP-B-001",
            full_name="Kofi Campus South",
            house=cls.house_b,
            dormitory=cls.dorm_b,
            room=cls.room_b,
            class_group=cls.class_b,
            programme=cls.programme,
            guardian=cls.guardian,
            photo=SimpleUploadedFile("b.png", _TINY_PNG, content_type="image/png"),
        )
        cls.student_b.campus = cls.campus_b
        cls.student_b.save(update_fields=["campus"])

        # Legacy student with campus=None but house linked to Campus A.
        cls.student_a_legacy = create_student(
            "CMP-A-LEG",
            full_name="Yaa Legacy North",
            house=cls.house_a,
            dormitory=cls.dorm_a,
            room=cls.room_a,
            class_group=cls.class_a,
            programme=cls.programme,
            guardian=cls.guardian,
        )

        # Untagged day student (no campus, no house) — must NOT leak to campus-scoped staff.
        cls.student_untagged = create_student(
            "CMP-UNTAG",
            full_name="Kojo Untagged",
            residency=Student.ResidencyStatus.DAY,
            programme=cls.programme,
            guardian=cls.guardian,
        )

        cls.admin = create_staff("cmp_admin", role=StaffRole.ADMIN)
        cls.admin.profile.campus = cls.campus_a
        cls.admin.profile.save(update_fields=["campus"])

        cls.superuser = User.objects.create_superuser("cmp_super", "s@test.local", "StrongPassw0rd!2026")
        super_profile, _ = UserProfile.objects.get_or_create(user=cls.superuser)
        super_profile.role = StaffRole.HOUSEMASTER
        super_profile.campus = cls.campus_a
        super_profile.save(update_fields=["role", "campus"])

        cls.domestic_unassigned = create_staff("cmp_dom_all", role=StaffRole.DOMESTIC_HEAD)
        cls.senior_a = create_staff("cmp_senior_a", role=StaffRole.SENIOR_HOUSEMASTER, senior=True)
        cls.senior_a.profile.campus = cls.campus_a
        cls.senior_a.profile.save(update_fields=["campus"])

        cls.hm_a = create_staff("cmp_hm_a", role=StaffRole.HOUSEMASTER, house=cls.house_a)
        cls.hm_a.profile.campus = cls.campus_a
        cls.hm_a.profile.save(update_fields=["campus"])

        cls.medical_a = create_staff("cmp_med_a", role=StaffRole.MEDICAL)
        cls.medical_a.profile.campus = cls.campus_a
        cls.medical_a.profile.save(update_fields=["campus"])

        cls.gate_a = create_staff("cmp_gate_a", role=StaffRole.GATE_OFFICER)
        cls.gate_a.profile.campus = cls.campus_a
        cls.gate_a.profile.save(update_fields=["campus"])

        cls.gate_b = create_staff("cmp_gate_b", role=StaffRole.GATE_OFFICER)
        cls.gate_b.profile.campus = cls.campus_b
        cls.gate_b.profile.save(update_fields=["campus"])

        now = timezone.now()
        cls.exeat_a = Exeat.objects.create(
            student=cls.student_a,
            academic_term=cls.term,
            category=cls.category,
            exeat_type=Exeat.ExeatType.MEDICAL,
            destination="North Clinic",
            reason="Checkup",
            expected_departure=now + timedelta(hours=2),
            expected_return=now + timedelta(hours=6),
            status=Exeat.Status.PENDING,
            created_by=cls.hm_a,
        )
        cls.exeat_b = Exeat.objects.create(
            student=cls.student_b,
            academic_term=cls.term,
            category=cls.category,
            exeat_type=Exeat.ExeatType.MEDICAL,
            destination="South Clinic",
            reason="Checkup",
            expected_departure=now + timedelta(hours=2),
            expected_return=now + timedelta(hours=6),
            status=Exeat.Status.PENDING,
            created_by=cls.admin,
        )
        # Approval and roll-call completion have their own workflows; set the
        # end state directly because only campus visibility matters here.
        Exeat.objects.filter(pk__in=[cls.exeat_a.pk, cls.exeat_b.pk]).update(
            status=Exeat.Status.APPROVED
        )
        cls.exeat_a.refresh_from_db()
        cls.exeat_b.refresh_from_db()
        cls.visit_a = SickBayVisit.objects.create(
            student=cls.student_a,
            checked_in_by=cls.medical_a,
            notes="Rest",
        )
        cls.visit_b = SickBayVisit.objects.create(
            student=cls.student_b,
            checked_in_by=cls.admin,
            notes="Rest",
        )
        cls.conduct_a = DisciplinaryRecord.objects.create(
            student=cls.student_a,
            academic_term=cls.term,
            offense="Late prep North",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Warning",
        )
        cls.conduct_b = DisciplinaryRecord.objects.create(
            student=cls.student_b,
            academic_term=cls.term,
            offense="Late prep South",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Warning",
        )
        cls.session_a = RollCallSession.objects.create(
            house=cls.house_a,
            dormitory=cls.dorm_a,
            gender=Dormitory.GenderBlock.MALE,
            academic_term=cls.term,
            date=timezone.localdate(),
            session_type=RollCallSession.SessionType.EVENING,
        )
        cls.session_b = RollCallSession.objects.create(
            house=cls.house_b,
            dormitory=cls.dorm_b,
            gender=Dormitory.GenderBlock.MALE,
            academic_term=cls.term,
            date=timezone.localdate(),
            session_type=RollCallSession.SessionType.EVENING,
        )
        cls.entry_a = RollCallEntry.objects.create(
            session=cls.session_a,
            student=cls.student_a,
            status=RollCallEntry.Status.PRESENT,
        )
        cls.entry_b = RollCallEntry.objects.create(
            session=cls.session_b,
            student=cls.student_b,
            status=RollCallEntry.Status.PRESENT,
        )
        RollCallSession.objects.update(status=RollCallSession.Status.COMPLETED)
        for record in (cls.session_a, cls.session_b, cls.entry_a, cls.entry_b):
            record.refresh_from_db()
        cls.correction_a = RollCallCorrection.objects.create(
            entry=cls.entry_a,
            previous_status=RollCallEntry.Status.PRESENT,
            requested_status=RollCallEntry.Status.ABSENT,
            reason="Correction North",
            evidence="Check",
            requested_by=cls.hm_a,
        )
        cls.correction_b = RollCallCorrection.objects.create(
            entry=cls.entry_b,
            previous_status=RollCallEntry.Status.PRESENT,
            requested_status=RollCallEntry.Status.ABSENT,
            reason="Correction South",
            evidence="Check",
            requested_by=cls.admin,
        )
        cls.visitor_student_a = GateVisitorLog.objects.create(
            student=cls.student_a,
            visitor_name="Parent North",
            visitor_phone="+233200000101",
            purpose="Visit A",
            logged_by=cls.gate_a,
        )
        cls.visitor_student_b = GateVisitorLog.objects.create(
            student=cls.student_b,
            visitor_name="Parent South",
            visitor_phone="+233200000102",
            purpose="Visit B",
            logged_by=cls.gate_b,
        )
        cls.visitor_unlinked_a = GateVisitorLog.objects.create(
            student=None,
            visitor_name="Vendor North",
            visitor_phone="+233200000103",
            purpose="Delivery A",
            logged_by=cls.gate_a,
        )
        cls.visitor_unlinked_b = GateVisitorLog.objects.create(
            student=None,
            visitor_name="Vendor South",
            visitor_phone="+233200000104",
            purpose="Delivery B",
            logged_by=cls.gate_b,
        )
        cls.app_a = AdmissionApplication.objects.create(
            applicant_full_name="Applicant North",
            applicant_gender=Student.Gender.FEMALE,
            programme=cls.programme,
            academic_year=cls.year,
            campus=cls.campus_a,
            guardian_full_name="G1",
            guardian_phone_number="+233240000111",
        )
        cls.app_b = AdmissionApplication.objects.create(
            applicant_full_name="Applicant South",
            applicant_gender=Student.Gender.FEMALE,
            programme=cls.programme,
            academic_year=cls.year,
            campus=cls.campus_b,
            guardian_full_name="G2",
            guardian_phone_number="+233240000112",
        )


class CampusScopeHelperTests(CampusScopeBaseTestCase):
    def test_admin_superuser_and_unassigned_staff_have_all_campus_scope(self):
        self.assertIsNone(get_campus_scope(self.admin))
        self.assertIsNone(get_campus_scope(self.superuser))
        self.assertIsNone(get_campus_scope(self.domestic_unassigned))

    def test_assigned_non_admin_stays_scoped_even_when_campus_is_inactive(self):
        self.assertEqual(get_campus_scope(self.senior_a), self.campus_a)
        Campus.objects.filter(pk=self.campus_a.pk).update(is_active=False)
        self.senior_a.profile.refresh_from_db()
        if hasattr(self.senior_a, "_cached_user_profile"):
            delattr(self.senior_a, "_cached_user_profile")
        self.senior_a._state.fields_cache.pop("profile", None)
        try:
            self.assertEqual(get_campus_scope(self.senior_a).pk, self.campus_a.pk)
        finally:
            Campus.objects.filter(pk=self.campus_a.pk).update(is_active=True)

    def test_campus_filter_includes_legacy_house_fallback_and_excludes_other_and_untagged(self):
        qs = Student.objects.filter(
            campus_filter_q(
                self.campus_a,
                "campus_id",
                fallback_campus_lookups=("house__campus_id",),
            )
        )
        pks = set(qs.values_list("pk", flat=True))
        self.assertIn(self.student_a.pk, pks)
        self.assertIn(self.student_a_legacy.pk, pks)
        self.assertNotIn(self.student_b.pk, pks)
        self.assertNotIn(self.student_untagged.pk, pks)

    def test_can_access_campus_helper(self):
        self.assertTrue(can_access_campus(self.senior_a, self.campus_a.pk))
        self.assertTrue(
            can_access_campus(self.senior_a, None, fallback_campus_id=self.campus_a.pk)
        )
        self.assertFalse(can_access_campus(self.senior_a, self.campus_b.pk))
        self.assertFalse(can_access_campus(self.senior_a, None, fallback_campus_id=None))
        self.assertTrue(can_access_campus(self.admin, self.campus_b.pk))

    def test_dormitory_and_house_filtering_with_explicit_lookup(self):
        houses = filter_queryset_by_house(self.senior_a, House.objects.all(), "pk")
        self.assertEqual(list(houses.values_list("pk", flat=True)), [self.house_a.pk])
        dorms = filter_queryset_by_house(
            self.senior_a,
            Dormitory.objects.all(),
            "house_id",
            campus_lookup="house__campus_id",
        )
        self.assertEqual(list(dorms.values_list("pk", flat=True)), [self.dorm_a.pk])

    def test_roll_call_dormitory_choices_are_campus_scoped(self):
        dorms = filter_queryset_by_roll_call_dormitory(
            self.senior_a, Dormitory.objects.all(), "pk"
        )
        self.assertEqual(list(dorms), [self.dorm_a])


class CampusScopedWebViewTests(CampusScopeBaseTestCase):
    def test_senior_housemaster_web_views_exclude_other_campus(self):
        self.client.force_login(self.senior_a)

        houses_resp = self.client.get(reverse("core:house_list"))
        self.assertEqual(houses_resp.status_code, 200)
        self.assertContains(houses_resp, "North House")
        self.assertNotContains(houses_resp, "South House")

        search_resp = self.client.get(reverse("core:student_search"), {"q": "Campus"})
        self.assertEqual(search_resp.status_code, 200)
        self.assertContains(search_resp, "Ama Campus North")
        self.assertNotContains(search_resp, "Kofi Campus South")

        cross_photo = self.client.get(
            reverse("core:student_photo", args=[self.student_b.pk])
        )
        self.assertEqual(cross_photo.status_code, 404)

        own_photo = self.client.get(
            reverse("core:student_photo", args=[self.student_a.pk])
        )
        self.assertEqual(own_photo.status_code, 200)

        global_resp = self.client.get(reverse("core:global_search"), {"q": "House"})
        self.assertEqual(global_resp.status_code, 200)
        self.assertContains(global_resp, "North House")
        self.assertNotContains(global_resp, "South House")

        students_resp = self.client.get(reverse("core:global_search"), {"q": "Campus"})
        self.assertContains(students_resp, "Ama Campus North")
        self.assertNotContains(students_resp, "Kofi Campus South")

    def test_medical_web_sick_bay_is_campus_scoped(self):
        self.client.force_login(self.medical_a)

        list_resp = self.client.get(reverse("core:sick_bay_visits"))
        self.assertEqual(list_resp.status_code, 200)
        self.assertContains(list_resp, "Ama Campus North")
        self.assertNotContains(list_resp, "Kofi Campus South")

        cross_checkout = self.client.post(
            reverse("core:sick_bay_visit_checkout", args=[self.visit_b.pk])
        )
        self.assertEqual(cross_checkout.status_code, 404)

    def test_gate_officer_visitor_log_enforces_campus_and_unlinked_ownership(self):
        self.client.force_login(self.gate_a)

        resp = self.client.get(reverse("core:gate_visitors"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Parent North")
        self.assertContains(resp, "Vendor North")
        self.assertNotContains(resp, "Parent South")
        self.assertNotContains(resp, "Vendor South")

        cross_checkout = self.client.post(
            reverse("core:gate_visitor_checkout", args=[self.visitor_student_b.pk])
        )
        self.assertEqual(cross_checkout.status_code, 404)

        cross_unlinked = self.client.post(
            reverse("core:gate_visitor_checkout", args=[self.visitor_unlinked_b.pk])
        )
        self.assertEqual(cross_unlinked.status_code, 404)

    def test_unassigned_domestic_head_retains_all_campus_visibility(self):
        self.client.force_login(self.domestic_unassigned)
        resp = self.client.get(reverse("core:house_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "North House")
        self.assertContains(resp, "South House")


class CampusScopedPageLeakTests(CampusScopeBaseTestCase):
    """Pages that once showed another campus's records to scoped staff."""

    OTHER_CAMPUS = ("Kofi Campus South", "CMP-B-001", "South House", "South Block")

    def setUp(self):
        cache.clear()

    def _assert_pages_hide_other_campus(self, user, pages):
        self.client.force_login(user)
        for name, args, params in pages:
            with self.subTest(page=name, user=user.username):
                response = self.client.get(reverse(f"core:{name}", args=args), params)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                for text in self.OTHER_CAMPUS:
                    self.assertNotIn(text, html)

    def test_senior_housemaster_pages(self):
        self._assert_pages_hide_other_campus(
            self.senior_a,
            (
                ("dashboard", (), {}),
                ("student_registry", (), {}),
                ("house_student_roster", (), {}),
                ("house_roster", (self.house_a.pk,), {}),
                ("house_auto_placement", (self.house_a.pk,), {}),
                ("house_student_assignment", (self.student_a.pk,), {}),
                ("student_edit", (self.student_a.pk,), {}),
                ("exeat_list", (), {}),
                ("conduct_list", (), {}),
                ("roll_call_sessions", (), {}),
                ("roll_call_corrections", (), {}),
                ("roll_call_staff_assignments", (), {}),
                ("roll_call_print_sheet", (), {}),
                ("global_search", (), {"q": "Campus"}),
            ),
        )

    def test_domestic_head_pages(self):
        domestic_a = create_staff("cmp_dom_a", role=StaffRole.DOMESTIC_HEAD)
        domestic_a.profile.campus = self.campus_a
        domestic_a.profile.save(update_fields=["campus"])
        self._assert_pages_hide_other_campus(
            domestic_a,
            (
                ("domestic_head_dashboard", (), {}),
                ("exeat_review_queue", (), {}),
                ("dormitory_capacity_exceptions", (), {}),
            ),
        )

    def test_demographics_report_receives_the_campus(self):
        domestic_a = create_staff("cmp_dom_demo", role=StaffRole.DOMESTIC_HEAD)
        domestic_a.profile.campus = self.campus_a
        domestic_a.profile.save(update_fields=["campus"])
        self.client.force_login(domestic_a)
        with patch(
            "core.services.reports.get_boarding_demographics",
            wraps=get_boarding_demographics,
        ) as get_report:
            response = self.client.get(reverse("core:boarding_demographics"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(get_report.call_args.kwargs["campus_id"], self.campus_a.pk)

    def test_gate_and_medical_pages(self):
        self._assert_pages_hide_other_campus(
            self.gate_a,
            (
                ("gate_dashboard", (), {}),
                ("gate_security", (), {}),
                ("gate_find_student", (), {"q": "Campus"}),
                ("gate_print_sheet", (), {}),
                ("gate_verify_pass", (), {"q": self.exeat_b.exeat_number}),
                ("gate_verify_pass", (), {"q": str(self.student_b.public_token)}),
                ("global_search", (), {"q": "Campus"}),
            ),
        )
        self._assert_pages_hide_other_campus(
            self.medical_a, (("global_search", (), {"q": "Campus"}),)
        )

    def test_own_campus_stays_visible(self):
        self.client.force_login(self.gate_a)
        self.assertContains(
            self.client.get(reverse("core:gate_dashboard")), "Ama Campus North"
        )
        self.assertContains(
            self.client.get(
                reverse("core:gate_verify_pass"), {"q": self.exeat_a.exeat_number}
            ),
            "Ama Campus North",
        )
        self.client.force_login(self.senior_a)
        registry = self.client.get(reverse("core:student_registry"))
        self.assertContains(registry, "Ama Campus North")
        self.assertContains(registry, "Yaa Legacy North")

    def test_other_campus_record_urls_are_not_found(self):
        self.client.force_login(self.senior_a)
        for name, record in (
            ("house_roster", self.house_b),
            ("house_auto_placement", self.house_b),
            ("house_student_assignment", self.student_b),
            ("roll_call_correction_review", self.correction_b),
        ):
            with self.subTest(page=name):
                response = self.client.get(reverse(f"core:{name}", args=[record.pk]))
                self.assertEqual(response.status_code, 404)
        options = self.client.get(
            reverse("core:student_registration_options"),
            {"type": "dormitories", "house_id": str(self.house_b.pk)},
        )
        self.assertEqual(options.status_code, 404)

    def test_sidebar_cache_is_not_shared_across_campuses(self):
        # An all-campus user fills the shared sidebar cache first.
        self.client.force_login(self.domestic_unassigned)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertContains(self.client.get(reverse("core:house_list")), "South House")
        self.client.force_login(self.senior_a)
        self.assertNotContains(
            self.client.get(reverse("core:house_list")), "South House"
        )


class CampusScopedActionTests(CampusScopeBaseTestCase):
    def test_gate_officer_cannot_log_another_campus_departure(self):
        Exeat.objects.filter(pk=self.exeat_b.pk).update(
            expected_departure=timezone.now()
        )
        self.client.force_login(self.gate_a)
        response = self.client.post(
            reverse("core:gate_terminal_action", args=[self.exeat_b.pk, "departure"])
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(
            ExeatMovement.objects.filter(
                exeat=self.exeat_b, actual_departure__isnull=False
            ).exists()
        )

    def test_medical_staff_can_check_out_own_campus_patient(self):
        self.client.force_login(self.medical_a)
        response = self.client.post(
            reverse("core:sick_bay_visit_checkout", args=[self.visit_a.pk])
        )
        self.assertRedirects(response, reverse("core:sick_bay_visits"))
        self.visit_a.refresh_from_db()
        self.assertIsNotNone(self.visit_a.checked_out_at)

    def test_visitor_checkout_api_works_within_campus_only(self):
        token = issue_token(self.gate_a)
        own = self.client.post(
            f"/api/v1/gate/visitors/{self.visitor_student_a.pk}/checkout/",
            **auth(token),
        )
        self.assertEqual(own.status_code, 200, own.content)
        other = self.client.post(
            f"/api/v1/gate/visitors/{self.visitor_student_b.pk}/checkout/",
            **auth(token),
        )
        self.assertEqual(other.status_code, 404)

    def test_visitor_bulk_checkout_api_leaves_other_campus_signed_in(self):
        response = self.client.post(
            "/api/v1/gate/visitors/bulk-checkout/",
            data="{}",
            content_type="application/json",
            **auth(issue_token(self.gate_a)),
        )
        self.assertEqual(response.status_code, 200, response.content)
        signed_in = set(
            GateVisitorLog.objects.filter(checked_out_at__isnull=True).values_list(
                "pk", flat=True
            )
        )
        self.assertEqual(
            signed_in, {self.visitor_student_b.pk, self.visitor_unlinked_b.pk}
        )

    def test_scheduled_report_is_limited_to_the_subscriber_campus(self):
        from core.services.scheduled_reports import _deliver_report

        self.senior_a.email = "senior-a@example.test"
        self.senior_a.save(update_fields=["email"])
        subscription = ScheduledReportEmail.objects.create(
            user=self.senior_a,
            report_type=ScheduledReportEmail.ReportType.HOUSING,
            frequency=ScheduledReportEmail.Frequency.DAILY,
            send_at=timezone.localtime().time(),
            next_run_at=timezone.now(),
        )
        with patch(
            "core.services.scheduled_reports.get_detailed_report",
            side_effect=RuntimeError("stop after the query"),
        ) as get_report:
            with self.assertRaisesMessage(RuntimeError, "stop after the query"):
                _deliver_report(subscription)
        self.assertEqual(get_report.call_args.kwargs["campus_id"], self.campus_a.pk)


class CampusAssignmentFormTests(CampusScopeBaseTestCase):
    """Editing a record must never silently change its campus."""

    def _post_staff(self, user, **extra):
        self.client.force_login(self.admin)
        return self.client.post(
            reverse("core:configuration_entity_update", args=["staff", user.pk]),
            {
                "username": user.username,
                "first_name": "Gate",
                "last_name": "Officer",
                "phone_number": "+233240000999",
                "role": StaffRole.GATE_OFFICER,
                "is_active": "on",
                **extra,
            },
        )

    def _campus_of(self, user):
        return UserProfile.objects.get(user=user).campus_id

    def test_staff_edit_without_campus_field_keeps_it(self):
        self._post_staff(self.gate_a)
        profile = UserProfile.objects.get(user=self.gate_a)
        self.assertEqual(profile.phone_number, "+233240000999")
        self.assertEqual(profile.campus_id, self.campus_a.pk)

    def test_staff_edit_can_change_and_clear_campus(self):
        self._post_staff(self.gate_a, campus=str(self.campus_b.pk))
        self.assertEqual(self._campus_of(self.gate_a), self.campus_b.pk)
        self._post_staff(self.gate_a, campus="")
        self.assertIsNone(self._campus_of(self.gate_a))

    def test_staff_edit_keeps_a_deactivated_campus(self):
        Campus.objects.filter(pk=self.campus_a.pk).update(is_active=False)
        self._post_staff(self.gate_a, campus=str(self.campus_a.pk))
        profile = UserProfile.objects.get(user=self.gate_a)
        self.assertEqual(profile.phone_number, "+233240000999")
        self.assertEqual(profile.campus_id, self.campus_a.pk)

    def test_staff_editor_offers_campus(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("core:configuration"))
        self.assertContains(response, 'id="staff-field-campus"')
        self.assertContains(response, f'data-campus="{self.campus_a.pk}"')

    def test_model_forms_keep_deactivated_and_omitted_campus(self):
        Campus.objects.filter(pk=self.campus_a.pk).update(is_active=False)
        house = House.objects.get(pk=self.house_a.pk)
        data = {"name": house.name, "display_order": 0, "motto": ""}
        for extra in ({"campus": self.campus_a.pk}, {}):
            with self.subTest(submitted=extra):
                form = HouseForm({**data, **extra}, instance=house)
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.save().campus_id, self.campus_a.pk)
        self.assertFalse(HouseForm({**data, "name": "New", "campus": self.campus_a.pk}).is_valid())

        # The curriculum page edits classes without sending a campus.
        class_form = ClassGroupForm(
            {"form_level": "1", "programme": self.programme.pk, "division": "3"},
            instance=ClassGroup.objects.get(pk=self.class_a.pk),
        )
        self.assertTrue(class_form.is_valid(), class_form.errors)
        self.assertEqual(class_form.save().campus_id, self.campus_a.pk)

    def test_student_edit_offers_and_keeps_campus(self):
        self.client.force_login(self.admin)
        url = reverse("core:student_edit", args=[self.student_a.pk])
        page = self.client.get(url)
        self.assertContains(page, 'name="campus"')
        data = {
            field.html_name: field.value()
            for field in page.context["form"]
            if field.name not in ("campus", "photo")
            and field.value() not in (None, False, "")
        }
        self.assertRedirects(
            self.client.post(url, data), reverse("core:student_registry")
        )
        self.student_a.refresh_from_db()
        self.assertEqual(self.student_a.campus_id, self.campus_a.pk)


class CampusScopedAPITests(CampusScopeBaseTestCase):
    def setUp(self):
        cache.clear()
        self.senior_a_token = issue_token(self.senior_a)
        self.admin_token = issue_token(self.admin)
        self.medical_a_token = issue_token(self.medical_a)
        self.gate_a_token = issue_token(self.gate_a)

    def test_capabilities_and_dashboard_expose_campus_scope(self):
        caps_a = self.client.get("/api/v1/meta/capabilities/", **auth(self.senior_a_token))
        self.assertEqual(caps_a.status_code, 200)
        self.assertEqual(caps_a.json()["data"]["capabilities"]["campus_id"], str(self.campus_a.pk))
        self.assertEqual(caps_a.json()["data"]["capabilities"]["campus_name"], "North Campus")

        caps_admin = self.client.get("/api/v1/meta/capabilities/", **auth(self.admin_token))
        self.assertEqual(caps_admin.status_code, 200)
        self.assertIsNone(caps_admin.json()["data"]["capabilities"]["campus_id"])

        dash = self.client.get("/api/v1/dashboard/", **auth(self.senior_a_token))
        self.assertEqual(dash.status_code, 200)
        self.assertFalse(dash.json()["data"]["scope"]["school_wide"])
        self.assertEqual(dash.json()["data"]["scope"]["campus"]["id"], str(self.campus_a.pk))

    def test_reference_students_exeats_housing_roll_call_search_and_reports(self):
        ref = self.client.get("/api/v1/reference/", **auth(self.senior_a_token))
        self.assertEqual(ref.status_code, 200)
        data = ref.json()["data"]
        self.assertEqual([c["id"] for c in data["campuses"]], [str(self.campus_a.pk)])
        self.assertEqual([h["id"] for h in data["houses"]], [str(self.house_a.pk)])
        self.assertEqual([cg["id"] for cg in data["class_groups"]], [str(self.class_a.pk)])

        students = self.client.get("/api/v1/students/", **auth(self.senior_a_token))
        self.assertEqual(students.status_code, 200)
        ids = {row["id"] for row in students.json()["data"]}
        self.assertIn(str(self.student_a.pk), ids)
        self.assertIn(str(self.student_a_legacy.pk), ids)
        self.assertNotIn(str(self.student_b.pk), ids)
        self.assertNotIn(str(self.student_untagged.pk), ids)

        cross_student = self.client.get(
            f"/api/v1/students/{self.student_b.pk}/", **auth(self.senior_a_token)
        )
        self.assertEqual(cross_student.status_code, 404)

        cross_exeat = self.client.get(
            f"/api/v1/exeats/{self.exeat_b.pk}/", **auth(self.senior_a_token)
        )
        self.assertEqual(cross_exeat.status_code, 404)

        cross_house = self.client.get(
            f"/api/v1/housing/houses/{self.house_b.pk}/placement-plan/",
            **auth(self.senior_a_token),
        )
        self.assertIn(cross_house.status_code, (404, 405))

        roll_sessions = self.client.get(
            "/api/v1/roll-call/sessions/", **auth(self.senior_a_token)
        )
        self.assertEqual(roll_sessions.status_code, 200)
        session_ids = {row["id"] for row in roll_sessions.json()["data"]}
        self.assertIn(str(self.session_a.pk), session_ids)
        self.assertNotIn(str(self.session_b.pk), session_ids)

        corrections = self.client.get(
            "/api/v1/roll-call/corrections/", **auth(self.senior_a_token)
        )
        self.assertEqual(corrections.status_code, 200)
        corr_ids = {row["id"] for row in corrections.json()["data"]}
        self.assertIn(str(self.correction_a.pk), corr_ids)
        self.assertNotIn(str(self.correction_b.pk), corr_ids)

        search = self.client.get("/api/v1/search/?q=House", **auth(self.senior_a_token))
        self.assertEqual(search.status_code, 200)
        self.assertEqual([h["id"] for h in search.json()["data"]["houses"]], [str(self.house_a.pk)])
        self.assertEqual([d["id"] for d in search.json()["data"]["dormitories"]], [str(self.dorm_a.pk)])

        report_a = self.client.get(
            "/api/v1/reports/?report=housing", **auth(self.senior_a_token)
        )
        self.assertEqual(report_a.status_code, 200)
        report_text_a = json.dumps(report_a.json()["data"])
        self.assertIn("North House", report_text_a)
        self.assertNotIn("South House", report_text_a)

        report_admin = self.client.get(
            "/api/v1/reports/?report=housing", **auth(self.admin_token)
        )
        self.assertEqual(report_admin.status_code, 200)
        report_text_admin = json.dumps(report_admin.json()["data"])
        self.assertIn("North House", report_text_admin)
        self.assertIn("South House", report_text_admin)

    def test_medical_and_gate_apis_enforce_campus_scope(self):
        sick_list = self.client.get("/api/v1/sick-bay/", **auth(self.medical_a_token))
        self.assertEqual(sick_list.status_code, 200)
        visit_ids = {row["id"] for row in sick_list.json()["data"]}
        self.assertIn(str(self.visit_a.pk), visit_ids)
        self.assertNotIn(str(self.visit_b.pk), visit_ids)

        cross_sick_out = self.client.post(
            f"/api/v1/sick-bay/{self.visit_b.pk}/checkout/",
            **auth(self.medical_a_token),
        )
        self.assertEqual(cross_sick_out.status_code, 404)

        visitors = self.client.get("/api/v1/gate/visitors/", **auth(self.gate_a_token))
        self.assertEqual(visitors.status_code, 200)
        visitor_ids = {row["id"] for row in visitors.json()["data"]}
        self.assertIn(str(self.visitor_student_a.pk), visitor_ids)
        self.assertIn(str(self.visitor_unlinked_a.pk), visitor_ids)
        self.assertNotIn(str(self.visitor_student_b.pk), visitor_ids)
        self.assertNotIn(str(self.visitor_unlinked_b.pk), visitor_ids)

        cross_visitor_post = self.client.post(
            "/api/v1/gate/visitors/",
            data=json.dumps(
                {
                    "student_id": str(self.student_b.pk),
                    "visitor_name": "Blocked Visitor",
                    "visitor_phone": "+233200000199",
                    "purpose": "Unauthorized",
                }
            ),
            content_type="application/json",
            **auth(self.gate_a_token),
        )
        self.assertEqual(cross_visitor_post.status_code, 404)

        cross_depart = self.client.post(
            "/api/v1/gate/depart/",
            data=json.dumps({"exeat_id": str(self.exeat_b.pk)}),
            content_type="application/json",
            **auth(self.gate_a_token),
        )
        self.assertEqual(cross_depart.status_code, 404)


class CampusAcademicsBaseTestCase(CampusScopeBaseTestCase):
    """Adds campus teachers, leaders, a subject and review records."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.teacher_a = cls._staff("cmp_teacher_a", StaffRole.TEACHER)
        cls.teacher_all = create_staff("cmp_teacher_all", role=StaffRole.TEACHER)
        cls.academic_a = cls._staff("cmp_academic_a", StaffRole.ACADEMIC_HEAD)
        cls.domestic_a = cls._staff("cmp_domestic_a", StaffRole.DOMESTIC_HEAD)
        cls.subject = Subject.objects.create(
            name="Campus Physics",
            code="CPHY",
            department=Department.objects.create(name="Campus Science", code="CSCI"),
        )
        cls.code = DisciplinaryCode.objects.create(name="Campus Lateness", code="CLATE")

        now = timezone.now()
        cls.capacity_a, cls.capacity_b = (
            DormitoryCapacityException.objects.create(
                dormitory=dormitory,
                starts_at=now - timedelta(hours=1),
                ends_at=now + timedelta(days=1),
                additional_capacity=2,
                reason=f"Overflow {dormitory.name}",
                approved_by=cls.admin,
            )
            for dormitory in (cls.dorm_a, cls.dorm_b)
        )
        # Reviews normally follow an emergency override; only visibility matters.
        ExeatReview.objects.bulk_create(
            ExeatReview(
                exeat=exeat, authorized_by=cls.admin, due_at=now - timedelta(hours=1)
            )
            for exeat in (cls.exeat_a, cls.exeat_b)
        )
        cls.review_a = ExeatReview.objects.get(exeat=cls.exeat_a)
        cls.review_b = ExeatReview.objects.get(exeat=cls.exeat_b)

    @classmethod
    def _staff(cls, username, role):
        user = create_staff(username, role=role)
        user.profile.campus = cls.campus_a
        user.profile.save(update_fields=["campus"])
        return user

    def setUp(self):
        cache.clear()

    def _api(self, method, path, user, payload=None):
        kwargs = auth(issue_token(user))
        if payload is not None:
            kwargs.update(data=json.dumps(payload), content_type="application/json")
        return getattr(self.client, method)(f"/api/v1/{path}", **kwargs)

    def _teach_class_b(self, user):
        TeacherClassification.objects.create(
            academic_year=self.year,
            teacher=user.profile,
            class_group=self.class_b,
            subject=self.subject,
        )

    def _staff_b(self, username, role=StaffRole.TEACHER):
        user = self._staff(username, role)
        user.profile.campus = self.campus_b
        user.profile.save(update_fields=["campus"])
        return user

    def _incident(self, student):
        return TeacherIncidentReport.objects.create(
            student=student,
            academic_term=self.term,
            code=self.code,
            offense=f"Noise {student.full_name}",
            severity=self.code.severity,
            description="Observed in class",
            reported_by=self.admin,
        )


class CampusScopedLeadershipAndTeacherTests(CampusAcademicsBaseTestCase):
    """Teacher lookup, academic oversight, exeat reviews and capacity exceptions."""

    # --- Teachers ---

    def test_teacher_lookup_is_limited_to_the_campus(self):
        found = set(teacher_students(self.teacher_a))
        self.assertIn(self.student_a, found)
        self.assertIn(self.student_a_legacy, found)
        self.assertNotIn(self.student_b, found)
        self.assertNotIn(self.student_untagged, found)
        self.assertIn(self.student_b, set(teacher_students(self.teacher_all)))

    def test_teacher_pages_and_photos_hide_other_campus(self):
        self.client.force_login(self.teacher_a)
        for name, query in (
            ("teacher_student_lookup", {"q": "Campus"}),
            ("teacher_incident_create", {"q": "Campus"}),
            ("global_search", {"q": "Campus"}),
        ):
            with self.subTest(page=name):
                response = self.client.get(reverse(f"core:{name}"), query)
                self.assertContains(response, "Ama Campus North")
                self.assertNotContains(response, "Kofi Campus South")
        photo = self.client.get(reverse("core:student_photo", args=[self.student_b.pk]))
        self.assertNotEqual(photo.status_code, 200)

    def test_incident_referral_api_rejects_other_campus_student(self):
        for student, expected in ((self.student_b, 404), (self.student_a, 201)):
            with self.subTest(student=student.full_name):
                response = self._api(
                    "post",
                    "academics/conduct/referrals/",
                    self.teacher_a,
                    {
                        "student_id": str(student.pk),
                        "code_id": str(self.code.pk),
                        "description": "Arrived late.",
                    },
                )
                self.assertEqual(response.status_code, expected, response.content)
        self.assertFalse(TeacherIncidentReport.objects.filter(student=self.student_b).exists())

    # --- Academic oversight ---

    def test_academic_head_opens_only_own_campus_records(self):
        self.client.force_login(self.academic_a)
        for name, own, other in (
            ("class_broadsheet", (self.class_a.pk,), (self.class_b.pk,)),
            ("student_report_card", (self.student_a.pk,), (self.student_b.pk,)),
            (
                "subject_assessment",
                (self.class_a.pk, self.subject.pk),
                (self.class_b.pk, self.subject.pk),
            ),
        ):
            with self.subTest(page=name):
                url = f"core:{name}"
                self.assertEqual(self.client.get(reverse(url, args=own)).status_code, 200)
                self.assertEqual(self.client.get(reverse(url, args=other)).status_code, 404)

    def test_admin_and_unassigned_academic_head_keep_every_campus(self):
        unassigned = create_staff("cmp_academic_all", role=StaffRole.ACADEMIC_HEAD)
        for user in (self.admin, unassigned):
            self.client.force_login(user)
            for name, pk in (
                ("class_broadsheet", self.class_b.pk),
                ("student_report_card", self.student_b.pk),
            ):
                with self.subTest(user=user.username, page=name):
                    response = self.client.get(reverse(f"core:{name}", args=[pk]))
                    self.assertEqual(response.status_code, 200)

    def test_directly_assigned_class_stays_open_on_another_campus(self):
        self._teach_class_b(self.teacher_a)
        self.client.force_login(self.teacher_a)
        page = self.client.get(
            reverse("core:subject_assessment", args=[self.class_b.pk, self.subject.pk])
        )
        self.assertEqual(page.status_code, 200)

    def test_academic_head_dashboard_limits_classes_and_actions(self):
        self.client.force_login(self.academic_a)
        url = reverse("core:academic_head_dashboard")
        response = self.client.get(url)
        self.assertEqual(
            [row["class_group"] for row in response.context["class_rows"]], [self.class_a]
        )
        for class_group, expected in ((self.class_b, False), (self.class_a, True)):
            self.client.post(
                url,
                {
                    "action": "assign_form_master",
                    "class_group": str(class_group.pk),
                    "teacher": str(self.teacher_a.profile.pk),
                },
            )
            self.assertEqual(
                FormMasterAssignment.objects.filter(class_group=class_group).exists(),
                expected,
            )

    def test_form_master_rollover_stays_on_the_campus(self):
        previous = AcademicYear.objects.create(
            name="2001/2002",
            start_date=self.year.start_date.replace(year=2001),
            end_date=self.year.start_date.replace(year=2001) + timedelta(days=300),
        )
        for class_group, teacher in (
            (self.class_a, self.teacher_a),
            (self.class_b, self.teacher_all),
        ):
            FormMasterAssignment.objects.create(
                academic_year=previous, class_group=class_group, teacher=teacher.profile
            )
        self.client.force_login(self.academic_a)
        self.client.post(
            reverse("core:academic_head_dashboard"),
            {"action": "rollover_form_masters", "source_year": str(previous.pk)},
        )
        rolled = FormMasterAssignment.objects.filter(academic_year=self.year)
        self.assertEqual([row.class_group for row in rolled], [self.class_a])

    def test_academics_api_is_limited_to_the_campus(self):
        for user in (self.academic_a, self.teacher_a):
            for suffix in (
                "attendance/",
                f"subjects/{self.subject.pk}/attendance/",
                f"subjects/{self.subject.pk}/assessments/",
            ):
                with self.subTest(user=user.username, path=suffix):
                    other = self._api(
                        "get", f"academics/classes/{self.class_b.pk}/{suffix}", user
                    )
                    self.assertEqual(other.status_code, 404, other.content)
        suffix = f"subjects/{self.subject.pk}/assessments/"
        own = self._api(
            "get", f"academics/classes/{self.class_a.pk}/{suffix}", self.academic_a
        )
        self.assertEqual(own.status_code, 200)
        self._teach_class_b(self.teacher_a)
        taught = self._api(
            "get", f"academics/classes/{self.class_b.pk}/{suffix}", self.teacher_a
        )
        self.assertEqual(taught.status_code, 200)

    # --- Boarding leadership ---

    def test_exeat_review_api_is_limited_to_the_campus(self):
        for user in (self.senior_a, self.domestic_a):
            with self.subTest(user=user.username):
                queue = self._api("get", "exeats/reviews/", user)
                self.assertEqual(queue.status_code, 200)
                data = queue.json()["data"]
                self.assertEqual(data["overdue_count"], 1)
                self.assertEqual(
                    [row["id"] for row in data["items"]], [str(self.review_a.pk)]
                )
                decision = self._api(
                    "post",
                    f"exeats/reviews/{self.review_b.pk}/decision/",
                    user,
                    {"outcome": ExeatReview.Outcome.values[0], "notes": "Checked"},
                )
                self.assertEqual(decision.status_code, 404)
        self.review_b.refresh_from_db()
        self.assertEqual(self.review_b.status, ExeatReview.Status.PENDING)

    def test_capacity_exception_api_is_limited_to_the_campus(self):
        path = "operations/capacity-exceptions/"
        listed = self._api("get", path, self.domestic_a)
        self.assertEqual(
            [row["id"] for row in listed.json()["data"]], [str(self.capacity_a.pk)]
        )
        start = timezone.now() + timedelta(days=5)
        created = self._api(
            "post",
            path,
            self.domestic_a,
            {
                "dormitory": str(self.dorm_b.pk),
                "starts_at": start.isoformat(),
                "ends_at": (start + timedelta(days=1)).isoformat(),
                "additional_capacity": 1,
                "reason": "Overflow",
            },
        )
        self.assertEqual(created.status_code, 400)
        self.assertIn("dormitory", created.json()["error"]["fields"])

    def test_kpi_pack_and_overdue_count_are_limited_to_the_campus(self):
        report = str(get_boarding_kpi_pack(campus_id=self.campus_a.pk))
        self.assertIn("Overflow North Block", report)
        self.assertNotIn("Overflow South Block", report)

        past = timezone.now() - timedelta(hours=1)
        for exeat in (self.exeat_a, self.exeat_b):
            Exeat.objects.filter(pk=exeat.pk).update(
                expected_departure=past - timedelta(hours=5), expected_return=past
            )
            ExeatMovement.objects.create(
                exeat=exeat, actual_departure=past - timedelta(hours=5)
            )
        for user, expected in ((self.senior_a, 1), (self.admin, 2)):
            stats = get_exeat_queue_stats(Exeat.objects.none(), user)
            self.assertEqual(stats["overdue_returns"], expected)

    # --- Dashboards ---

    def test_academic_head_overview_is_limited_to_the_campus(self):
        teacher_b = self._staff_b("cmp_teacher_b")
        shared = self._staff_b("cmp_teacher_shared")
        for teacher, class_group in (
            (self.teacher_a, self.class_a),
            (teacher_b, self.class_b),
        ):
            TeacherClassification.objects.create(
                academic_year=self.year,
                teacher=teacher.profile,
                class_group=class_group,
                subject=self.subject,
            )
        other_subject = Subject.objects.create(
            name="Campus Biology", code="CBIO", department=self.subject.department
        )
        for class_group in (self.class_a, self.class_b):
            TeacherClassification.objects.create(
                academic_year=self.year,
                teacher=shared.profile,
                class_group=class_group,
                subject=other_subject,
            )
        for student in (self.student_a, self.student_b):
            self._incident(student)

        url = reverse("core:academic_head_dashboard")
        self.client.force_login(self.academic_a)
        response = self.client.get(url)
        overview = response.context["overview"]
        self.assertEqual(overview["total_classes"], 1)
        self.assertEqual(overview["total_teacher_allocations"], 2)
        self.assertEqual(overview["conduct_reports_count"], 1)
        rows = {
            row["teacher"].pk: row for row in response.context["teacher_attendance"]["rows"]
        }
        self.assertEqual(set(rows), {self.teacher_a.profile.pk, shared.profile.pk})
        # Only the shared teacher's class on this campus is counted.
        self.assertEqual(rows[shared.profile.pk]["allocated_classes_count"], 1)
        self.assertEqual(
            {profile.pk for profile in response.context["teachers"]}, set(rows)
        )
        self.assertNotContains(response, "Kofi Campus South")
        self.assertNotContains(response, "cmp_teacher_b")

        self.client.force_login(self.admin)
        overview = self.client.get(url).context["overview"]
        self.assertEqual(overview["total_classes"], 2)
        self.assertEqual(overview["total_teacher_allocations"], 4)
        self.assertEqual(overview["conduct_reports_count"], 2)

    def test_academic_head_cannot_act_on_another_campus_teacher(self):
        teacher_b = self._staff_b("cmp_teacher_b")
        self.client.force_login(self.academic_a)
        url = reverse("core:academic_head_dashboard")
        for teacher, expected in ((teacher_b, False), (self.teacher_a, True)):
            self.client.post(
                url,
                {
                    "action": "record_teacher_attendance",
                    "teacher": str(teacher.profile.pk),
                    "status": TeacherAttendance.Status.PRESENT,
                },
            )
            self.client.post(
                url,
                {
                    "action": "create_assessment_reminder",
                    "teacher": str(teacher.profile.pk),
                    "title": "Mark SBA",
                    "due_date": timezone.localdate().isoformat(),
                },
            )
            self.assertEqual(
                TeacherAttendance.objects.filter(teacher=teacher.profile).exists(), expected
            )
            self.assertEqual(
                AssessmentReminder.objects.filter(teacher=teacher.profile).exists(), expected
            )

    def _hod_with_both_campuses(self):
        hod = self._staff("cmp_hod_a", StaffRole.TEACHER)
        department = self.subject.department
        department.head = hod.profile
        department.save(update_fields=["head"])
        teacher_b = self._staff_b("cmp_teacher_b")
        allocations = [
            TeacherClassification.objects.create(
                academic_year=self.year,
                teacher=teacher.profile,
                class_group=class_group,
                subject=self.subject,
            )
            for teacher, class_group in (
                (self.teacher_a, self.class_a),
                (teacher_b, self.class_b),
            )
        ]
        return hod, teacher_b, allocations

    def _login_as_hod(self, user):
        self.client.force_login(user)
        session = self.client.session
        session["active_workspace"] = "hod"
        session.save()

    def test_hod_dashboard_is_limited_to_the_campus(self):
        hod, teacher_b, (allocation_a, allocation_b) = self._hod_with_both_campuses()
        reminder_a, reminder_b = (
            AssessmentReminder.objects.create(
                academic_year=self.year,
                teacher=allocation.teacher,
                subject=self.subject,
                class_group=allocation.class_group,
                title=f"SBA {allocation.class_group.name}",
                due_date=timezone.localdate(),
            )
            for allocation in (allocation_a, allocation_b)
        )
        self._login_as_hod(hod)
        response = self.client.get(reverse("core:hod_dashboard"))
        self.assertEqual(response.status_code, 200)
        context = response.context
        self.assertEqual(context["allocations"], [allocation_a])
        self.assertEqual(list(context["class_groups"]), [self.class_a])
        self.assertEqual(context["department_reminders"], [reminder_a])
        self.assertNotIn(
            teacher_b.profile.pk,
            {row["teacher"].pk for row in context["dept_teacher_attendance"]["rows"]},
        )
        self.assertNotContains(response, "cmp_teacher_b")
        self.assertNotContains(response, self.class_b.name)

        self.client.force_login(self.admin)
        context = self.client.get(reverse("core:hod_dashboard")).context
        self.assertCountEqual(context["allocations"], [allocation_a, allocation_b])

    def test_hod_cannot_change_another_campus(self):
        hod, teacher_b, (allocation_a, allocation_b) = self._hod_with_both_campuses()
        reminder_b = AssessmentReminder.objects.create(
            academic_year=self.year,
            teacher=teacher_b.profile,
            subject=self.subject,
            title="SBA South",
            due_date=timezone.localdate(),
        )
        self._login_as_hod(hod)
        url = reverse("core:hod_dashboard")
        for payload in (
            {"action": "remove_assignment", "classification_id": str(allocation_b.pk)},
            {"action": "toggle_reminder", "reminder_id": str(reminder_b.pk)},
            {
                "action": "record_teacher_attendance",
                "teacher": str(teacher_b.profile.pk),
                "status": TeacherAttendance.Status.ABSENT,
            },
            {
                "action": "assign_teacher",
                "subject": str(self.subject.pk),
                "class_group": str(self.class_b.pk),
                "teacher": str(self.teacher_a.profile.pk),
            },
            {"action": "notify_department"},
        ):
            self.assertEqual(self.client.post(url, payload).status_code, 302)
        allocation_a.refresh_from_db()
        allocation_b.refresh_from_db()
        reminder_b.refresh_from_db()
        self.assertEqual(allocation_b.teacher, teacher_b.profile)
        self.assertFalse(reminder_b.is_completed)
        self.assertFalse(TeacherAttendance.objects.exists())
        self.assertIsNotNone(allocation_a.notified_at)
        self.assertIsNone(allocation_b.notified_at)

    def test_hod_without_campus_teachers_notifies_nobody(self):
        hod, _teacher_b, (allocation_a, allocation_b) = self._hod_with_both_campuses()
        allocation_a.delete()
        self._login_as_hod(hod)
        self.client.post(reverse("core:hod_dashboard"), {"action": "notify_department"})
        allocation_b.refresh_from_db()
        self.assertIsNone(allocation_b.notified_at)


class CampusScopedMessagingTests(CampusScopeBaseTestCase):
    """Guardian group SMS, emergency broadcasts and the WhatsApp inbox."""

    PHONE_A = "+233240000201"
    PHONE_B = "+233240000202"
    PHONE_SHARED = "+233240000203"
    PHONE_UNKNOWN = "+233240000204"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # The base fixture gives every student one guardian; separate them here.
        cls.guardian_a = create_guardian("Guardian North", cls.PHONE_A)
        cls.guardian_b = create_guardian("Guardian South", cls.PHONE_B)
        cls.shared = create_guardian("Guardian Both", cls.PHONE_SHARED)
        Student.objects.filter(pk=cls.student_a.pk).update(
            guardian=cls.guardian_a, secondary_guardian=cls.shared
        )
        Student.objects.filter(pk=cls.student_b.pk).update(
            guardian=cls.guardian_b, secondary_guardian=cls.shared
        )
        Student.objects.filter(pk=cls.student_a_legacy.pk).update(guardian=cls.guardian_a)
        type(cls.shared).objects.update(whatsapp_opt_in=True)
        cls.domestic_a = create_staff("cmp_domestic_a", role=StaffRole.DOMESTIC_HEAD)
        cls.domestic_b = create_staff("cmp_domestic_b", role=StaffRole.DOMESTIC_HEAD)
        for user, campus in (
            (cls.domestic_a, cls.campus_a),
            (cls.domestic_b, cls.campus_b),
        ):
            user.profile.campus = campus
            user.profile.save(update_fields=["campus"])
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        WhatsAppConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        now = timezone.now()
        cls.chat_a, cls.chat_b, cls.chat_shared, cls.chat_unknown = (
            WhatsAppConversation.objects.create(
                phone_number=phone,
                guardian=guardian,
                display_name=f"Chat {phone}",
                last_inbound_at=now,
                needs_staff_reply=True,
            )
            for phone, guardian in (
                (cls.PHONE_A, cls.guardian_a),
                (cls.PHONE_B, cls.guardian_b),
                (cls.PHONE_SHARED, cls.shared),
                (cls.PHONE_UNKNOWN, None),
            )
        )

    def setUp(self):
        cache.clear()

    def _create(self, actor, **overrides):
        return create_group_sms_campaign(
            **{
                "actor": actor,
                "scope": GroupSMSCampaign.Scope.ALL_BOARDERS,
                "house": None,
                "message": "Notice",
                **overrides,
            }
        )

    def _emergency(self, actor, **overrides):
        return send_emergency_sms_campaign(
            **{
                "actor": actor,
                "scope": GroupSMSCampaign.Scope.ALL_BOARDERS,
                "house": None,
                "message": "Urgent",
                "reason": "Flood warning",
                **overrides,
            }
        )

    @staticmethod
    def _phones(campaign):
        return set(campaign.deliveries.values_list("phone_number", flat=True))

    def _api(self, method, path, user, payload=None):
        kwargs = auth(issue_token(user))
        if payload is not None:
            kwargs.update(data=json.dumps(payload), content_type="application/json")
        return getattr(self.client, method)(f"/api/v1/{path}", **kwargs)

    # --- Group SMS ---

    def test_campus_campaign_keeps_its_campus_through_approval(self):
        campaign = self._create(self.domestic_a)
        self.assertEqual(campaign.campus, self.campus_a)
        self.assertEqual(campaign.recipient_count, 1)
        # The approver covers every campus; the campaign must not widen.
        campaign = decide_group_sms_campaign(
            campaign_id=campaign.pk, actor=self.admin, approve=True
        )
        self.assertEqual(self._phones(campaign), {self.PHONE_A})

    def test_whatsapp_copies_follow_the_campaign_campus(self):
        campaign = self._create(self.domestic_a)
        GroupSMSCampaign.objects.filter(pk=campaign.pk).update(
            status=GroupSMSCampaign.Status.APPROVED
        )
        campaign.refresh_from_db()
        phones = {d.phone_number for d in enqueue_group_campaign_whatsapp(campaign)}
        self.assertEqual(phones, {self.PHONE_A, self.PHONE_SHARED})

    def test_administrator_reaches_every_campus_or_one(self):
        self.assertEqual(self._create(self.admin).recipient_count, 2)
        campaign = self._create(self.admin, campus=self.campus_b)
        self.assertEqual(campaign.campus, self.campus_b)
        self.assertEqual(campaign.recipient_count, 1)
        with self.assertRaises(ValidationError):
            self._create(self.admin, campus=self.campus_b, house=self.house_a)

    def test_campus_staff_cannot_address_another_campus(self):
        with self.assertRaises(PermissionDenied):
            self._create(self.domestic_a, campus=self.campus_b)
        with self.assertRaises(ValidationError):
            self._create(
                self.domestic_a,
                scope=GroupSMSCampaign.Scope.HOUSE,
                house=self.house_b,
            )
        self.assertFalse(GroupSMSCampaign.objects.exists())

    def test_emergency_defaults_to_the_campus_and_can_reach_all(self):
        campaign = self._emergency(self.domestic_a)
        self.assertEqual(campaign.campus, self.campus_a)
        self.assertEqual(self._phones(campaign), {self.PHONE_A})
        campaign = self._emergency(self.domestic_a, every_campus=True)
        self.assertIsNone(campaign.campus)
        self.assertEqual(self._phones(campaign), {self.PHONE_A, self.PHONE_B})

    def test_emergency_notice_and_review_stay_with_staff_who_can_see_it(self):
        campaign = self._emergency(self.domestic_b)
        notified = set(
            StaffNotification.objects.filter(
                kind=StaffNotification.Kind.EMERGENCY_BROADCAST
            ).values_list("user__username", flat=True)
        )
        self.assertIn("cmp_admin", notified)
        self.assertIn("cmp_dom_all", notified)
        self.assertIn("cmp_domestic_b", notified)
        self.assertNotIn("cmp_domestic_a", notified)

        path = f"sms/campaigns/{campaign.pk}/emergency-review/"
        review = {"outcome": "upheld"}
        self.assertEqual(
            self._api("post", path, self.domestic_a, review).status_code, 404
        )
        self.client.force_login(self.domestic_a)
        response = self.client.post(
            reverse("core:group_sms"),
            {"action": "review", "campaign_id": campaign.pk, "review_outcome": "upheld"},
        )
        self.assertEqual(response.status_code, 404)
        campaign.refresh_from_db()
        self.assertIsNone(campaign.reviewed_by)

        everyone = self._emergency(self.domestic_b, every_campus=True)
        path = f"sms/campaigns/{everyone.pk}/emergency-review/"
        response = self._api("post", path, self.domestic_a, review)
        self.assertEqual(response.status_code, 200, response.content)

    def test_group_sms_page_limits_choices_and_history(self):
        self._create(self.domestic_b, message="South only notice")
        self._create(
            self.admin,
            scope=GroupSMSCampaign.Scope.HOUSE,
            house=self.house_b,
            message="South house notice",
        )
        self._create(self.admin, message="Whole school notice")
        self.client.force_login(self.domestic_a)
        response = self.client.get(reverse("core:group_sms"))
        self.assertNotContains(response, "South only notice")
        self.assertNotContains(response, "South house notice")
        self.assertNotContains(response, "South House")
        self.assertNotContains(response, "South Campus")
        self.assertContains(response, "Whole school notice")
        own = str(self.campus_a.pk)
        self.assertEqual(
            [value for value, _ in response.context["form"].fields["campus"].choices],
            [own],
        )
        self.assertEqual(
            [
                value
                for value, _ in response.context["emergency_form"].fields["campus"].choices
            ],
            [own, "all"],
        )

        payload = {"action": "submit", "scope": "all_boarders", "message": "Web notice"}
        self.client.post(reverse("core:group_sms"), {**payload, "campus": "all"})
        self.assertFalse(GroupSMSCampaign.objects.filter(message="Web notice").exists())
        self.client.post(reverse("core:group_sms"), payload)
        self.assertEqual(
            GroupSMSCampaign.objects.get(message="Web notice").campus, self.campus_a
        )

    def test_web_emergency_form_can_reach_every_campus(self):
        self.client.force_login(self.domestic_a)
        for choice, expected in (("", self.campus_a), ("all", None)):
            self.client.post(
                reverse("core:group_sms"),
                {
                    "action": "emergency_send",
                    "emergency-campus": choice,
                    "emergency-scope": "all_boarders",
                    "emergency-message": f"Urgent {choice}",
                    "emergency-reason": "Flood",
                },
            )
            campaign = GroupSMSCampaign.objects.get(message=f"Urgent {choice}".strip())
            self.assertEqual(campaign.campus, expected)

    def test_group_sms_api_is_limited_to_the_campus(self):
        self._create(self.domestic_b, message="South only notice")
        payload = {"scope": "all_boarders", "message": "API notice"}
        items = self._api("get", "sms/campaigns/", self.domestic_a).json()["data"]["items"]
        self.assertEqual(items, [])
        preview = self._api("post", "sms/campaigns/preview/", self.domestic_a, payload)
        self.assertEqual(preview.json()["data"]["estimated_recipients"], 1)
        self.assertEqual(preview.json()["data"]["campus"]["name"], "North Campus")
        for campus_id in ("all", str(self.campus_b.pk)):
            response = self._api(
                "post", "sms/campaigns/", self.domestic_a, {**payload, "campus_id": campus_id}
            )
            self.assertEqual(response.status_code, 400)
            self.assertIn("campus_id", response.json()["error"]["fields"])
        created = self._api("post", "sms/campaigns/", self.domestic_a, payload)
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(created.json()["data"]["campus"]["id"], str(self.campus_a.pk))
        emergency = self._api(
            "post",
            "sms/campaigns/emergency/",
            self.domestic_a,
            {**payload, "reason": "Flood", "campus_id": "all"},
        )
        self.assertEqual(emergency.status_code, 201, emergency.content)
        self.assertIsNone(emergency.json()["data"]["campus"])

    def test_a_campus_with_campaigns_cannot_be_deleted(self):
        empty = Campus.objects.create(name="East Campus", code="EAST")
        self._create(self.admin)
        GroupSMSCampaign.objects.update(campus=empty)
        self.client.force_login(self.admin)
        self.client.post(
            reverse("core:configuration_entity_delete", args=["campus", empty.pk])
        )
        self.assertTrue(Campus.objects.filter(pk=empty.pk).exists())

    # --- WhatsApp inbox ---

    def test_whatsapp_inbox_is_limited_to_the_campus(self):
        url = reverse("core:whatsapp_inbox")
        self.client.force_login(self.domestic_a)
        response = self.client.get(url)
        self.assertCountEqual(
            response.context["conversations"].object_list, [self.chat_a, self.chat_shared]
        )
        self.assertEqual(response.context["counts"]["total"], 2)
        self.assertEqual(response.context["counts"]["unrecognized"], 0)
        self.assertEqual(response.context["whatsapp_needs_reply_count"], 2)
        # A shared guardian's other child is not named, nor searchable.
        thread = self.client.get(url, {"conversation": self.chat_shared.pk})
        self.assertEqual(thread.context["selected_conversation"], self.chat_shared)
        self.assertEqual(thread.context["linked_students"], [self.student_a])
        found = self.client.get(url, {"q": "Kofi Campus South"})
        self.assertEqual(list(found.context["conversations"].object_list), [])
        # Another campus's thread is not opened by its address.
        other = self.client.get(url, {"conversation": self.chat_b.pk})
        self.assertNotEqual(other.context["selected_conversation"], self.chat_b)

        for user in (self.admin, self.domestic_unassigned):
            self.client.force_login(user)
            response = self.client.get(url)
            self.assertEqual(response.context["counts"]["total"], 4)
            # The badge cache must not reuse the campus count.
            self.assertEqual(response.context["whatsapp_needs_reply_count"], 4)

    def test_whatsapp_actions_are_limited_to_the_campus(self):
        self.client.force_login(self.domestic_a)
        for chat in (self.chat_b, self.chat_unknown):
            for name in ("whatsapp_reply", "whatsapp_resolve_conversation"):
                response = self.client.post(
                    reverse(f"core:{name}", args=[chat.pk]), {"message": "Hello"}
                )
                self.assertEqual(response.status_code, 404, name)
            self.assertFalse(chat.messages.exists())
        self.client.post(reverse("core:whatsapp_resolve_conversation", args=[self.chat_a.pk]))
        self.chat_a.refresh_from_db()
        self.assertTrue(self.chat_a.is_resolved)

    def test_whatsapp_api_is_limited_to_the_campus(self):
        base = "whatsapp/conversations/"
        listing = self._api("get", base, self.domestic_a)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(
            {item["id"] for item in listing.json()["data"]},
            {str(self.chat_a.pk), str(self.chat_shared.pk)},
        )
        for chat, status in ((self.chat_b, 404), (self.chat_a, 200)):
            response = self._api("get", f"{base}{chat.pk}/", self.domestic_a)
            self.assertEqual(response.status_code, status)
        for action in ("reply", "resolve"):
            response = self._api(
                "post", f"{base}{self.chat_b.pk}/{action}/", self.domestic_a, {"body": "Hello"}
            )
            self.assertEqual(response.status_code, 404)
        self.assertFalse(self.chat_b.messages.exists())

    def test_whatsapp_api_replies_resolves_and_checks_the_role(self):
        base = f"whatsapp/conversations/{self.chat_a.pk}/"
        with patch("core.api.views.whatsapp.send_staff_whatsapp_reply") as send:
            send.return_value = SimpleNamespace(
                pk=1, delivery_status="queued", body="Hello", created_at=timezone.now()
            )
            response = self._api("post", f"{base}reply/", self.domestic_a, {"body": "Hello"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(send.call_args.args[0], self.chat_a)
        response = self._api("post", f"{base}resolve/", self.domestic_a, {})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["data"]["is_resolved"])
        response = self._api("get", "whatsapp/conversations/", self.senior_a)
        self.assertEqual(response.status_code, 403)

    def test_student_options_api_lists_only_campus_guardians(self):
        def guardians(user):
            response = self._api("get", "students/options/", user)
            self.assertEqual(response.status_code, 200)
            return [row["full_name"] for row in response.json()["data"]["guardians"]]

        own = guardians(self.senior_a)
        self.assertCountEqual(own, set(own))
        self.assertIn("Guardian North", own)
        self.assertIn("Guardian Both", own)
        self.assertNotIn("Guardian South", own)
        self.assertIn("Guardian South", guardians(self.admin))


class CampusScopedTeacherReportTests(CampusAcademicsBaseTestCase):
    """Teacher incident reports, reviews and alerts."""

    def setUp(self):
        super().setUp()
        self.report_a = self._incident(self.student_a)
        self.report_b = self._incident(self.student_b)

    def test_reports_and_reviews_stay_on_the_campus(self):
        for user in (self.senior_a, self.domestic_a, self.academic_a):
            with self.subTest(user=user.username):
                self.assertEqual(list(teacher_incidents_for_user(user)), [self.report_a])
                self.assertFalse(
                    _review_queryset(TeacherIncidentReport.objects.all(), user)
                    .filter(pk=self.report_b.pk)
                    .exists()
                )
        self.client.force_login(self.senior_a)
        response = self.client.get(reverse("core:teacher_incident_list"))
        self.assertContains(response, self.student_a.full_name)
        self.assertNotContains(response, self.student_b.full_name)
        for report, status in ((self.report_a, 200), (self.report_b, 404)):
            response = self.client.get(
                reverse("core:teacher_incident_detail", args=[report.pk])
            )
            self.assertEqual(response.status_code, status)
        self.assertEqual(teacher_incidents_for_user(self.admin).count(), 2)

    def test_own_report_stays_visible_but_cannot_be_reviewed(self):
        TeacherIncidentReport.objects.filter(pk=self.report_b.pk).update(
            reported_by=self.senior_a
        )
        self.assertEqual(teacher_incidents_for_user(self.senior_a).count(), 2)
        self.assertEqual(
            list(_review_queryset(TeacherIncidentReport.objects.all(), self.senior_a)),
            [self.report_a],
        )

    def test_alerts_follow_the_student_campus(self):
        domestic_b = self._staff_b("cmp_domestic_b", StaffRole.DOMESTIC_HEAD)
        StaffNotification.objects.all().delete()

        def alerted(report):
            StaffNotification.objects.all().delete()
            _notify_pending(report)
            return set(StaffNotification.objects.values_list("user__username", flat=True))

        north, south = alerted(self.report_a), alerted(self.report_b)
        self.assertLessEqual({"cmp_senior_a", "cmp_domestic_a"}, north)
        self.assertNotIn("cmp_domestic_b", north)
        self.assertIn("cmp_domestic_b", south)
        self.assertFalse({"cmp_senior_a", "cmp_domestic_a"} & south)

        # Sending alerts must not rewrite anyone's role from the HouseMaster flag.
        flag = type(self.senior_a.housemaster).objects.filter(user=self.senior_a)
        flag.update(is_senior_housemaster=False)
        self.assertIn("cmp_senior_a", alerted(self.report_a))
        self.assertEqual(
            UserProfile.objects.get(user=self.senior_a).role, StaffRole.SENIOR_HOUSEMASTER
        )

        # With no reviewer left on the campus, administrators are told instead.
        type(domestic_b).objects.filter(profile__role__in=(
            StaffRole.DOMESTIC_HEAD, StaffRole.SENIOR_HOUSEMASTER, StaffRole.HOUSEMASTER,
        )).exclude(profile__campus=self.campus_a).update(is_active=False)
        self.assertIn("cmp_admin", alerted(self.report_b))


class CampusScopedTimetableTests(CampusAcademicsBaseTestCase):
    """Timetable pages for an academic head assigned to one campus."""

    def setUp(self):
        super().setUp()
        self.teacher_b = self._staff_b("cmp_teacher_b")
        self.allocation_a, self.allocation_b = (
            TeacherClassification.objects.create(
                academic_year=self.year,
                teacher=teacher.profile,
                class_group=class_group,
                subject=self.subject,
            )
            for teacher, class_group in (
                (self.teacher_a, self.class_a),
                (self.teacher_b, self.class_b),
            )
        )
        self.timetable = TimeTable.objects.create(academic_year=self.year)
        configure_yearly_bell_schedule(self.timetable)
        self.period = Period.objects.filter(
            timetable=self.timetable, timeslot__type=TimeSlot.SlotType.LESSON
        ).first()
        self._login_as(self.academic_a)

    def _login_as(self, user, workspace="academic_head"):
        self.client.force_login(user)
        session = self.client.session
        session["active_workspace"] = workspace
        session.save()

    def _get(self, name, *args, **params):
        return self.client.get(reverse(f"core:{name}", args=args), params)

    def _curriculum(self, **payload):
        response = self.client.post(reverse("core:timetable_curriculum"), payload)
        self.assertEqual(response.status_code, 302)

    def test_pages_hide_other_campuses(self):
        for name, args in (
            ("timetable_dashboard", ()),
            ("timetable_curriculum", ()),
            ("timetable_settings", ()),
            ("print_all_timetables", ()),
            ("classroom_timetable", (self.class_a.pk,)),
            ("teacher_timetable", (self.teacher_a.profile.pk,)),
        ):
            with self.subTest(page=name):
                response = self._get(name, *args)
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, self.class_b.name)
                self.assertNotContains(response, "cmp_teacher_b")
        context = self._get("timetable_dashboard").context
        self.assertEqual(context["class_groups"], [self.class_a])
        self.assertEqual(list(context["capacity"]["classes"]), [self.class_a.name])
        self.assertContains(self._get("print_all_timetables"), self.class_a.name)

        self._login_as(self.admin, "admin")
        response = self._get("print_all_timetables")
        self.assertContains(response, self.class_a.name)
        self.assertContains(response, self.class_b.name)

    def test_other_campus_timetables_are_not_found(self):
        for user, workspace in (
            (self.academic_a, "academic_head"),
            (self.teacher_a, "teacher"),
        ):
            self._login_as(user, workspace)
            for name in ("classroom_timetable", "print_classroom_timetable"):
                with self.subTest(user=user.username, page=name):
                    self.assertEqual(self._get(name, self.class_b.pk).status_code, 404)
                    self.assertEqual(self._get(name, self.class_a.pk).status_code, 200)
        self._login_as(self.academic_a)
        for name in ("teacher_timetable", "print_teacher_timetable"):
            self.assertEqual(self._get(name, self.teacher_b.profile.pk).status_code, 404)

    def test_taught_class_and_shared_teacher_stay_visible(self):
        self.allocation_b.delete()
        self._teach_class_b(self.teacher_a)
        Schedule.objects.create(
            timetable=self.timetable,
            class_group=self.class_b,
            period=self.period,
            subject=self.subject,
            teacher=self.teacher_a.profile,
        )
        # The academic head sees the shared teacher's full week.
        response = self._get("teacher_timetable", self.teacher_a.profile.pk)
        self.assertContains(response, self.class_b.name)
        self._login_as(self.teacher_a, "teacher")
        response = self._get("classroom_timetable", self.class_b.pk)
        self.assertEqual(response.status_code, 200)
        self.assertCountEqual(
            response.context["all_classes"], [self.class_a, self.class_b]
        )

    def test_slot_edits_stay_on_the_campus(self):
        def assign(class_group, teacher):
            return self.client.post(
                reverse("core:timetable_update_slot", args=[class_group.pk]),
                {
                    "period_id": str(self.period.pk),
                    "subject_id": str(self.subject.pk),
                    "teacher_id": str(teacher.profile.pk),
                },
            ).status_code

        self.assertEqual(assign(self.class_b, self.teacher_a), 404)
        self.assertEqual(assign(self.class_a, self.teacher_b), 302)
        self.assertFalse(Schedule.objects.exists())
        self.assertEqual(assign(self.class_a, self.teacher_a), 302)
        self.assertEqual(Schedule.objects.get().class_group, self.class_a)

    def test_class_and_parallel_group_edits_stay_on_the_campus(self):
        spare_b = ClassGroup.objects.create(
            name="3SPAREB", programme=self.programme, campus=self.campus_b
        )
        self._curriculum(action="delete_class_group", record_id=str(spare_b.pk))
        self.assertTrue(ClassGroup.objects.filter(pk=spare_b.pk).exists())
        response = self.client.post(
            reverse("core:timetable_curriculum"),
            {"action": "save_class_group", "record_id": str(self.class_b.pk)},
        )
        self.assertEqual(response.status_code, 404)

        self._curriculum(
            action="save_class_group",
            school_level="SHS",
            grade_number="3",
            stream="9",
            programme=str(self.programme.pk),
            campus=str(self.campus_b.pk),
        )
        created = ClassGroup.objects.exclude(
            pk__in=(self.class_a.pk, self.class_b.pk, spare_b.pk)
        ).get()
        self.assertEqual(created.campus, self.campus_a)

        other = Subject.objects.create(
            name="Campus Art", code="CART", department=self.subject.department
        )
        group = ParallelSubjectGroup.objects.create(
            academic_year=self.year, class_group=self.class_b, name="South electives"
        )
        self.assertNotContains(self._get("timetable_curriculum"), "South electives")
        self._curriculum(action="delete_parallel_group", record_id=str(group.pk))
        self._curriculum(
            action="save_parallel_group",
            academic_year=str(self.year.pk),
            class_group=str(self.class_b.pk),
            name="Sneaky",
            subjects=[str(self.subject.pk), str(other.pk)],
        )
        self.assertEqual(list(ParallelSubjectGroup.objects.all()), [group])

    def test_bulk_class_creation_uses_and_protects_the_campus(self):
        payload = {
            "action": "bulk_generate_classes",
            "programme": str(self.programme.pk),
            "form_levels": ["3"],
            "divisions_count": "2",
            "short_code_override": "NEW",
        }
        before = set(ClassGroup.objects.values_list("pk", flat=True))
        self._curriculum(**payload)
        created = ClassGroup.objects.exclude(pk__in=before)
        self.assertEqual(created.count(), 2)
        self.assertEqual(set(created.values_list("campus", flat=True)), {self.campus_a.pk})

        created.update(campus=self.campus_b)
        self._curriculum(**{**payload, "divisions_count": "3"})
        self.assertEqual(created.count(), 2)

    def test_notify_teachers_covers_only_the_campus(self):
        # One teacher shared by both campuses.
        self.allocation_b.delete()
        self._teach_class_b(self.teacher_a)
        url = reverse("core:timetable_notify_teachers")
        self.client.post(url)
        notified = TeacherClassification.objects.filter(notified_at__isnull=False)
        self.assertEqual(list(notified), [self.allocation_a])
        self.assertNotIn(self.class_b.name, StaffNotification.objects.get().message)
        self._login_as(self.admin, "admin")
        self.client.post(url)
        self.assertEqual(notified.all().count(), 2)

    def test_solver_log_details_are_hidden_from_campus_staff(self):
        TimetableGenerationReport.objects.create(
            timetable=self.timetable,
            academic_year=self.year,
            summary_json={
                "resolution_log": [
                    {
                        "action": "advisory_preference_override",
                        "block": self.class_b.name,
                        "reason": "Slot taken",
                    }
                ]
            },
        )
        self.assertNotContains(self._get("timetable_dashboard"), self.class_b.name)
        self._login_as(self.admin, "admin")
        self.assertContains(self._get("timetable_dashboard"), self.class_b.name)

    def test_unrouted_api_views_use_the_same_limits(self):
        # The timetable management API has no URL yet, so call the views directly.
        headers = auth(issue_token(self.academic_a))

        def call(view, method="get", *args):
            return view(getattr(RequestFactory(), method)("/", **headers), *args)

        self.assertEqual(
            call(timetable_api.timetable_class_slot, "get", self.class_b.pk).status_code, 404
        )
        self.assertEqual(
            call(
                timetable_api.timetable_teacher_print, "get", self.teacher_b.profile.pk
            ).status_code,
            404,
        )

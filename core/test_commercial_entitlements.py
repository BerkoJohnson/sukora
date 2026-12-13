from __future__ import annotations

from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core import billing_views, views
from core.models import AcademicTerm, AcademicYear, House, Programme, StaffRole, Student, UserProfile
from core.services.daily_digest import generate_daily_boarding_digest
from core.services.sms import detect_sms_encoding, sms_segment_count
from core.services.whatsapp import _route_inbound_message


class SmsEncodingRegressionTests(SimpleTestCase):
    def test_detect_sms_encoding_handles_mixed_case_gsm7_and_unicode(self):
        self.assertEqual(detect_sms_encoding("Hello parent, fee reminder 123!"), "GSM-7")
        self.assertEqual(detect_sms_encoding("Akwaaba 👋"), "UCS-2")
        self.assertEqual(sms_segment_count("Hello parent, fee reminder 123!"), 1)
        self.assertEqual(sms_segment_count("😀" * 36), 2)


class CoreEntitlementGateAndCapacityTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        User = get_user_model()
        self.admin_user = User.objects.create_user(
            username="school_admin",
            password="test-password-123",
            is_staff=True,
            is_active=True,
        )
        UserProfile.objects.update_or_create(
            user=self.admin_user,
            defaults={"role": StaffRole.ADMIN},
        )
        self.teacher_user = User.objects.create_user(
            username="school_teacher",
            password="test-password-123",
            is_staff=True,
            is_active=True,
        )
        UserProfile.objects.update_or_create(
            user=self.teacher_user,
            defaults={"role": StaffRole.TEACHER, "is_teacher": True},
        )

    def test_direct_url_gates_block_unentitled_paid_modules(self):
        guarded = [
            (views.house_list_view, "/houses/"),
            (views.conduct_list_view, "/conduct/"),
            (views.sick_bay_visits_view, "/operations/sick-bay/"),
            (views.gate_visitors_view, "/operations/gate/visitors/"),
            (views.dispute_cases_view, "/disputes/"),
            (views.sms_opt_out_view, "/reports/sms-opt-out/"),
            (views.whatsapp_inbox_view, "/whatsapp/inbox/"),
        ]
        with patch("tenancy.entitlements.feature_enabled", return_value=False):
            for view_func, path in guarded:
                req = self.factory.get(path)
                req.user = self.admin_user
                with self.subTest(path=path):
                    with self.assertRaises(PermissionDenied):
                        view_func(req)

    def test_daily_digest_requires_insights_reporting_entitlement(self):
        with patch("tenancy.entitlements.feature_enabled", return_value=False):
            self.assertEqual(generate_daily_boarding_digest(), 0)

    def test_school_billing_portal_restricts_non_admin_and_renders_for_admin(self):
        self.client.force_login(self.teacher_user)
        resp_forbidden = self.client.get(reverse("core:tenant_billing"))
        self.assertEqual(resp_forbidden.status_code, 403)

        self.client.force_login(self.admin_user)
        resp_ok = self.client.get(reverse("core:tenant_billing"))
        self.assertEqual(resp_ok.status_code, 200)
        self.assertContains(resp_ok, "Subscription, Capacity")

    def test_whatsapp_opt_out_keyword_does_not_raise_name_error(self):
        msg_type, reply, payload, needs_staff = _route_inbound_message(
            raw_text="STOP",
            selected_key="",
            is_first_inbound=False,
            guardian=None,
            students=[],
            sender_phone="+233240000001",
        )
        self.assertEqual(msg_type, "text")
        self.assertFalse(needs_staff)
        self.assertIn("opted out", reply.lower())

    @override_settings(TENANCY_ENABLED=True)
    def test_inactive_students_and_disabled_staff_excluded_from_capacity(self):
        year = AcademicYear.objects.create(
            name="2026/2027",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 7, 31),
            is_current=True,
        )
        AcademicTerm.objects.create(
            academic_year=year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=date(2026, 9, 1),
            end_date=date(2026, 12, 15),
            is_current=True,
        )
        programme = Programme.objects.create(name="General Science", code="SCI")
        house = House.objects.create(name="Unity House")

        with patch("tenancy.entitlements.quota_limit", return_value=1), patch(
            "tenancy.entitlements._subscription", return_value=None
        ):
            Student.objects.create(
                admission_no="ADM001",
                index_number="IDX001",
                full_name="Active Student",
                gender=Student.Gender.MALE,
                programme=programme,
                house=house,
                residency=Student.ResidencyStatus.DAY,
                status=Student.EnrollmentStatus.ENROLLED,
            )
            # Non-enrolled / graduated / transferred students do NOT count toward capacity
            for idx, st in enumerate(
                (
                    Student.EnrollmentStatus.GRADUATED,
                    Student.EnrollmentStatus.TRANSFERRED,
                    Student.EnrollmentStatus.WITHDRAWN,
                    Student.EnrollmentStatus.ARCHIVED,
                ),
                start=2,
            ):
                Student.objects.create(
                    admission_no=f"ADM00{idx}",
                    index_number=f"IDX00{idx}",
                    full_name=f"Inactive {st}",
                    gender=Student.Gender.MALE,
                    programme=programme,
                    house=house,
                    residency=Student.ResidencyStatus.DAY,
                    status=st,
                )
            with self.assertRaises(ValidationError):
                Student.objects.create(
                    admission_no="ADM999",
                    index_number="IDX999",
                    full_name="Over Cap Student",
                    gender="M",
                    programme=programme,
                    house=house,
                    residency=Student.ResidencyStatus.DAY,
                    status=Student.EnrollmentStatus.ENROLLED,
                )

        # Disabled staff account does not count toward active staff limit; reactivating hits limit
        User = get_user_model()
        with patch("tenancy.entitlements.quota_limit", return_value=2), patch(
            "tenancy.entitlements._subscription", return_value=None
        ):
            disabled_staff = User.objects.create_user(
                username="disabled_staff",
                password="test-password-123",
                is_staff=True,
                is_active=False,
            )
            disabled_staff.is_active = True
            with self.assertRaises(ValidationError):
                disabled_staff.save()

    def test_read_only_mode_blocks_mutations_and_basic_reports_allowed(self):
        from core.permissions import can_access_report_type

        # Read-only mode blocks mutating POST requests in core middleware
        self.client.force_login(self.admin_user)
        with patch("tenancy.entitlements.is_subscription_read_only", return_value=True):
            resp = self.client.post(reverse("core:configuration"), {"action": "noop"})
            self.assertEqual(resp.status_code, 403)
            get_resp = self.client.get(reverse("core:tenant_billing"))
            self.assertEqual(get_resp.status_code, 200)

        # Basic operational report remains accessible without insights_reporting; KPI requires it
        side_effect = lambda key, **_: key not in {"insights_reporting", "student_welfare"}
        with (
            patch("tenancy.entitlements.feature_enabled", side_effect=side_effect),
            patch("core.views.feature_enabled", side_effect=side_effect),
        ):
            self.assertTrue(can_access_report_type(self.admin_user, "housing"))
            self.assertFalse(can_access_report_type(self.admin_user, "boarding_kpi"))
            req = self.factory.get("/students/search/?mode=sick_bay&q=ab")
            req.user = self.admin_user
            with self.assertRaises(PermissionDenied):
                views.student_search_view(req)

    def test_api_capabilities_intersect_with_feature_flags(self):
        from core.api.auth import capabilities

        with patch("core.api.auth.feature_flags", return_value={"boarding_management": False, "movement_safety": False, "student_welfare": False}):
            caps = capabilities(self.admin_user)
            self.assertFalse(caps["exeats_view"])
            self.assertFalse(caps["roll_call"])
            self.assertFalse(caps["conduct"])
            self.assertTrue(caps["reports"])

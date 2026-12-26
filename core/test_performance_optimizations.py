"""Focused tests for Batch 1+ performance, caching, and request-path optimizations."""

import io
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from PIL import Image
from django.template.loader import render_to_string
from django.test import (
    RequestFactory,
    SimpleTestCase,
    TestCase,
    TransactionTestCase,
    override_settings,
)
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.auth_backends import PrefetchStaffAuthBackend
from core.context_processors import header_context, invalidate_header_context_cache
from core.models import (
    AcademicYear,
    ClassGroup,
    DisciplinaryRecord,
    Dormitory,
    DormitoryRoom,
    Exeat,
    ExeatMovement,
    ExeatReconciliation,
    GateDutyAssignment,
    House,
    HouseMaster,
    OperationalSettings,
    Programme,
    RollCallEntry,
    RollCallNotification,
    RollCallSession,
    SMSConfiguration,
    SMSDelivery,
    SchoolConfiguration,
    StaffRole,
    Student,
    UserProfile,
    WhatsAppConfiguration,
    WhatsAppDelivery,
    get_user_profile,
)
from core.permissions import get_house_scope
from core.testing import create_active_calendar
from schoolsystem.cache import make_tenant_cache_key


User = get_user_model()


class CacheKeyAndSessionSettingsTests(SimpleTestCase):
    def test_make_tenant_cache_key_isolates_tenant_keys_and_shares_platform_keys(self):
        with override_settings(TENANCY_ENABLED=True):
            with patch(
                "django_pgschemas.schema.get_current_schema",
                return_value=SimpleNamespace(schema_name="school_one"),
            ):
                tenant_key = make_tenant_cache_key("header_alerts:public:1", "pfx", 1)
                platform_key = make_tenant_cache_key("platform:domain:a.example", "pfx", 1)

            with patch(
                "django_pgschemas.schema.get_current_schema",
                return_value=SimpleNamespace(schema_name="school_two"),
            ):
                other_tenant_key = make_tenant_cache_key(
                    "header_alerts:public:1", "pfx", 1
                )
                other_platform_key = make_tenant_cache_key(
                    "platform:domain:a.example", "pfx", 1
                )

        self.assertEqual(tenant_key, "school_one:pfx:1:header_alerts:public:1")
        self.assertEqual(other_tenant_key, "school_two:pfx:1:header_alerts:public:1")
        self.assertNotEqual(tenant_key, other_tenant_key)
        self.assertEqual(platform_key, "pfx:1:platform:domain:a.example")
        self.assertEqual(platform_key, other_platform_key)

    def test_session_engine_defaults_to_db_with_locmem_and_cache_with_redis(self):
        expected = (
            "django.contrib.sessions.backends.cache"
            if "redis" in settings.CACHES["default"]["BACKEND"].lower()
            else "django.contrib.sessions.backends.db"
        )
        self.assertEqual(settings.SESSION_ENGINE, expected)

        locmem_backend = "django.core.cache.backends.locmem.LocMemCache"
        redis_backend = "django.core.cache.backends.redis.RedisCache"
        self.assertEqual(
            "django.contrib.sessions.backends.cache"
            if "redis" in locmem_backend.lower()
            else "django.contrib.sessions.backends.db",
            "django.contrib.sessions.backends.db",
        )
        self.assertEqual(
            "django.contrib.sessions.backends.cache"
            if "redis" in redis_backend.lower()
            else "django.contrib.sessions.backends.db",
            "django.contrib.sessions.backends.cache",
        )

    def test_pgschemas_limit_set_calls_defaults_to_true(self):
        self.assertTrue(settings.PGSCHEMAS_LIMIT_SET_CALLS)


class SingletonAndProfileCachingTests(TransactionTestCase):
    def tearDown(self):
        cache.clear()
        super().tearDown()

    def test_school_configuration_get_solo_caches_and_invalidates_on_mutations(self):
        cache.clear()
        SchoolConfiguration.objects.create(
            name="Perf Senior High",
            short_name="PSH",
            logo="school/logos/crest.png",
            address="10 Campus Way",
        )
        cache.clear()

        with self.assertNumQueries(1):
            first = SchoolConfiguration.get_solo()
        self.assertEqual(first.name, "Perf Senior High")
        self.assertEqual(first.logo.name, "school/logos/crest.png")

        with self.assertNumQueries(0):
            second = SchoolConfiguration.get_solo()
        self.assertEqual(second.name, "Perf Senior High")
        self.assertEqual(second.short_name, "PSH")
        self.assertEqual(second.logo.name, "school/logos/crest.png")
        self.assertEqual(second.logo.url, f"{settings.MEDIA_URL}school/logos/crest.png")

        first.name = "Updated Perf High"
        first.save()
        with self.assertNumQueries(1):
            refreshed = SchoolConfiguration.get_solo()
        self.assertEqual(refreshed.name, "Updated Perf High")

        SchoolConfiguration.objects.filter(pk=1).update(name="Bulk Updated High")
        with self.assertNumQueries(1):
            bulk_refreshed = SchoolConfiguration.get_solo()
        self.assertEqual(bulk_refreshed.name, "Bulk Updated High")

        SchoolConfiguration.objects.all().delete()
        with self.assertNumQueries(1):
            fallback = SchoolConfiguration.get_solo()
        self.assertIsNone(fallback.updated_at)

    def test_sms_configuration_is_enabled_caches_and_invalidates_on_mutations(self):
        cache.clear()
        with override_settings(SMS_ENABLED=True):
            with self.assertNumQueries(1):
                self.assertTrue(SMSConfiguration.is_enabled())
            with self.assertNumQueries(0):
                self.assertTrue(SMSConfiguration.is_enabled())

        with override_settings(SMS_ENABLED=False):
            with self.assertNumQueries(0):
                self.assertFalse(SMSConfiguration.is_enabled())

        config = SMSConfiguration.objects.create(enabled=True)
        with override_settings(SMS_ENABLED=False):
            with self.assertNumQueries(1):
                self.assertTrue(SMSConfiguration.is_enabled())
            with self.assertNumQueries(0):
                self.assertTrue(SMSConfiguration.is_enabled())

        config.enabled = False
        config.save()
        with override_settings(SMS_ENABLED=True):
            with self.assertNumQueries(1):
                self.assertFalse(SMSConfiguration.is_enabled())

        SMSConfiguration.objects.update(enabled=True)
        with self.assertNumQueries(1):
            self.assertTrue(SMSConfiguration.is_enabled())

        SMSConfiguration.objects.all().delete()
        with override_settings(SMS_ENABLED=False):
            with self.assertNumQueries(1):
                self.assertFalse(SMSConfiguration.is_enabled())

    def test_get_user_profile_memoizes_and_clears_on_profile_or_housemaster_save(self):
        user = User.objects.create_user(username="memo_user", password="password123")
        UserProfile.objects.update_or_create(
            user=user, defaults={"role": StaffRole.HOUSE_TUTOR}
        )
        fresh_user = User.objects.get(pk=user.pk)

        with self.assertNumQueries(2):
            resolved = get_user_profile(fresh_user)
        self.assertEqual(resolved.role, StaffRole.HOUSE_TUTOR)

        with self.assertNumQueries(0):
            cached = get_user_profile(fresh_user)
        self.assertIs(cached, resolved)

        resolved.user = fresh_user
        resolved.role = StaffRole.ADMIN
        resolved.save(update_fields=["role"])

        with self.assertNumQueries(1):
            refreshed = get_user_profile(fresh_user)
        self.assertEqual(refreshed.role, StaffRole.ADMIN)

        house = House.objects.create(name="Memo House")
        hm = HouseMaster.objects.create(
            user=fresh_user,
            full_name="Memo Master",
            staff_id="MEMO-001",
            phone_number="0240000001",
            house=house,
            is_senior_housemaster=False,
        )
        # Re-read profile after HouseMaster save syncs role
        UserProfile.objects.filter(user=fresh_user).update(role=StaffRole.UNASSIGNED)
        if hasattr(fresh_user, "_cached_user_profile"):
            delattr(fresh_user, "_cached_user_profile")
        get_user_profile(fresh_user)
        hm.is_senior_housemaster = True
        hm.save()
        updated_profile = get_user_profile(fresh_user)
        self.assertEqual(updated_profile.role, StaffRole.SENIOR_HOUSEMASTER)

    def test_operational_settings_get_solo_caches_and_invalidates_on_mutations(self):
        cache.clear()
        with self.assertNumQueries(1):
            default_settings = OperationalSettings.get_solo()
        self.assertEqual(default_settings.roll_call_timeout_minutes, 60)

        with self.assertNumQueries(0):
            cached_default = OperationalSettings.get_solo()
        self.assertEqual(cached_default.roll_call_timeout_minutes, 60)

        created = OperationalSettings.objects.create(roll_call_timeout_minutes=45)
        with self.assertNumQueries(1):
            loaded = OperationalSettings.get_solo()
        self.assertEqual(loaded.roll_call_timeout_minutes, 45)
        with self.assertNumQueries(0):
            self.assertEqual(
                OperationalSettings.get_solo().roll_call_timeout_minutes, 45
            )

        created.roll_call_timeout_minutes = 50
        created.save()
        with self.assertNumQueries(1):
            self.assertEqual(
                OperationalSettings.get_solo().roll_call_timeout_minutes, 50
            )

        OperationalSettings.objects.filter(pk=1).update(roll_call_timeout_minutes=55)
        with self.assertNumQueries(1):
            self.assertEqual(
                OperationalSettings.get_solo().roll_call_timeout_minutes, 55
            )

        OperationalSettings.objects.all().delete()
        with self.assertNumQueries(1):
            self.assertEqual(
                OperationalSettings.get_solo().roll_call_timeout_minutes, 60
            )

    def test_whatsapp_configuration_is_enabled_caches_and_invalidates_on_mutations(self):
        cache.clear()
        with override_settings(TENANCY_ENABLED=False):
            with self.assertNumQueries(1):
                self.assertFalse(WhatsAppConfiguration.is_enabled())
            with self.assertNumQueries(0):
                self.assertFalse(WhatsAppConfiguration.is_enabled())

            cfg = WhatsAppConfiguration.objects.create(enabled=True)
            with self.assertNumQueries(1):
                self.assertTrue(WhatsAppConfiguration.is_enabled())
            with self.assertNumQueries(0):
                self.assertTrue(WhatsAppConfiguration.is_enabled())

            cfg.enabled = False
            cfg.save()
            with self.assertNumQueries(1):
                self.assertFalse(WhatsAppConfiguration.is_enabled())

            WhatsAppConfiguration.objects.filter(pk=1).update(enabled=True)
            with self.assertNumQueries(1):
                self.assertTrue(WhatsAppConfiguration.is_enabled())

            WhatsAppConfiguration.objects.all().delete()
            with self.assertNumQueries(1):
                self.assertFalse(WhatsAppConfiguration.is_enabled())

    def test_prefetch_staff_auth_backend_loads_relations_in_one_query_and_clears_fields_cache(self):
        house = House.objects.create(name="Backend House")
        dorm = Dormitory.objects.create(
            house=house,
            name="Backend Dorm",
            gender=Dormitory.GenderBlock.MALE,
            capacity=20,
        )
        user = User.objects.create_user(username="backend_hm", password="password123")
        UserProfile.objects.update_or_create(
            user=user, defaults={"role": StaffRole.HOUSEMASTER}
        )
        HouseMaster.objects.create(
            user=user,
            full_name="Backend Master",
            staff_id="BACK-001",
            phone_number="0240000099",
            house=house,
            assigned_dormitory=dorm,
            is_senior_housemaster=False,
        )

        backend = PrefetchStaffAuthBackend()
        with self.assertNumQueries(1):
            loaded_user = backend.get_user(user.pk)

        self.assertIsNotNone(loaded_user)
        with self.assertNumQueries(0):
            profile = get_user_profile(loaded_user)
            scope = get_house_scope(loaded_user)
        self.assertEqual(profile.role, StaffRole.HOUSEMASTER)
        self.assertEqual(scope, house)

        loaded_user.housemaster.is_senior_housemaster = True
        loaded_user.housemaster.save()
        self.assertNotIn("profile", loaded_user._state.fields_cache)
        self.assertNotIn("housemaster", loaded_user._state.fields_cache)
        self.assertEqual(
            get_user_profile(loaded_user).role, StaffRole.SENIOR_HOUSEMASTER
        )


class HeaderContextAndGlobalSearchTests(TransactionTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.house = House.objects.create(name="Cache House")
        self.admin = User.objects.create_superuser(
            username="header_perf_admin",
            password="password123",
        )
        UserProfile.objects.update_or_create(
            user=self.admin, defaults={"role": StaffRole.ADMIN}
        )

    def tearDown(self):
        cache.clear()
        super().tearDown()

    def test_header_context_short_circuits_on_htmx_partial_but_keeps_permissions(self):
        rf = RequestFactory()
        partial_req = rf.get("/", HTTP_HX_REQUEST="true")
        partial_req.user = User.objects.get(pk=self.admin.pk)

        with patch("core.context_processors.SchoolConfiguration.get_solo") as get_solo, patch(
            "core.context_processors.SMSConfiguration.is_enabled"
        ) as sms_enabled:
            ctx_first = header_context(partial_req)
            with self.assertNumQueries(0):
                ctx_second = header_context(partial_req)

        get_solo.assert_not_called()
        sms_enabled.assert_not_called()
        self.assertEqual(ctx_first["sidebar_houses"], [])
        self.assertEqual(ctx_first["notifications"], [])
        self.assertEqual(ctx_first["notification_count"], 0)
        self.assertTrue(ctx_first["can_view_student_records"])
        self.assertTrue(ctx_first["can_create_exeat"])
        self.assertTrue(ctx_first["can_view_config_audit"])
        self.assertEqual(ctx_second["user_profile"].role, StaffRole.ADMIN)

    def test_header_context_caches_sidebar_houses_and_invalidates_on_house_or_header_reset(self):
        rf = RequestFactory()
        full_req = rf.get("/")
        full_req.user = User.objects.get(pk=self.admin.pk)

        ctx1 = header_context(full_req)
        self.assertEqual([h.name for h in ctx1["sidebar_houses"]], ["Cache House"])
        self.assertIsNotNone(cache.get("sidebar_houses:public"))

        # Second full-page render should hit cached sidebar_houses and header_alerts
        full_req_2 = rf.get("/")
        full_req_2.user = User.objects.get(pk=self.admin.pk)
        # Warm SchoolConfiguration & SMSConfiguration first so only profile+housemaster run
        SchoolConfiguration.get_solo()
        SMSConfiguration.is_enabled()
        with self.assertNumQueries(2):
            ctx2 = header_context(full_req_2)
        self.assertEqual([h.name for h in ctx2["sidebar_houses"]], ["Cache House"])

        invalidate_header_context_cache(self.admin.pk, request=full_req)
        self.assertIsNone(cache.get("sidebar_houses:public"))

        House.objects.create(name="Second House")
        self.assertIsNone(cache.get("sidebar_houses:public"))
        full_req_3 = rf.get("/")
        full_req_3.user = User.objects.get(pk=self.admin.pk)
        ctx3 = header_context(full_req_3)
        self.assertEqual(
            [h.name for h in ctx3["sidebar_houses"]],
            ["Cache House", "Second House"],
        )

    def test_global_search_uses_350ms_debounce_and_hx_sync_replace(self):
        rendered = render_to_string("components/global_search.html", {})
        self.assertIn("delay:350ms", rendered)
        self.assertIn('hx-sync="this:replace"', rendered)


class DashboardAndViewQueryCollapseTests(TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        _, self.term = create_active_calendar()
        self.programme = Programme.objects.create(name="Science", code="SCI")
        self.house = House.objects.create(name="North House")
        self.other_house = House.objects.create(name="South House")
        self.dorm = Dormitory.objects.create(
            house=self.house,
            name="North Block A",
            gender=Dormitory.GenderBlock.MALE,
            capacity=30,
        )
        self.room = DormitoryRoom.objects.create(
            dormitory=self.dorm,
            name="Room 1",
            capacity=10,
        )
        self.admin = User.objects.create_superuser(
            username="batch2_admin",
            password="password123",
        )
        UserProfile.objects.update_or_create(
            user=self.admin, defaults={"role": StaffRole.ADMIN}
        )
        self.approver = HouseMaster.objects.create(
            full_name="Senior Master",
            staff_id="B2-SM-01",
            phone_number="0240000010",
            is_senior_housemaster=True,
        )

        # 4 boarders (1 placed, 1 missing bed, 1 missing room, 1 missing dorm) + 1 day student
        self.placed_boarder = Student.objects.create(
            admission_no="B2-001",
            index_number="IDX-B2-001",
            full_name="Kwame Placed",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dorm,
            room=self.room,
            bed_number=1,
            residency=Student.ResidencyStatus.BOARDING,
        )
        Student.objects.create(
            admission_no="B2-002",
            index_number="IDX-B2-002",
            full_name="Kofi NoBed",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dorm,
            room=self.room,
            bed_number=None,
            residency=Student.ResidencyStatus.BOARDING,
        )
        Student.objects.create(
            admission_no="B2-003",
            index_number="IDX-B2-003",
            full_name="Kojo NoRoom",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dorm,
            room=None,
            residency=Student.ResidencyStatus.BOARDING,
        )
        no_dorm = Student.objects.create(
            admission_no="B2-004",
            index_number="IDX-B2-004",
            full_name="Yaw NoDorm",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dorm,
            room=None,
            residency=Student.ResidencyStatus.BOARDING,
        )
        Student.objects.filter(pk=no_dorm.pk).update(dormitory=None, room=None, bed_number=None)
        Student.objects.create(
            admission_no="B2-005",
            index_number="IDX-B2-005",
            full_name="Ama DayStudent",
            gender=Student.Gender.FEMALE,
            programme=self.programme,
            house=self.other_house,
            residency=Student.ResidencyStatus.DAY,
        )

        now = timezone.now()
        Exeat.objects.create(
            student=self.placed_boarder,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.MEDICAL,
            expected_departure=now + timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=3),
            destination="Clinic",
            reason="Checkup",
            status=Exeat.Status.PENDING,
        )
        overdue_exeat = Exeat.objects.create(
            student=Student.objects.get(admission_no="B2-002"),
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(hours=5),
            expected_return=now - timezone.timedelta(hours=1),
            destination="Market",
            reason="Supplies",
            status=Exeat.Status.APPROVED,
            approved_by=self.approver,
        )
        ExeatMovement.objects.create(
            exeat=overdue_exeat,
            actual_departure=now - timezone.timedelta(hours=4),
        )
        reconciled_exeat = Exeat.objects.create(
            student=Student.objects.get(admission_no="B2-003"),
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.WEEKEND,
            expected_departure=now - timezone.timedelta(hours=2),
            expected_return=now + timezone.timedelta(hours=6),
            destination="Home",
            reason="Family",
            status=Exeat.Status.APPROVED,
            approved_by=self.approver,
        )
        ExeatReconciliation.objects.create(
            exeat=reconciled_exeat,
            outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
            actual_departure=now - timezone.timedelta(hours=1),
            reason="Departed during gate check",
            reconciled_by=self.admin,
        )

    def tearDown(self):
        cache.clear()
        super().tearDown()

    def test_dashboard_view_aggregate_metrics_match_exact_counts(self):
        self.client.force_login(self.admin)
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(reverse("core:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["total_boarders"], 4)
        self.assertEqual(response.context["day_students_count"], 1)
        self.assertEqual(response.context["total_students"], 5)
        self.assertEqual(response.context["unassigned_dorm_count"], 1)
        self.assertEqual(response.context["unassigned_room_count"], 1)
        self.assertEqual(response.context["unassigned_bed_count"], 1)
        self.assertEqual(response.context["unassigned_placement_count"], 3)
        self.assertEqual(response.context["housed_boarders"], 1)
        self.assertEqual(response.context["pending_exeats"], 1)
        self.assertEqual(response.context["active_out"], 2)
        self.assertEqual(response.context["overdue_count"], 1)
        self.assertEqual(len(response.context["overdue_students"]), 1)
        # The medical request is still pending, so nobody is out on medical leave.
        self.assertEqual(response.context["medical_exeats_count"], 0)
        self.assertEqual(response.context["town_exeats_count"], 1)
        self.assertEqual(response.context["weekend_exeats_count"], 1)
        self.assertLessEqual(len(ctx), 30)

    def test_dashboard_exeat_type_counts_only_include_students_who_are_out(self):
        pending_medical = Exeat.objects.get(exeat_type=Exeat.ExeatType.MEDICAL)
        out_town = Exeat.objects.get(exeat_type=Exeat.ExeatType.TOWN)
        out_weekend = Exeat.objects.get(exeat_type=Exeat.ExeatType.WEEKEND)
        now = timezone.now()
        Exeat.objects.filter(pk=pending_medical.pk).update(
            status=Exeat.Status.REJECTED
        )
        Exeat.objects.filter(pk=out_weekend.pk).update(status=Exeat.Status.CANCELLED)
        ExeatMovement.objects.filter(exeat=out_town).update(actual_return=now)
        self.client.force_login(self.admin)

        response = self.client.get(reverse("core:dashboard"))

        self.assertEqual(response.context["active_out"], 0)
        self.assertEqual(response.context["medical_exeats_count"], 0)
        self.assertEqual(response.context["town_exeats_count"], 0)
        self.assertEqual(response.context["weekend_exeats_count"], 0)

        Exeat.objects.filter(pk=pending_medical.pk).update(
            status=Exeat.Status.APPROVED
        )
        pending_medical.refresh_from_db()
        ExeatMovement.objects.create(exeat=pending_medical, actual_departure=now)

        response = self.client.get(reverse("core:dashboard"))

        self.assertEqual(response.context["active_out"], 1)
        self.assertEqual(response.context["medical_exeats_count"], 1)
        self.assertContains(response, "Out on medical leave")

    def test_exeat_list_htmx_skips_houses_and_chip_queries(self):
        self.client.force_login(self.admin)
        with CaptureQueriesContext(connection) as full_ctx:
            full_res = self.client.get(reverse("core:exeat_list"))
        self.assertEqual(full_res.status_code, 200)
        self.assertEqual(full_res.context["count_pending_global"], 1)
        self.assertEqual(full_res.context["count_active_out"], 2)
        self.assertEqual(full_res.context["count_overdue"], 1)

        with CaptureQueriesContext(connection) as htmx_ctx:
            htmx_res = self.client.get(
                reverse("core:exeat_list"),
                {"type": Exeat.ExeatType.MEDICAL},
                HTTP_HX_REQUEST="true",
            )
        self.assertEqual(htmx_res.status_code, 200)
        self.assertEqual(htmx_res.context["houses"], [])
        self.assertEqual(htmx_res.context["total_count"], 1)
        self.assertLess(len(htmx_ctx), len(full_ctx))

    def test_student_registry_htmx_skips_filter_option_queries_and_keeps_uuid_filter(self):
        self.client.force_login(self.admin)
        with CaptureQueriesContext(connection) as full_ctx:
            full_res = self.client.get(reverse("core:student_registry"))
        self.assertEqual(full_res.status_code, 200)
        self.assertIn("house", full_res.context["filter_options"])

        with CaptureQueriesContext(connection) as htmx_ctx:
            htmx_res = self.client.get(
                reverse("core:student_registry"),
                {"house": str(self.other_house.pk)},
                HTTP_HX_REQUEST="true",
            )
        self.assertEqual(htmx_res.status_code, 200)
        self.assertEqual(htmx_res.context["filter_options"], {})
        self.assertEqual(
            [s.admission_no for s in htmx_res.context["students_page"]],
            ["B2-005"],
        )
        self.assertLess(len(htmx_ctx), len(full_ctx))


class DatabaseIndexesTests(SimpleTestCase):
    def test_performance_indexes_are_registered_on_models(self):
        student_indexes = {idx.name for idx in Student._meta.indexes}
        self.assertTrue(
            {
                "core_student_residency_status",
                "core_student_house_res_status",
                "core_student_full_name",
            }.issubset(student_indexes)
        )
        exeat_indexes = {idx.name for idx in Exeat._meta.indexes}
        self.assertTrue(
            {"core_exeat_created_at_desc", "core_exeat_student_status"}.issubset(
                exeat_indexes
            )
        )
        movement_indexes = {idx.name for idx in ExeatMovement._meta.indexes}
        self.assertIn("core_exeatmov_currently_out", movement_indexes)
        disc_indexes = {idx.name for idx in DisciplinaryRecord._meta.indexes}
        self.assertIn("core_disc_sev_corr_created", disc_indexes)
        recon_indexes = {idx.name for idx in ExeatReconciliation._meta.indexes}
        self.assertIn("core_exeatrecon_currently_out", recon_indexes)
        gate_duty_indexes = {idx.name for idx in GateDutyAssignment._meta.indexes}
        self.assertIn("core_gateduty_user_active", gate_duty_indexes)
        sms_indexes = {idx.name for idx in SMSDelivery._meta.indexes}
        self.assertIn("core_smsdeliv_status_created", sms_indexes)
        rc_session_indexes = {idx.name for idx in RollCallSession._meta.indexes}
        self.assertIn("core_rcsess_status_date", rc_session_indexes)
        rc_notif_indexes = {idx.name for idx in RollCallNotification._meta.indexes}
        self.assertIn("core_rcnotif_user_read", rc_notif_indexes)
        rc_entry_indexes = {idx.name for idx in RollCallEntry._meta.indexes}
        self.assertIn("core_rcentry_session_status", rc_entry_indexes)


class StudentPhotoOptimizationTests(TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.programme = Programme.objects.create(name="Arts", code="ART")
        self.house = House.objects.create(name="Photo House")
        self.admin = User.objects.create_superuser(
            username="photo_perf_admin",
            password="password123",
        )
        UserProfile.objects.update_or_create(
            user=self.admin, defaults={"role": StaffRole.ADMIN}
        )

    def tearDown(self):
        cache.clear()
        super().tearDown()

    def test_upload_downscales_large_portrait_and_serves_thumbnail_with_no_store(self):
        # Create a noisy 2000x1500 image so uncompressed/high-res payload is large
        source = Image.effect_noise((2000, 1500), 50).convert("RGB")
        buf = io.BytesIO()
        source.save(buf, format="JPEG", quality=98)
        raw_bytes = buf.getvalue()

        with tempfile.TemporaryDirectory() as photo_root:
            with override_settings(PRIVATE_STUDENT_PHOTO_ROOT=Path(photo_root)):
                student = Student.objects.create(
                    admission_no="PH-001",
                    index_number="IDX-PH-001",
                    full_name="Ama Portrait",
                    gender=Student.Gender.FEMALE,
                    programme=self.programme,
                    house=self.house,
                    residency=Student.ResidencyStatus.DAY,
                    photo=SimpleUploadedFile(
                        "portrait_big.jpg",
                        raw_bytes,
                        content_type="image/jpeg",
                    ),
                )
                saved_path = Path(photo_root) / student.photo.name
                self.assertTrue(saved_path.exists())
                saved_size = saved_path.stat().st_size
                self.assertLess(saved_size, len(raw_bytes))
                with Image.open(saved_path) as saved_img:
                    self.assertLessEqual(max(saved_img.size), 800)

                self.client.force_login(self.admin)
                thumb_res = self.client.get(
                    f"{reverse('core:student_photo', args=[student.pk])}?size=thumb"
                )
                self.assertEqual(thumb_res.status_code, 200)
                self.assertIn("no-store", thumb_res["Cache-Control"])
                self.assertEqual(thumb_res["X-Content-Type-Options"], "nosniff")
                self.assertEqual(thumb_res["Content-Type"], "image/jpeg")
                with Image.open(io.BytesIO(thumb_res.content)) as thumb_img:
                    self.assertLessEqual(thumb_img.width, 160)
                    self.assertLessEqual(thumb_img.height, 160)

    def test_pwa_service_worker_precaches_core_shell_assets(self):
        response = self.client.get(reverse("core:pwa_service_worker"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertIn("shs-boarding-static-v4", body)
        self.assertIn("url.pathname.startsWith('/static/')", body)
        self.assertNotIn("OFFLINE_PRINT_PATHS", body)
        self.assertIn("PRECACHE_ASSETS", body)
        self.assertIn("output.css", body)
        self.assertIn("htmx.min.js", body)
        self.assertIn("alpine.min.js", body)


class EagerSMSDeferralTests(TestCase):
    def setUp(self):
        super().setUp()
        from core.models import Guardian, SMSDelivery

        self.SMSDelivery = SMSDelivery
        _, self.term = create_active_calendar()
        self.programme = Programme.objects.create(name="Business", code="BUS")
        self.house = House.objects.create(name="SMS House")
        self.dorm = Dormitory.objects.create(
            house=self.house,
            name="SMS Block A",
            gender=Dormitory.GenderBlock.MALE,
            capacity=20,
        )
        self.guardian = Guardian.objects.create(
            full_name="Akua Guardian",
            phone_number="+233240000123",
        )
        self.student = Student.objects.create(
            admission_no="SMS-PERF-01",
            index_number="IDX-SMS-01",
            full_name="Kwabena SMS",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dorm,
            guardian=self.guardian,
            residency=Student.ResidencyStatus.BOARDING,
        )
        now = timezone.now()
        self.exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=4),
            destination="Town",
            reason="Books",
            status=Exeat.Status.PENDING,
        )

    @override_settings(
        TENANCY_ENABLED=False,
        BACKGROUND_JOBS_ENABLED=False,
        CELERY_TASK_ALWAYS_EAGER=True,
        SMS_DEFER_DISPATCH_IN_EAGER_MODE=True,
    )
    @patch("core.tasks.send_sms_delivery_task.delay")
    def test_defer_flag_skips_inline_send_in_web_requests_unless_forced(self, mock_delay):
        from core.services.sms import enqueue_sms_delivery_task

        enqueue_sms_delivery_task("00000000-0000-0000-0000-000000000001")
        mock_delay.assert_not_called()

        enqueue_sms_delivery_task(
            "00000000-0000-0000-0000-000000000001",
            force_immediate=True,
        )
        mock_delay.assert_called_once_with("00000000-0000-0000-0000-000000000001")

    @override_settings(
        TENANCY_ENABLED=False,
        BACKGROUND_JOBS_ENABLED=False,
        CELERY_TASK_ALWAYS_EAGER=True,
        SMS_DEFER_DISPATCH_IN_EAGER_MODE=False,
    )
    @patch("core.tasks.send_sms_delivery_task.delay")
    def test_default_false_preserves_immediate_eager_dispatch(self, mock_delay):
        from core.services.sms import enqueue_sms_delivery_task

        enqueue_sms_delivery_task("00000000-0000-0000-0000-000000000002")
        mock_delay.assert_called_once_with("00000000-0000-0000-0000-000000000002")

    @override_settings(
        TENANCY_ENABLED=False,
        BACKGROUND_JOBS_ENABLED=False,
        CELERY_TASK_ALWAYS_EAGER=True,
        SMS_DEFER_DISPATCH_IN_EAGER_MODE=True,
        SMS_ENABLED=True,
    )
    def test_cron_dispatcher_still_sends_queued_sms_when_defer_is_enabled(self):
        from core.tasks import dispatch_queued_sms_deliveries

        def _fake_send_sms(phone_number, message, *, delivery_id=None):
            if delivery_id:
                self.SMSDelivery.objects.filter(pk=delivery_id).update(
                    provider_reference="mock-provider-ref"
                )
            return True

        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        delivery = self.SMSDelivery.objects.create(
            exeat=self.exeat,
            event_type=self.SMSDelivery.EventType.APPROVED,
            recipient_name="Akua Guardian",
            phone_number="+233240000123",
            message="Pass approved",
            status=self.SMSDelivery.Status.QUEUED,
            dedupe_key=f"defer-cron:{self.exeat.pk}",
        )

        with patch("core.services.sms.send_sms", side_effect=_fake_send_sms) as mock_send_sms:
            dispatched = dispatch_queued_sms_deliveries.run()
        self.assertEqual(dispatched, 1)
        mock_send_sms.assert_called_once()
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, self.SMSDelivery.Status.SENT)


class EagerWhatsAppDeferralTests(TestCase):
    def setUp(self):
        super().setUp()
        _, self.term = create_active_calendar()
        self.programme = Programme.objects.create(name="Home Economics", code="HEC")
        self.house = House.objects.create(name="WA House")
        self.dorm = Dormitory.objects.create(
            house=self.house,
            name="WA Block A",
            gender=Dormitory.GenderBlock.FEMALE,
            capacity=20,
        )
        self.student = Student.objects.create(
            admission_no="WA-PERF-01",
            index_number="IDX-WA-01",
            full_name="Yaa WhatsApp",
            gender=Student.Gender.FEMALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dorm,
            residency=Student.ResidencyStatus.BOARDING,
        )
        now = timezone.now()
        self.exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=4),
            destination="Town",
            reason="Errand",
            status=Exeat.Status.PENDING,
        )

    @override_settings(
        TENANCY_ENABLED=False,
        BACKGROUND_JOBS_ENABLED=False,
        CELERY_TASK_ALWAYS_EAGER=True,
        SMS_DEFER_DISPATCH_IN_EAGER_MODE=True,
    )
    @patch("core.tasks.send_whatsapp_delivery_task.apply_async")
    def test_defer_flag_skips_inline_whatsapp_send_in_eager_mode(self, mock_apply_async):
        from core.services.whatsapp import _enqueue_delivery

        with self.captureOnCommitCallbacks(execute=True):
            delivery, created = _enqueue_delivery(
                exeat=self.exeat,
                event_type=WhatsAppDelivery.EventType.APPROVED,
                recipient_name="Guardian",
                phone_number="+233240000124",
                template_name="school_exeat_update",
                parameters=["Guardian", "Yaa WhatsApp", "approved", self.exeat.exeat_number, "12:00"],
                dedupe_key=f"wa-defer-true:{self.exeat.pk}",
            )

        self.assertTrue(created)
        self.assertEqual(delivery.status, WhatsAppDelivery.Status.QUEUED)
        mock_apply_async.assert_not_called()

    @override_settings(
        TENANCY_ENABLED=False,
        BACKGROUND_JOBS_ENABLED=False,
        CELERY_TASK_ALWAYS_EAGER=True,
        SMS_DEFER_DISPATCH_IN_EAGER_MODE=False,
    )
    @patch("core.tasks.send_whatsapp_delivery_task.apply_async")
    def test_default_false_dispatches_whatsapp_immediately_in_eager_mode(self, mock_apply_async):
        from core.services.whatsapp import _enqueue_delivery

        with self.captureOnCommitCallbacks(execute=True):
            delivery, created = _enqueue_delivery(
                exeat=self.exeat,
                event_type=WhatsAppDelivery.EventType.APPROVED,
                recipient_name="Guardian",
                phone_number="+233240000125",
                template_name="school_exeat_update",
                parameters=["Guardian", "Yaa WhatsApp", "approved", self.exeat.exeat_number, "12:00"],
                dedupe_key=f"wa-defer-false:{self.exeat.pk}",
            )

        self.assertTrue(created)
        mock_apply_async.assert_called_once_with(
            args=[str(delivery.pk)],
            kwargs={"tenant_schema": None},
        )


class Batch6ViewOptimizationTests(TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        SchoolConfiguration.objects.update_or_create(
            pk=1,
            defaults={"name": "Batch 6 Senior High", "short_name": "B6H"},
        )
        today = timezone.localdate()
        self.year, self.term = create_active_calendar(
            start_date=today - timezone.timedelta(days=30),
            end_date=today + timezone.timedelta(days=270),
        )
        self.programme = Programme.objects.create(name="General Science", code="GSC")
        self.classgroups = [
            ClassGroup.objects.create(name="1S1", programme=self.programme),
            ClassGroup.objects.create(name="2S1", programme=self.programme),
        ]
        self.houses = []
        self.dorms = []
        for idx in range(4):
            house = House.objects.create(
                name=f"Batch6 House {idx + 1}", display_order=idx + 1
            )
            self.houses.append(house)
            for label, gender in (
                ("Boys", Dormitory.GenderBlock.MALE),
                ("Girls", Dormitory.GenderBlock.FEMALE),
            ):
                self.dorms.append(
                    Dormitory.objects.create(
                        house=house,
                        name=f"{label} Block {idx + 1}",
                        gender=gender,
                        capacity=20,
                    )
                )
        self.room = DormitoryRoom.objects.create(
            dormitory=self.dorms[0], name="B6 Room 1", capacity=10
        )
        self.admin = User.objects.create_superuser(
            username="b6_perf_admin",
            password="password123",
        )
        UserProfile.objects.update_or_create(
            user=self.admin, defaults={"role": StaffRole.ADMIN}
        )
        self.student = Student.objects.create(
            admission_no="B6-001",
            index_number="IDX-B6-001",
            full_name="Kojo Batch",
            gender=Student.Gender.MALE,
            programme=self.programme,
            class_group=self.classgroups[0],
            house=self.houses[0],
            dormitory=self.dorms[0],
            room=self.room,
            bed_number=1,
            residency=Student.ResidencyStatus.BOARDING,
        )
        DisciplinaryRecord.objects.create(
            student=self.student,
            academic_term=self.term,
            offense="Late return",
            description="Arrived past curfew",
            severity=DisciplinaryRecord.Severity.MAJOR,
            action_taken="Warning",
        )
        DisciplinaryRecord.objects.create(
            student=self.student,
            academic_term=self.term,
            offense="Uniform breach",
            description="Improper attire",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Caution",
        )
        now = timezone.now()
        self.exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=5),
            destination="Town",
            reason="Books",
            status=Exeat.Status.PENDING,
        )

    def tearDown(self):
        cache.clear()
        super().tearDown()

    def test_configuration_hub_avoids_house_n_plus_1_and_htmx_classgroups_short_circuits(self):
        cache.clear()
        self.client.force_login(self.admin)
        with CaptureQueriesContext(connection) as full_ctx:
            full_res = self.client.get(reverse("core:configuration"))

        self.assertEqual(full_res.status_code, 200)
        from_house_queries = [
            q["sql"] for q in full_ctx if 'FROM "core_house"' in q["sql"]
        ]
        self.assertLessEqual(len(from_house_queries), 2)
        expected_label = (
            f"{self.houses[0].name} \u2014 {self.dorms[0].name} "
            f"({self.dorms[0].get_gender_display()})"
        )
        self.assertContains(full_res, expected_label)

        with CaptureQueriesContext(connection) as htmx_ctx:
            htmx_res = self.client.get(
                reverse("core:configuration"),
                HTTP_HX_REQUEST="true",
                HTTP_HX_TARGET="div#structure-panel-classgroups",
            )
        self.assertEqual(htmx_res.status_code, 200)
        self.assertIn('id="structure-panel-classgroups"', htmx_res.content.decode("utf-8"))
        self.assertLessEqual(len(htmx_ctx), 10)
        self.assertLess(len(htmx_ctx), len(full_ctx))

    def test_boarding_kpi_pack_query_ceiling_and_accuracy(self):
        from core.services.reports import get_boarding_kpi_pack

        with CaptureQueriesContext(connection) as ctx:
            pack = get_boarding_kpi_pack(term=self.term)

        self.assertLessEqual(len(ctx), 10)
        tiles = {label: val for label, val, _ in pack["kpi_tiles"]}
        self.assertEqual(tiles["Boarders"], 1)
        self.assertEqual(tiles["Configured beds"], 160)
        self.assertEqual(tiles["Active incidents"], 2)
        self.assertEqual(tiles["Students with incidents"], 1)

    def test_reports_dashboard_full_and_htmx_skip_get_dashboard_metrics(self):
        self.client.force_login(self.admin)
        with patch("core.services.reports.get_dashboard_metrics") as mock_metrics:
            housing_res = self.client.get(reverse("core:reports"), {"report": "housing"})
            discipline_res = self.client.get(
                reverse("core:reports"), {"report": "discipline"}
            )
            htmx_res = self.client.get(
                reverse("core:reports"),
                {"report": "housing"},
                HTTP_HX_REQUEST="true",
            )

        mock_metrics.assert_not_called()
        self.assertEqual(housing_res.status_code, 200)
        self.assertEqual(discipline_res.status_code, 200)
        self.assertEqual(htmx_res.status_code, 200)
        self.assertEqual(housing_res.context["metrics"]["total_boarders"], 0)
        self.assertEqual(housing_res.context["metrics"]["current_term"], self.term)
        self.assertEqual(discipline_res.context["metrics"]["total_boarders"], 1)
        self.assertEqual(discipline_res.context["metrics"]["current_term"], self.term)
        self.assertEqual(htmx_res.context["metrics"]["total_boarders"], 0)
        self.assertIsNone(htmx_res.context["metrics"]["current_term"])

    def test_gate_officer_personal_stats_year_boundary_and_dashboard_render(self):
        from core.services.gate_movements import get_gate_officer_personal_stats

        today = timezone.localdate()
        prev_year = AcademicYear.objects.create(
            start_date=today - timezone.timedelta(days=400),
            end_date=today - timezone.timedelta(days=31),
            is_current=False,
        )
        officer = User.objects.create_user(
            username="b6_gate_officer", password="password123"
        )
        UserProfile.objects.update_or_create(
            user=officer, defaults={"role": StaffRole.GATE_OFFICER}
        )
        other_officer = User.objects.create_user(
            username="b6_other_gate", password="password123"
        )
        approver = HouseMaster.objects.create(
            full_name="Gate Year Approver",
            staff_id="B6-GATE-APPROVER",
            phone_number="0240000188",
            house=self.houses[0],
        )
        now = timezone.now()
        past_dep = now - timezone.timedelta(days=60)

        ex1 = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=past_dep,
            expected_return=now - timezone.timedelta(days=59),
            destination="Market",
            reason="Supplies",
            status=Exeat.Status.APPROVED,
            approved_by=approver,
        )
        ExeatMovement.objects.create(
            exeat=ex1,
            actual_departure=past_dep,
            departure_recorded_by_user=officer,
            actual_return=now,
            return_recorded_by_user=officer,
        )
        ex2 = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=past_dep,
            expected_return=now - timezone.timedelta(days=58),
            destination="Clinic",
            reason="Checkup",
            status=Exeat.Status.APPROVED,
            approved_by=approver,
        )
        ExeatMovement.objects.create(
            exeat=ex2,
            actual_departure=past_dep,
            departure_recorded_by_user=other_officer,
            actual_return=now,
            return_recorded_by_user=officer,
        )

        stats = get_gate_officer_personal_stats(officer, self.year)
        self.assertEqual(stats["departures_count"], 0)
        self.assertEqual(stats["returns_count"], 2)
        self.assertEqual(stats["total_movements"], 2)
        self.assertNotEqual(prev_year.pk, self.year.pk)

        self.client.force_login(officer)
        res = self.client.get(reverse("core:gate_dashboard"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.context["today_returns"], 2)
        self.assertEqual(res.context["today_departures"], 0)

    def test_conduct_list_htmx_skips_dropdowns_and_keeps_oob_stats(self):
        self.client.force_login(self.admin)
        with CaptureQueriesContext(connection) as full_ctx:
            full_res = self.client.get(reverse("core:conduct_list"))
        self.assertEqual(full_res.status_code, 200)
        self.assertEqual(full_res.context["total_incidents"], 2)

        with CaptureQueriesContext(connection) as htmx_ctx:
            htmx_res = self.client.get(
                reverse("core:conduct_list"),
                {"severity": DisciplinaryRecord.Severity.MAJOR},
                HTTP_HX_REQUEST="true",
            )
        self.assertEqual(htmx_res.status_code, 200)
        self.assertEqual(htmx_res.context["houses"], [])
        self.assertEqual(htmx_res.context["academic_years"], [])
        self.assertEqual(htmx_res.context["total_incidents"], 2)
        self.assertEqual(htmx_res.context["major_count"], 1)
        self.assertIn('id="conduct-stats"', htmx_res.content.decode("utf-8"))
        self.assertLess(len(htmx_ctx), len(full_ctx))

    def test_pwa_manifest_uses_cached_solo_and_public_cache_control(self):
        cache.clear()
        with self.captureOnCommitCallbacks(execute=True):
            SchoolConfiguration.get_solo()
        with self.assertNumQueries(0):
            res = self.client.get(reverse("core:pwa_manifest"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res["Cache-Control"], "private, max-age=3600")
        self.assertEqual(res.json()["short_name"], "B6H")

    def test_exeat_detail_skips_redundant_update_when_policy_unchanged(self):
        self.client.force_login(self.admin)
        url = reverse("core:exeat_detail", args=[self.exeat.pk])
        first_res = self.client.get(url)
        self.assertEqual(first_res.status_code, 200)

        with CaptureQueriesContext(connection) as second_ctx:
            second_res = self.client.get(url)
        self.assertEqual(second_res.status_code, 200)
        exeat_updates = [
            q["sql"]
            for q in second_ctx
            if q["sql"].lstrip().upper().startswith('UPDATE "CORE_EXEAT"')
        ]
        self.assertEqual(exeat_updates, [])

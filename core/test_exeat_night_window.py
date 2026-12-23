from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core.forms import ExeatDateTimeField, ExeatRequestForm
from core.models import (
    Dormitory,
    Exeat,
    House,
    HouseMaster,
    Programme,
    SchoolConfiguration,
    Student,
)
from core.services.exeat_times import exeat_window_label, in_allowed_exeat_window
from core.services.gate_movements import record_gate_departure, record_gate_return
from core.testing import create_active_calendar


@override_settings(
    EXEAT_TIME_ZONE="UTC",
    EXEAT_ALLOWED_START_HOUR=5,
    EXEAT_ALLOWED_END_HOUR=18,
)
class ExeatNightWindowValidationTests(SimpleTestCase):
    def test_allowed_window_includes_start_and_excludes_end(self):
        zone = ZoneInfo("UTC")

        self.assertFalse(
            in_allowed_exeat_window(datetime(2026, 6, 1, 4, 59, tzinfo=zone))
        )
        self.assertTrue(
            in_allowed_exeat_window(datetime(2026, 6, 1, 5, 0, tzinfo=zone))
        )
        self.assertTrue(
            in_allowed_exeat_window(datetime(2026, 6, 1, 17, 59, tzinfo=zone))
        )
        self.assertFalse(
            in_allowed_exeat_window(datetime(2026, 6, 1, 18, 0, tzinfo=zone))
        )
        self.assertFalse(
            in_allowed_exeat_window(datetime(2026, 6, 1, 23, 10, tzinfo=zone))
        )

    def test_schedule_model_validation_rejects_night_times(self):
        exeat = Exeat(
            expected_departure=datetime(2026, 6, 1, 4, 59, tzinfo=ZoneInfo("UTC")),
            expected_return=datetime(2026, 6, 1, 18, 0, tzinfo=ZoneInfo("UTC")),
        )

        with patch("tenancy.entitlements.feature_enabled", return_value=True):
            with self.assertRaises(ValidationError) as error:
                exeat.clean()

        self.assertIn("expected_departure", error.exception.message_dict)
        self.assertNotIn("expected_return", error.exception.message_dict)

    def test_schedule_validation_allows_return_after_allowed_window(self):
        exeat = Exeat(
            status=Exeat.Status.PENDING,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=datetime(2026, 6, 1, 15, 0, tzinfo=ZoneInfo("UTC")),
            expected_return=datetime(2026, 6, 1, 18, 30, tzinfo=ZoneInfo("UTC")),
        )

        with patch("tenancy.entitlements.feature_enabled", return_value=True):
            exeat.clean()

    def test_emergency_override_can_keep_night_schedule(self):
        exeat = Exeat(
            expected_departure=datetime(2026, 6, 1, 23, 10, tzinfo=ZoneInfo("UTC")),
            expected_return=datetime(2026, 6, 2, 2, 30, tzinfo=ZoneInfo("UTC")),
            is_emergency_override=True,
        )

        with patch("tenancy.entitlements.feature_enabled", return_value=True):
            exeat.clean()

    def test_emergency_or_medical_draft_can_be_pending_during_night_window(self):
        # 1. General emergency leave can be pending at night
        emergency_exeat = Exeat(
            status=Exeat.Status.PENDING,
            exeat_type=Exeat.ExeatType.EMERGENCY,
            expected_departure=datetime(2026, 6, 1, 23, 10, tzinfo=ZoneInfo("UTC")),
            expected_return=datetime(2026, 6, 2, 6, 30, tzinfo=ZoneInfo("UTC")),
            is_emergency_override=False,
        )
        with patch("tenancy.entitlements.feature_enabled", return_value=True):
            emergency_exeat.clean()

        # 2. Category allowing restricted override (e.g. medical infirmary referral)
        from core.models import ExeatCategory
        medical_cat = ExeatCategory(code="medical", allows_restricted_override=True)
        medical_exeat = Exeat(
            status=Exeat.Status.PENDING,
            exeat_type=Exeat.ExeatType.MEDICAL,
            category=medical_cat,
            expected_departure=datetime(2026, 6, 1, 23, 10, tzinfo=ZoneInfo("UTC")),
            expected_return=datetime(2026, 6, 2, 6, 30, tzinfo=ZoneInfo("UTC")),
            is_emergency_override=False,
        )
        with patch("tenancy.entitlements.feature_enabled", return_value=True):
            medical_exeat.clean()

    def test_ordinary_draft_cannot_be_pending_during_night_window(self):
        exeat = Exeat(
            status=Exeat.Status.PENDING,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=datetime(2026, 6, 1, 23, 10, tzinfo=ZoneInfo("UTC")),
            expected_return=datetime(2026, 6, 2, 6, 30, tzinfo=ZoneInfo("UTC")),
            is_emergency_override=False,
        )
        with patch("tenancy.entitlements.feature_enabled", return_value=True):
            with self.assertRaises(ValidationError) as error:
                exeat.clean()
        self.assertIn("expected_departure", error.exception.message_dict)

    def test_approved_emergency_without_override_flag_is_rejected_by_clean(self):
        # Daytime approved emergency without override flag fails is_emergency_override
        exeat = Exeat(
            status=Exeat.Status.APPROVED,
            approved_by_user_id=1,
            exeat_type=Exeat.ExeatType.EMERGENCY,
            expected_departure=datetime(2026, 6, 1, 10, 0, tzinfo=ZoneInfo("UTC")),
            expected_return=datetime(2026, 6, 1, 14, 0, tzinfo=ZoneInfo("UTC")),
            is_emergency_override=False,
        )
        with patch("tenancy.entitlements.feature_enabled", return_value=True):
            with self.assertRaises(ValidationError) as error:
                exeat.clean()
        self.assertIn("is_emergency_override", error.exception.message_dict)

        # Night-time approved exeat without override flag fails schedule validation
        night_exeat = Exeat(
            status=Exeat.Status.APPROVED,
            exeat_type=Exeat.ExeatType.EMERGENCY,
            expected_departure=datetime(2026, 6, 1, 23, 10, tzinfo=ZoneInfo("UTC")),
            expected_return=datetime(2026, 6, 2, 6, 30, tzinfo=ZoneInfo("UTC")),
            is_emergency_override=False,
        )
        with patch("tenancy.entitlements.feature_enabled", return_value=True):
            with self.assertRaises(ValidationError) as error:
                night_exeat.clean()
        self.assertIn("expected_departure", error.exception.message_dict)

    @override_settings(EXEAT_TIME_ZONE="Asia/Tokyo", TIME_ZONE="UTC")
    def test_schedule_form_field_parses_and_displays_in_exeat_timezone(self):
        field = ExeatDateTimeField()
        parsed = field.clean("2026-06-01T05:30")

        self.assertEqual(parsed.utcoffset().total_seconds(), 9 * 60 * 60)
        self.assertEqual(field.prepare_value(parsed), "2026-06-01T05:30")

    def test_request_form_defaults_to_valid_local_schedule(self):
        form = ExeatRequestForm()
        departure = form.fields["expected_departure"].clean(
            form.initial["expected_departure"]
        )
        expected_return = form.fields["expected_return"].clean(
            form.initial["expected_return"]
        )

        self.assertTrue(in_allowed_exeat_window(departure))
        self.assertTrue(in_allowed_exeat_window(expected_return))
        self.assertGreater(expected_return, departure)
        self.assertGreater(departure, timezone.now() - timezone.timedelta(minutes=1))
        self.assertIn("05:00-18:00", form.fields["expected_departure"].help_text)


class ExeatSchoolAllowedHoursTests(TestCase):
    def test_school_configuration_hours_override_settings_and_fallback(self):
        with override_settings(
            EXEAT_TIME_ZONE="UTC",
            EXEAT_ALLOWED_START_HOUR=5,
            EXEAT_ALLOWED_END_HOUR=18,
        ):
            configuration = SchoolConfiguration.objects.create(
                exeat_allowed_start_hour=6,
                exeat_allowed_end_hour=17,
            )
            zone = ZoneInfo("UTC")

            self.assertFalse(
                in_allowed_exeat_window(datetime(2026, 6, 1, 5, 59, tzinfo=zone))
            )
            self.assertTrue(
                in_allowed_exeat_window(datetime(2026, 6, 1, 6, 0, tzinfo=zone))
            )
            self.assertTrue(
                in_allowed_exeat_window(datetime(2026, 6, 1, 16, 59, tzinfo=zone))
            )
            self.assertFalse(
                in_allowed_exeat_window(datetime(2026, 6, 1, 17, 0, tzinfo=zone))
            )
            self.assertEqual(exeat_window_label(), "06:00-17:00")

            configuration.delete()
            self.assertTrue(
                in_allowed_exeat_window(datetime(2026, 6, 1, 5, 0, tzinfo=zone))
            )
            self.assertTrue(
                in_allowed_exeat_window(datetime(2026, 6, 1, 17, 0, tzinfo=zone))
            )
            self.assertFalse(
                in_allowed_exeat_window(datetime(2026, 6, 1, 18, 0, tzinfo=zone))
            )
            self.assertEqual(exeat_window_label(), "05:00-18:00")

    def test_exeat_departure_uses_school_hours_and_allows_later_return(self):
        with override_settings(
            EXEAT_TIME_ZONE="UTC",
            EXEAT_ALLOWED_START_HOUR=0,
            EXEAT_ALLOWED_END_HOUR=24,
        ):
            SchoolConfiguration.objects.create(
                exeat_allowed_start_hour=6,
                exeat_allowed_end_hour=21,
            )
            zone = ZoneInfo("UTC")
            early = Exeat(
                status=Exeat.Status.PENDING,
                exeat_type=Exeat.ExeatType.TOWN,
                expected_departure=datetime(2026, 6, 1, 5, 30, tzinfo=zone),
                expected_return=datetime(2026, 6, 1, 23, 30, tzinfo=zone),
            )
            with patch("tenancy.entitlements.feature_enabled", return_value=True):
                with self.assertRaises(ValidationError) as error:
                    early.clean()
            self.assertIn("expected_departure", error.exception.message_dict)

            valid = Exeat(
                status=Exeat.Status.PENDING,
                exeat_type=Exeat.ExeatType.TOWN,
                expected_departure=datetime(2026, 6, 1, 20, 30, tzinfo=zone),
                expected_return=datetime(2026, 6, 1, 23, 30, tzinfo=zone),
            )
            with patch("tenancy.entitlements.feature_enabled", return_value=True):
                valid.clean()

    def test_exeat_request_form_help_uses_school_hours(self):
        with override_settings(EXEAT_ALLOWED_START_HOUR=0, EXEAT_ALLOWED_END_HOUR=24):
            SchoolConfiguration.objects.create(
                exeat_allowed_start_hour=6,
                exeat_allowed_end_hour=21,
            )
            form = ExeatRequestForm()

        self.assertIn("06:00-21:00", form.fields["expected_departure"].help_text)
        self.assertNotIn(
            "also be within",
            form.fields["expected_return"].help_text,
        )


@override_settings(
    EXEAT_TIME_ZONE="UTC",
    EXEAT_ALLOWED_START_HOUR=5,
    EXEAT_ALLOWED_END_HOUR=18,
)
class ExeatNightWindowGateTests(TestCase):
    def setUp(self):
        create_active_calendar()
        self.house = House.objects.create(name="Night Window House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Night Window Dorm",
            gender=Dormitory.GenderBlock.MALE,
        )
        programme = Programme.objects.create(name="Night Window Programme")
        student = Student.objects.create(
            admission_no="NW-001",
            index_number="NW-IDX-001",
            full_name="Night Window Student",
            gender=Student.Gender.MALE,
            programme=programme,
            house=self.house,
            dormitory=self.dormitory,
        )
        approver = HouseMaster.objects.create(
            full_name="Night Window Approver",
            staff_id="NW-HM",
            phone_number="+233200000099",
            house=self.house,
        )
        zone = ZoneInfo("UTC")
        today = timezone.localdate()
        self.departure_at = datetime(
            today.year, today.month, today.day, 6, 0, tzinfo=zone
        )
        self.return_at = datetime(
            today.year, today.month, today.day, 17, 0, tzinfo=zone
        )
        self.exeat = Exeat.objects.create(
            student=student,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Approved visit",
            destination="Town",
            expected_departure=self.departure_at,
            expected_return=self.return_at,
            status=Exeat.Status.APPROVED,
            approved_by=approver,
        )
        self.actor = get_user_model().objects.create_user(username="night-window-gate")

    def test_gate_departure_is_blocked_outside_window_unless_override(self):
        night_departure = self.departure_at.replace(hour=21)

        with self.assertRaisesMessage(ValueError, "before 18:00 school time"):
            record_gate_departure(
                self.exeat,
                actor=self.actor,
                recorded_by="Night Officer",
                at=night_departure,
            )

        # The pass must still be running: an override does not revive an expired one.
        self.exeat.is_emergency_override = True
        self.exeat.expected_return = night_departure + timezone.timedelta(
            hours=10
        )
        self.exeat.save(update_fields=["is_emergency_override", "expected_return"])
        movement, recorded, _ = record_gate_departure(
            self.exeat,
            actor=self.actor,
            recorded_by="Night Officer",
            at=night_departure,
        )

        self.assertTrue(recorded)
        self.assertEqual(movement.actual_departure, night_departure)

    def test_late_gate_return_is_not_blocked_by_departure_window(self):
        record_gate_departure(
            self.exeat,
            actor=self.actor,
            recorded_by="Day Officer",
            at=self.departure_at,
        )

        movement, recorded = record_gate_return(
            self.exeat,
            actor=self.actor,
            recorded_by="Night Officer",
            at=self.return_at.replace(hour=21, minute=30),
        )

        self.assertTrue(recorded)
        self.assertEqual(
            movement.actual_return,
            self.return_at.replace(hour=21, minute=30),
        )

    def test_exeat_request_form_allows_night_draft_for_emergency_and_medical(self):
        from core.models import ExeatCategory
        emergency_cat, _ = ExeatCategory.objects.get_or_create(
            code="emergency",
            defaults={
                "name": "Emergency",
                "legacy_exeat_type": Exeat.ExeatType.EMERGENCY,
                "allows_restricted_override": True,
                "is_active": True,
            },
        )
        town_cat, _ = ExeatCategory.objects.get_or_create(
            code="town",
            defaults={
                "name": "Town Leave",
                "legacy_exeat_type": Exeat.ExeatType.TOWN,
                "allows_restricted_override": False,
                "is_active": True,
            },
        )
        # Tomorrow night, so the request is never in the past when this runs late.
        night_dep = self.departure_at.replace(hour=22) + timezone.timedelta(days=1)
        night_ret = night_dep + timezone.timedelta(hours=4)

        # 1. Emergency pass drafted at night succeeds
        em_form = ExeatRequestForm(
            data={
                "student": str(self.exeat.student.pk),
                "exeat_type": Exeat.ExeatType.EMERGENCY,
                "category": str(emergency_cat.pk),
                "expected_departure": night_dep.strftime("%Y-%m-%dT%H:%M"),
                "expected_return": night_ret.strftime("%Y-%m-%dT%H:%M"),
                "destination": "Regional Hospital",
                "reason": "Sudden acute illness",
            }
        )
        self.assertTrue(em_form.is_valid(), em_form.errors)
        saved_em = em_form.save()
        self.assertEqual(saved_em.status, Exeat.Status.PENDING)
        self.assertFalse(saved_em.is_emergency_override)

        # 2. Town pass drafted at night is blocked
        town_form = ExeatRequestForm(
            data={
                "student": str(self.exeat.student.pk),
                "exeat_type": Exeat.ExeatType.TOWN,
                "category": str(town_cat.pk),
                "expected_departure": night_dep.strftime("%Y-%m-%dT%H:%M"),
                "expected_return": night_ret.strftime("%Y-%m-%dT%H:%M"),
                "destination": "Town Center",
                "reason": "Shopping",
            }
        )
        self.assertFalse(town_form.is_valid())
        self.assertIn("expected_departure", town_form.errors)

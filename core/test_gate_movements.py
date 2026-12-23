from datetime import datetime
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Dormitory,
    Exeat,
    ExeatMovement,
    ExeatReconciliation,
    House,
    HouseMaster,
    Programme,
    SchoolConfiguration,
    StaffRole,
    Student,
    get_user_profile,
)
from core.services.exeat_times import (
    gate_departure_available_at,
    gate_departure_grace_minutes,
)
from core.services.gate_movements import (
    reconcile_exeat,
    record_gate_departure,
    record_gate_return,
)
from core.testing import create_active_calendar


@override_settings(EXEAT_ALLOWED_START_HOUR=0, EXEAT_ALLOWED_END_HOUR=24)
class GateMovementConcurrencyGuardTests(TestCase):
    def setUp(self):
        create_active_calendar()
        programme = Programme.objects.create(name="Gate Movement Science")
        house = House.objects.create(name="Gate Movement House")
        dormitory = Dormitory.objects.create(
            house=house,
            name="Gate Movement Block",
            gender=Dormitory.GenderBlock.MALE,
        )
        student = Student.objects.create(
            admission_no="GATE-001",
            index_number="GATE-IDX-001",
            full_name="Gate Movement Student",
            gender=Student.Gender.MALE,
            programme=programme,
            house=house,
            dormitory=dormitory,
        )
        self.approver = HouseMaster.objects.create(
            full_name="Gate Movement Approver",
            staff_id="GATE-SENIOR",
            phone_number="+233200000030",
            is_senior_housemaster=True,
        )
        now = timezone.now()
        self.exeat = Exeat.objects.create(
            student=student,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Approved visit",
            destination="Town",
            expected_departure=now - timezone.timedelta(minutes=5),
            expected_return=now + timezone.timedelta(hours=2),
            status=Exeat.Status.APPROVED,
            approved_by=self.approver,
        )
        user_model = get_user_model()
        self.first_actor = user_model.objects.create_user(username="gate-first")
        self.second_actor = user_model.objects.create_user(username="gate-second")

    def test_duplicate_departure_does_not_replace_timestamp_or_recorder(self):
        first_time = timezone.now()
        later_time = first_time + timezone.timedelta(minutes=1)

        _, first_recorded, _ = record_gate_departure(
            self.exeat,
            actor=self.first_actor,
            recorded_by="First Officer",
            at=first_time,
        )
        _, second_recorded, _ = record_gate_departure(
            self.exeat,
            actor=self.second_actor,
            recorded_by="Second Officer",
            at=later_time,
        )

        movement = ExeatMovement.objects.get(exeat=self.exeat)
        self.assertTrue(first_recorded)
        self.assertFalse(second_recorded)
        self.assertEqual(movement.actual_departure, first_time)
        self.assertEqual(movement.departure_recorded_by, "First Officer")
        self.assertEqual(movement.departure_recorded_by_user, self.first_actor)

    def _expire_pass(self):
        now = timezone.now()
        self.exeat.expected_departure = now - timezone.timedelta(days=2)
        self.exeat.expected_return = now - timezone.timedelta(days=1)
        self.exeat.save(update_fields=["expected_departure", "expected_return"])

    def _login_admin(self):
        admin_user = get_user_model().objects.create_user(
            username="expiry_admin", password="password123"
        )
        profile = get_user_profile(admin_user)
        profile.role = StaffRole.ADMIN
        profile.save(update_fields=["role"])
        self.client.force_login(admin_user)

    def test_departure_is_refused_from_the_expected_return_time(self):
        expected_return = self.exeat.expected_return
        for at in (expected_return, expected_return + timezone.timedelta(days=4)):
            with self.subTest(at=at), self.assertRaisesMessage(
                ValueError, "Pass expired. Ask the housemaster to reschedule it."
            ):
                record_gate_departure(
                    self.exeat,
                    actor=self.first_actor,
                    recorded_by="First Officer",
                    at=at,
                )
        self.assertFalse(
            ExeatMovement.objects.filter(
                exeat=self.exeat, actual_departure__isnull=False
            ).exists()
        )

        _, recorded, _ = record_gate_departure(
            self.exeat,
            actor=self.first_actor,
            recorded_by="First Officer",
            at=expected_return - timezone.timedelta(microseconds=1),
        )
        self.assertTrue(recorded)

    def test_expired_emergency_override_pass_cannot_depart(self):
        self._expire_pass()
        self.exeat.is_emergency_override = True
        self.exeat.save(update_fields=["is_emergency_override"])

        with self.assertRaisesMessage(ValueError, "Pass expired."):
            record_gate_departure(
                self.exeat, actor=self.first_actor, recorded_by="First Officer"
            )

    def test_student_already_out_can_return_after_the_pass_expires(self):
        record_gate_departure(
            self.exeat, actor=self.first_actor, recorded_by="First Officer"
        )
        late = self.exeat.expected_return + timezone.timedelta(days=1)

        # A repeat departure still reports the existing record, not an expired pass.
        _, repeated, _ = record_gate_departure(
            self.exeat, actor=self.first_actor, recorded_by="First Officer", at=late
        )
        movement, returned = record_gate_return(
            self.exeat, actor=self.first_actor, recorded_by="First Officer", at=late
        )

        self.assertFalse(repeated)
        self.assertTrue(returned)
        self.assertEqual(movement.actual_return, late)

    def test_departure_views_reject_expired_pass(self):
        self._expire_pass()
        self._login_admin()

        for url_name in ("core:exeat_action", "core:gate_terminal_action"):
            with self.subTest(url_name=url_name):
                response = self.client.post(
                    reverse(url_name, args=[self.exeat.pk, "departure"]), follow=True
                )
                self.assertIn(
                    "Pass expired. Ask the housemaster to reschedule it.",
                    [str(message) for message in response.context["messages"]],
                )
        self.assertFalse(
            ExeatMovement.objects.filter(
                exeat=self.exeat, actual_departure__isnull=False
            ).exists()
        )

    def test_exeat_table_partial_shows_expired_instead_of_log_departure(self):
        context = {
            "exeats": [self.exeat],
            "can_log_gate": True,
            "current_time": timezone.now(),
        }
        self.exeat.gate_departure_available_at = gate_departure_available_at(self.exeat)
        content = render_to_string("core/exeats/partials/exeat_table.html", context)
        self.assertIn("Log Gate Departure", content)
        self.assertNotIn("Pass expired", content)

        self._expire_pass()
        self.exeat.gate_departure_available_at = gate_departure_available_at(self.exeat)
        content = render_to_string("core/exeats/partials/exeat_table.html", context)
        self.assertNotIn("Log Gate Departure", content)
        self.assertIn("Pass expired", content)

    def test_duplicate_return_does_not_replace_timestamp_or_recorder(self):
        departure_time = timezone.now()
        first_return_time = departure_time + timezone.timedelta(hours=1)
        later_return_time = first_return_time + timezone.timedelta(minutes=1)
        record_gate_departure(
            self.exeat,
            actor=self.first_actor,
            recorded_by="First Officer",
            at=departure_time,
        )

        _, first_recorded = record_gate_return(
            self.exeat,
            actor=self.first_actor,
            recorded_by="First Officer",
            at=first_return_time,
        )
        _, second_recorded = record_gate_return(
            self.exeat,
            actor=self.second_actor,
            recorded_by="Second Officer",
            at=later_return_time,
        )

        movement = ExeatMovement.objects.get(exeat=self.exeat)
        self.assertTrue(first_recorded)
        self.assertFalse(second_recorded)
        self.assertEqual(movement.actual_return, first_return_time)
        self.assertEqual(movement.return_recorded_by, "First Officer")
        self.assertEqual(movement.return_recorded_by_user, self.first_actor)

    def test_record_gate_return_rejects_unused_pass(self):
        ExeatReconciliation.objects.create(
            exeat=self.exeat,
            outcome=ExeatReconciliation.Outcome.UNUSED,
            reason="Student did not travel",
            reconciled_by=self.first_actor,
        )
        with self.assertRaisesMessage(
            ValueError, "Cannot log return for a pass declared unused."
        ):
            record_gate_return(
                self.exeat,
                actor=self.first_actor,
                recorded_by="First Officer",
            )

    def test_gate_return_views_reject_unused_pass(self):
        ExeatReconciliation.objects.create(
            exeat=self.exeat,
            outcome=ExeatReconciliation.Outcome.UNUSED,
            reason="Student did not travel",
            reconciled_by=self.first_actor,
        )
        admin_user = get_user_model().objects.create_user(
            username="admin_test", password="password123"
        )
        profile = get_user_profile(admin_user)
        profile.role = StaffRole.ADMIN
        profile.save(update_fields=["role"])

        self.client.login(username="admin_test", password="password123")

        # 1. exeat_action view
        response = self.client.post(
            reverse("core:exeat_action", args=[self.exeat.pk, "return"]),
            follow=True,
        )
        messages = [str(m) for m in response.context["messages"]]
        self.assertIn("Cannot log gate return for a pass declared unused.", messages)

        # 2. gate_terminal_action view
        response = self.client.post(
            reverse("core:gate_terminal_action", args=[self.exeat.pk, "return"]),
            follow=True,
        )
        messages = [str(m) for m in response.context["messages"]]
        self.assertIn("Cannot log gate return for a pass declared unused.", messages)

    def test_exeat_table_partial_does_not_render_log_gate_return_for_unused_pass(self):
        ExeatReconciliation.objects.create(
            exeat=self.exeat,
            outcome=ExeatReconciliation.Outcome.UNUSED,
            reason="Student did not travel",
            reconciled_by=self.first_actor,
        )
        self.assertEqual(self.exeat.current_state, "Pass Unused")

        content = render_to_string(
            "core/exeats/partials/exeat_table.html",
            {
                "exeats": [self.exeat],
                "can_log_gate": True,
                "current_time": timezone.now(),
            },
        )
        self.assertIn("Pass Unused", content)
        self.assertNotIn("Log Gate Return", content)


@override_settings(
    EXEAT_ALLOWED_START_HOUR=0,
    EXEAT_ALLOWED_END_HOUR=24,
    GATE_DEPARTURE_GRACE_MINUTES=30,
)
class GateDepartureGraceTests(TestCase):
    def setUp(self):
        create_active_calendar()
        programme = Programme.objects.create(name="Grace Science")
        house = House.objects.create(name="Grace House")
        dormitory = Dormitory.objects.create(
            house=house,
            name="Grace Block",
            gender=Dormitory.GenderBlock.MALE,
        )
        student = Student.objects.create(
            admission_no="GATE-GRACE-001",
            index_number="GATE-GRACE-IDX-001",
            full_name="Grace Student",
            gender=Student.Gender.MALE,
            programme=programme,
            house=house,
            dormitory=dormitory,
        )
        approver = HouseMaster.objects.create(
            full_name="Grace Approver",
            staff_id="GATE-GRACE-SENIOR",
            phone_number="+233200000031",
            is_senior_housemaster=True,
        )
        self.departure = timezone.now() + timezone.timedelta(minutes=20)
        self.exeat = Exeat.objects.create(
            student=student,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Grace visit",
            destination="Town",
            expected_departure=self.departure,
            expected_return=self.departure + timezone.timedelta(hours=2),
            status=Exeat.Status.APPROVED,
            approved_by=approver,
        )
        self.actor = get_user_model().objects.create_user(username="grace-actor")

    def test_record_gate_departure_allows_exact_grace_boundary(self):
        available_at = gate_departure_available_at(self.exeat)
        self.assertEqual(
            available_at, self.departure - timezone.timedelta(minutes=30)
        )

        with self.assertRaises(ValueError):
            record_gate_departure(
                self.exeat,
                actor=self.actor,
                recorded_by="Grace Gate",
                at=available_at - timezone.timedelta(microseconds=1),
                reconcile_roll_calls=False,
            )

        _, recorded, _ = record_gate_departure(
            self.exeat,
            actor=self.actor,
            recorded_by="Grace Gate",
            at=available_at,
            reconcile_roll_calls=False,
        )
        self.assertTrue(recorded)

    def test_school_configuration_grace_overrides_settings_fallback(self):
        with override_settings(GATE_DEPARTURE_GRACE_MINUTES=12):
            self.assertEqual(gate_departure_grace_minutes(), 12)
            self.assertEqual(
                gate_departure_available_at(self.exeat),
                self.departure - timezone.timedelta(minutes=12),
            )
            SchoolConfiguration.objects.create(gate_departure_grace_minutes=7)
            self.assertEqual(gate_departure_grace_minutes(), 7)
            self.assertEqual(
                gate_departure_available_at(self.exeat),
                self.departure - timezone.timedelta(minutes=7),
            )

    def test_grace_preserves_allowed_hours_and_reconciliation_timing(self):
        zone = ZoneInfo("UTC")
        departure = datetime(2026, 11, 12, 5, 10, tzinfo=zone)
        self.exeat.expected_departure = departure
        self.exeat.expected_return = departure + timezone.timedelta(hours=2)
        self.exeat.save(update_fields=["expected_departure", "expected_return"])

        with override_settings(
            EXEAT_TIME_ZONE="UTC",
            EXEAT_ALLOWED_START_HOUR=5,
            EXEAT_ALLOWED_END_HOUR=18,
            GATE_DEPARTURE_GRACE_MINUTES=30,
        ):
            with self.assertRaisesRegex(
                ValueError, "Gate departures can only be logged"
            ):
                record_gate_departure(
                    self.exeat,
                    actor=self.actor,
                    recorded_by="Grace Gate",
                    at=datetime(2026, 11, 12, 4, 50, tzinfo=zone),
                    reconcile_roll_calls=False,
                )

        self.exeat.expected_departure = timezone.now() + timezone.timedelta(
            minutes=20
        )
        self.exeat.expected_return = self.exeat.expected_departure + (
            timezone.timedelta(hours=2)
        )
        self.exeat.save(update_fields=["expected_departure", "expected_return"])
        with self.assertRaisesMessage(
            ValueError,
            "A pass can only be reconciled after its scheduled departure time.",
        ):
            reconcile_exeat(
                self.exeat,
                outcome=ExeatReconciliation.Outcome.UNUSED,
                reason="Still inside departure grace window",
                actor=self.actor,
            )

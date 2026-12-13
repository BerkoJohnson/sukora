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
    StaffRole,
    Student,
    get_user_profile,
)
from core.services.gate_movements import record_gate_departure, record_gate_return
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

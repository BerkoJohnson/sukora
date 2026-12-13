from datetime import datetime, time, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import (
    create_house,
    create_school,
    create_staff,
    create_student,
)
from core.models import (
    Exeat,
    ExeatMovement,
    RollCallEntry,
    RollCallSession,
    SickBayVisit,
    StaffRole,
)
from core.services.roll_call import create_roll_call_session, update_entry_status


class SickBayRollCallTests(TestCase):
    def setUp(self):
        create_school()
        self.house = create_house("Sick Bay House")
        self.student = create_student(
            "SICK-001",
            full_name="Ama Mensah",
            house=self.house,
        )
        self.other_student = create_student(
            "SICK-002",
            full_name="Kofi Boateng",
            house=self.house,
            dormitory=self.student.dormitory,
        )
        self.medical = create_staff("sick-bay-medical", role=StaffRole.MEDICAL)
        self.housemaster = create_staff(
            "sick-bay-housemaster",
            role=StaffRole.HOUSEMASTER,
            house=self.house,
        )

    def start_roll_call(self):
        return create_roll_call_session(
            house=self.house,
            dormitory=self.student.dormitory,
            session_type=RollCallSession.SessionType.EVENING,
            conducted_by=self.housemaster.housemaster,
            created_by=self.housemaster,
        )

    def test_visit_open_before_roll_call_is_prefilled_as_infirmary(self):
        SickBayVisit.objects.create(
            student=self.student,
            checked_in_by=self.medical,
        )

        session = self.start_roll_call()
        entry = session.entries.get(student=self.student)

        self.assertEqual(entry.status, RollCallEntry.Status.INFIRMARY)
        self.assertEqual(entry.status_source, RollCallEntry.StatusSource.SICK_BAY)

    def test_sick_bay_check_in_marks_open_roll_call_and_check_out_allows_present(self):
        session = self.start_roll_call()
        self.client.force_login(self.medical)

        response = self.client.post(
            reverse("core:sick_bay_visits"),
            {"student": str(self.student.pk), "notes": "Resting"},
        )

        self.assertRedirects(response, reverse("core:sick_bay_visits"))
        visit = SickBayVisit.objects.get(student=self.student)
        entry = session.entries.get(student=self.student)
        self.assertIsNone(visit.checked_out_at)
        self.assertEqual(entry.status, RollCallEntry.Status.INFIRMARY)
        self.assertEqual(entry.status_source, RollCallEntry.StatusSource.SICK_BAY)

        with self.assertRaisesMessage(ValueError, "open sick-bay visit"):
            update_entry_status(
                entry,
                RollCallEntry.Status.PRESENT,
                updated_by=self.housemaster,
            )

        response = self.client.post(
            reverse("core:sick_bay_visit_checkout", args=[visit.pk])
        )
        self.assertRedirects(response, reverse("core:sick_bay_visits"))
        visit.refresh_from_db()
        self.assertIsNotNone(visit.checked_out_at)
        entry.refresh_from_db()
        update_entry_status(
            entry,
            RollCallEntry.Status.PRESENT,
            updated_by=self.housemaster,
        )
        self.assertEqual(entry.status, RollCallEntry.Status.PRESENT)

    def test_active_gate_exeat_is_marked_and_cannot_be_overridden_as_present(self):
        now = timezone.now()
        departure = timezone.make_aware(
            datetime.combine(timezone.localdate(), time(8, 0))
        )
        exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=departure,
            expected_return=departure + timedelta(hours=2),
            destination="Town",
            reason="Approved visit",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster.housemaster,
        )
        ExeatMovement.objects.create(
            exeat=exeat,
            actual_departure=now - timezone.timedelta(hours=1),
        )
        unused_exeat = Exeat.objects.create(
            student=self.other_student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=departure,
            expected_return=departure + timedelta(hours=2),
            destination="Town",
            reason="Approved but unused",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster.housemaster,
        )

        session = self.start_roll_call()

        departed_entry = session.entries.get(student=self.student)
        unused_entry = session.entries.get(student=self.other_student)
        self.assertEqual(departed_entry.status, RollCallEntry.Status.ON_EXEAT)
        self.assertEqual(unused_entry.status, RollCallEntry.Status.UNMARKED)
        self.assertTrue(unused_exeat.is_active)
        with self.assertRaisesMessage(ValueError, "unreturned gate exeat"):
            update_entry_status(
                departed_entry,
                RollCallEntry.Status.PRESENT,
                updated_by=self.housemaster,
            )

    def test_open_visit_cannot_be_recorded_twice(self):
        self.client.force_login(self.medical)
        first = self.client.post(
            reverse("core:sick_bay_visits"),
            {"student": str(self.student.pk)},
        )
        self.assertRedirects(first, reverse("core:sick_bay_visits"))

        duplicate = self.client.post(
            reverse("core:sick_bay_visits"),
            {"student": str(self.student.pk)},
        )

        self.assertEqual(duplicate.status_code, 200)
        self.assertContains(duplicate, "already has an open sick-bay visit")
        self.assertEqual(SickBayVisit.objects.filter(student=self.student).count(), 1)

    def test_only_medical_and_admin_staff_can_manage_sick_bay_visits(self):
        self.client.force_login(self.housemaster)

        response = self.client.get(reverse("core:sick_bay_visits"))

        self.assertRedirects(response, reverse("core:dashboard"))

    def test_sick_bay_page_renders_modal_and_trigger(self):
        self.client.force_login(self.medical)
        response = self.client.get(reverse("core:sick_bay_visits"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-modal-open="sick-bay-checkin-dialog"')
        self.assertContains(response, 'id="sick-bay-checkin-dialog"')
        self.assertContains(
            response,
            f'hx-get="{reverse("core:student_search")}?mode=sick_bay"',
        )

    def test_sick_bay_student_search_allows_medical_staff(self):
        self.client.force_login(self.medical)
        response = self.client.get(
            reverse("core:student_search"),
            {"q": "Ama", "mode": "sick_bay"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.student.full_name)
        self.assertContains(response, self.student.admission_no)

    def test_sick_bay_student_search_rejects_unauthorized_staff(self):
        self.client.force_login(self.housemaster)
        response = self.client.get(
            reverse("core:student_search"),
            {"q": "Ama", "mode": "sick_bay"},
        )

        self.assertEqual(response.status_code, 403)

    def test_open_visit_duplicate_auto_opens_modal(self):
        self.client.force_login(self.medical)
        self.client.post(
            reverse("core:sick_bay_visits"),
            {"student": str(self.student.pk)},
        )

        duplicate = self.client.post(
            reverse("core:sick_bay_visits"),
            {"student": str(self.student.pk)},
        )

        self.assertEqual(duplicate.status_code, 200)
        self.assertContains(duplicate, "data-modal-auto-open")
        self.assertEqual(duplicate.context["selected_student"], self.student)
        self.assertContains(duplicate, "This student already has an open sick-bay visit.")

    def test_sick_bay_checkout_resets_auto_infirmary_but_preserves_staff_mark(self):
        session = self.start_roll_call()
        self.client.force_login(self.medical)
        self.client.post(
            reverse("core:sick_bay_visits"),
            {"student": str(self.student.pk), "notes": "Fever"},
        )
        visit = SickBayVisit.objects.get(student=self.student)
        auto_entry = session.entries.get(student=self.student)
        self.assertEqual(auto_entry.status, RollCallEntry.Status.INFIRMARY)
        self.assertEqual(auto_entry.status_source, RollCallEntry.StatusSource.SICK_BAY)

        manual_entry = session.entries.get(student=self.other_student)
        update_entry_status(
            manual_entry,
            RollCallEntry.Status.INFIRMARY,
            remarks="Housemaster confirmed infirmary",
            updated_by=self.housemaster,
        )
        SickBayVisit.objects.create(
            student=self.other_student,
            checked_in_by=self.medical,
        )
        other_visit = SickBayVisit.objects.get(student=self.other_student)

        self.client.post(reverse("core:sick_bay_visit_checkout", args=[visit.pk]))
        self.client.post(reverse("core:sick_bay_visit_checkout", args=[other_visit.pk]))

        auto_entry.refresh_from_db()
        manual_entry.refresh_from_db()
        self.assertEqual(auto_entry.status, RollCallEntry.Status.UNMARKED)
        self.assertEqual(auto_entry.status_source, RollCallEntry.StatusSource.STAFF)
        self.assertEqual(manual_entry.status, RollCallEntry.Status.INFIRMARY)
        self.assertEqual(manual_entry.status_source, RollCallEntry.StatusSource.STAFF)

    def test_expired_unswept_roll_call_is_skipped_by_sick_bay_reconciliation(self):
        session = self.start_roll_call()
        RollCallSession.objects.filter(pk=session.pk).update(
            created_at=timezone.now() - timedelta(hours=2)
        )
        self.client.force_login(self.medical)
        self.client.post(
            reverse("core:sick_bay_visits"),
            {"student": str(self.student.pk), "notes": "Resting"},
        )
        entry = session.entries.get(student=self.student)
        self.assertEqual(entry.status, RollCallEntry.Status.UNMARKED)

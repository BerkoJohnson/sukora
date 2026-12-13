from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from core.api.tests.factories import (
    create_house,
    create_school,
    create_staff,
    create_student,
)
from core.models import (
    Dormitory,
    RollCallEntry,
    RollCallSession,
    StaffRole,
)


class RollCallDormitoryScopeTests(TestCase):
    def setUp(self):
        create_school()
        self.house = create_house("Unity House")
        self.second_boys_block = Dormitory.objects.create(
            house=self.house,
            name="Second Boys Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=50,
        )
        self.boy_one = create_student(
            "RC-DORM-001", full_name="Kwame Asare", house=self.house
        )
        self.boy_two = create_student(
            "RC-DORM-002",
            full_name="Kofi Mensah",
            house=self.house,
            dormitory=self.second_boys_block,
        )
        self.girl = create_student(
            "RC-DORM-003", full_name="Ama Boateng", house=self.house, gender="female"
        )
        self.admin = create_staff("dorm-admin", role=StaffRole.ADMIN)
        self.boys_staff = create_staff(
            "block-housemaster",
            role=StaffRole.HOUSEMASTER,
            house=self.house,
        )
        self.boys_staff.profile.roll_call_dormitories.set([self.boy_one.dormitory])
        self.senior = create_staff(
            "dorm-senior",
            role=StaffRole.SENIOR_HOUSEMASTER,
            senior=True,
        )

    def _start(self, dormitory):
        return self.client.post(
            reverse("core:roll_call_create"),
            {
                "dormitory": str(dormitory.pk),
                "session_type": RollCallSession.SessionType.EVENING,
            },
        )

    @patch("core.views.validate_roll_call_start_time")
    def test_roll_call_sessions_cover_only_the_selected_dormitory(self, _validate):
        self.client.force_login(self.admin)

        boys_response = self._start(self.boy_one.dormitory)
        second_block_response = self._start(self.second_boys_block)
        girls_response = self._start(self.girl.dormitory)

        self.assertEqual(boys_response.status_code, 302)
        self.assertEqual(second_block_response.status_code, 302)
        self.assertEqual(girls_response.status_code, 302)
        boys = RollCallSession.objects.get(dormitory=self.boy_one.dormitory)
        second_block = RollCallSession.objects.get(dormitory=self.second_boys_block)
        girls = RollCallSession.objects.get(dormitory=self.girl.dormitory)
        self.assertSetEqual(
            set(boys.entries.values_list("student_id", flat=True)),
            {self.boy_one.pk},
        )
        self.assertSetEqual(
            set(second_block.entries.values_list("student_id", flat=True)),
            {self.boy_two.pk},
        )
        self.assertSetEqual(
            set(girls.entries.values_list("student_id", flat=True)),
            {self.girl.pk},
        )

    @patch("core.views.validate_roll_call_start_time")
    def test_staff_assignment_limits_session_list_and_entry_actions(self, _validate):
        self.client.force_login(self.admin)
        self._start(self.boy_one.dormitory)
        self._start(self.second_boys_block)
        self._start(self.girl.dormitory)
        girls = RollCallSession.objects.get(dormitory=self.girl.dormitory)
        girl_entry = girls.entries.get(student=self.girl)

        self.client.force_login(self.boys_staff)
        page = self.client.get(reverse("core:roll_call_sessions"))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(
            list(page.context["available_roll_call_dormitories"]),
            [self.boy_one.dormitory],
        )
        self.assertContains(page, self.boy_one.full_name)
        self.assertContains(page, self.boy_one.dormitory.name)
        self.assertNotContains(page, self.boy_two.full_name)
        self.assertNotContains(page, self.girl.full_name)

        update = self.client.post(
            reverse("core:roll_call_update_entry", args=[girl_entry.pk]),
            {"status": RollCallEntry.Status.PRESENT},
        )
        self.assertEqual(update.status_code, 404)

        start_unassigned = self._start(self.second_boys_block)
        self.assertEqual(start_unassigned.status_code, 404)
        self.assertEqual(
            RollCallSession.objects.filter(
                dormitory=self.second_boys_block,
                status=RollCallSession.Status.IN_PROGRESS,
            ).count(),
            1,
        )

    def test_housemaster_can_assign_existing_staff_within_house_scope(self):
        tutor = create_staff(
            "existing-house-tutor",
            role=StaffRole.HOUSE_TUTOR,
            house=self.house,
            first_name="Abena",
            last_name="Owusu",
        )
        tutor.is_staff = True
        tutor.save(update_fields=["is_staff"])

        other_house = create_house("Other House")
        other_dormitory = Dormitory.objects.create(
            house=other_house,
            name="Other Boys Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=50,
        )
        other_tutor = create_staff(
            "other-house-tutor",
            role=StaffRole.HOUSE_TUTOR,
            house=other_house,
            first_name="Kofi",
            last_name="Other",
        )
        other_tutor.is_staff = True
        other_tutor.save(update_fields=["is_staff"])

        self.client.force_login(self.boys_staff)
        assignments_url = reverse("core:roll_call_staff_assignments")
        page = self.client.get(assignments_url, {"edit": tutor.pk})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "People")
        self.assertContains(page, "Abena Owusu")
        self.assertNotContains(page, "Kofi Other")
        self.assertNotContains(page, "Create staff account")
        self.assertNotContains(page, "Password")
        malformed = self.client.get(
            assignments_url,
            {"edit": "not-a-user-id"},
        )
        self.assertEqual(malformed.status_code, 404)

        create_attempt = self.client.post(
            assignments_url,
            {
                "username": "roll-call-only-account",
                "first_name": "New",
                "last_name": "Account",
                "password": "temporary-test-password",
            },
        )
        self.assertEqual(create_attempt.status_code, 404)

        denied_edit = self.client.get(
            assignments_url, {"edit": other_tutor.pk}
        )
        self.assertEqual(denied_edit.status_code, 404)

        invalid_assignment = self.client.post(
            f"{assignments_url}?edit={tutor.pk}",
            {"roll_call_dormitories": [str(other_dormitory.pk)]},
        )
        self.assertEqual(invalid_assignment.status_code, 200)
        self.assertContains(invalid_assignment, "Select a valid choice")

        response = self.client.post(
            f"{assignments_url}?edit={tutor.pk}",
            {"roll_call_dormitories": [str(self.second_boys_block.pk)]},
        )
        self.assertRedirects(response, assignments_url)
        tutor.profile.refresh_from_db()
        self.assertSetEqual(
            set(tutor.profile.roll_call_dormitories.values_list("pk", flat=True)),
            {self.second_boys_block.pk},
        )

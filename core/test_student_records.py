from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.forms import StudentRegistrationForm
from core.models import (
    DisciplinaryRecord,
    Dormitory,
    DormitoryRoom,
    Exeat,
    House,
    HouseMaster,
    Programme,
    RollCallAbsenceFollowUp,
    RollCallEntry,
    RollCallSession,
    StaffRole,
    Student,
    UserProfile,
)
from core.testing import create_active_calendar


User = get_user_model()


class StudentRecordViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.year, cls.term = create_active_calendar()
        cls.programme = Programme.objects.create(name="Record Science", code="RSCI")
        cls.house = House.objects.create(name="Record House")
        cls.other_house = House.objects.create(name="Other Record House")
        cls.dormitory = Dormitory.objects.create(
            house=cls.house,
            name="Record Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=20,
        )
        cls.student = Student.objects.create(
            admission_no="RECORD-001",
            index_number="RECORD-IDX-001",
            full_name="Student Record One",
            gender=Student.Gender.MALE,
            programme=cls.programme,
            house=cls.house,
            dormitory=cls.dormitory,
            residency=Student.ResidencyStatus.BOARDING,
        )
        cls.other_student = Student.objects.create(
            admission_no="RECORD-002",
            index_number="RECORD-IDX-002",
            full_name="Student Record Two",
            gender=Student.Gender.MALE,
            programme=cls.programme,
            house=cls.other_house,
            dormitory=Dormitory.objects.create(
                house=cls.other_house,
                name="Other Record Block",
                gender=Dormitory.GenderBlock.MALE,
                capacity=20,
            ),
            residency=Student.ResidencyStatus.BOARDING,
        )
        cls.admin = cls.create_role_user("record-admin", StaffRole.ADMIN)
        cls.senior = cls.create_role_user(
            "record-senior",
            StaffRole.SENIOR_HOUSEMASTER,
        )
        cls.housemaster = cls.create_role_user(
            "record-housemaster",
            StaffRole.HOUSEMASTER,
        )
        HouseMaster.objects.create(
            user=cls.housemaster,
            full_name="Record Housemaster",
            staff_id="RECORD-HM-1",
            phone_number="+233200000001",
            house=cls.house,
        )
        cls.tutor = cls.create_role_user("record-tutor", StaffRole.HOUSE_TUTOR)
        HouseMaster.objects.create(
            user=cls.tutor,
            full_name="Record House Tutor",
            staff_id="RECORD-TUTOR-1",
            phone_number="+233200000002",
            house=cls.house,
        )
        cls.teacher = cls.create_role_user("record-teacher", StaffRole.TEACHER)

    @classmethod
    def create_role_user(cls, username, role):
        user = User.objects.create_user(username=username, password="password123")
        UserProfile.objects.update_or_create(user=user, defaults={"role": role})
        return user

    def test_requested_staff_roles_can_open_student_record(self):
        for user in (self.admin, self.senior, self.housemaster, self.tutor):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.get(
                    reverse("core:student_record", args=[self.student.pk])
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["student"], self.student)
                self.assertEqual(
                    response.context[
                        "student_information_completeness_percentage"
                    ],
                    100,
                )
                self.assertContains(response, "Information completeness")
                self.assertContains(response, "information completeness")
                self.assertContains(response, ">100%</span>")
                self.assertContains(response, "View full record")

    @patch("core.views.feature_enabled", return_value=False)
    def test_student_record_hides_id_card_action_when_feature_is_disabled(self, _enabled):
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse("core:student_record", args=[self.student.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["student_id_cards_enabled"])
        self.assertNotContains(response, "Print ID Card")

    def test_housemaster_cannot_open_student_from_another_house(self):
        for user in (self.housemaster, self.tutor):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.get(
                    reverse("core:student_record", args=[self.other_student.pk])
                )
                self.assertEqual(response.status_code, 404)

    def test_other_roles_cannot_open_student_record(self):
        self.client.force_login(self.teacher)

        response = self.client.get(
            reverse("core:student_record", args=[self.student.pk])
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("core:dashboard"))

    def test_registration_clears_bed_when_boarder_becomes_day_student(self):
        room = DormitoryRoom.objects.create(
            dormitory=self.dormitory,
            name="Conversion Room",
            capacity=2,
        )
        student = Student.objects.get(pk=self.student.pk)
        student.room = room
        student.bed_number = 1
        student.save(update_fields=["room", "bed_number"])

        form = StudentRegistrationForm(
            data={
                "admission_no": student.admission_no,
                "index_number": student.index_number,
                "full_name": student.full_name,
                "gender": student.gender,
                "date_of_birth": "",
                "programme": str(student.programme_id),
                "class_group": "",
                "residency": Student.ResidencyStatus.DAY,
                "house": str(self.house.pk),
                "dormitory": "",
                "room": "",
                "status": student.status,
            },
            instance=student,
        )

        self.assertTrue(form.is_valid(), form.errors)
        updated_student = form.save()

        self.assertEqual(updated_student.residency, Student.ResidencyStatus.DAY)
        self.assertIsNone(updated_student.dormitory_id)
        self.assertIsNone(updated_student.room_id)
        self.assertIsNone(updated_student.bed_number)

    def test_summary_is_initially_collapsed_and_shows_record_counts(self):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=3),
            destination="Record destination",
            reason="Record reason",
        )
        DisciplinaryRecord.objects.create(
            student=self.student,
            offense="Record infraction",
            description="Record description",
            severity=DisciplinaryRecord.Severity.MAJOR,
            action_taken="Record action",
        )
        session = RollCallSession.objects.create(
            house=self.house,
            session_type=RollCallSession.SessionType.EVENING,
            date=timezone.localdate(),
            status=RollCallSession.Status.IN_PROGRESS,
        )
        entry = RollCallEntry.objects.create(
            session=session,
            student=self.student,
            status=RollCallEntry.Status.ABSENT,
            remarks="Record attendance note",
        )
        RollCallAbsenceFollowUp.objects.create(
            entry=entry,
            status=RollCallAbsenceFollowUp.Status.PENDING,
            resolution_note="Follow-up note",
        )
        self.client.force_login(self.housemaster)

        response = self.client.get(
            reverse("core:student_record", args=[self.student.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["exeat_count"], 1)
        self.assertEqual(response.context["disciplinary_record_count"], 1)
        self.assertEqual(response.context["roll_call_entry_count"], 1)
        self.assertEqual(response.context["pending_absence_follow_up_count"], 1)
        self.assertIn(b"<details", response.content)
        self.assertNotIn(b"<details open", response.content)
        self.assertIn(b'<details data-table-pagination-index="0"', response.content)
        self.assertIn(b"<summary", response.content)
        self.assertContains(response, f"{exeat.get_exeat_type_display()} · {exeat.current_state}")
        self.assertNotContains(
            response,
            f"{exeat.get_exeat_type_display()} · {exeat.get_status_display()} · {exeat.current_state}",
        )
        self.assertContains(response, "Open Exeat record")
        self.assertContains(response, "Record destination")
        self.assertContains(response, "Record infraction")
        self.assertContains(response, "Record attendance note")
        self.assertContains(response, "Follow-up note")

    def test_global_search_shows_basic_student_details_without_record_links(self):
        self.client.force_login(self.housemaster)

        response = self.client.get(reverse("core:global_search"), {"q": "RECORD-001"})

        self.assertContains(response, self.student.full_name)
        self.assertContains(response, "Basic info · View-only")
        self.assertNotContains(
            response,
            reverse("core:student_record", args=[self.student.pk]),
        )

    def test_empty_history_has_explicit_empty_states(self):
        self.client.force_login(self.housemaster)

        response = self.client.get(
            reverse("core:student_record", args=[self.student.pk])
        )

        self.assertEqual(response.context["exeat_count"], 0)
        self.assertEqual(response.context["disciplinary_record_count"], 0)
        self.assertEqual(response.context["roll_call_entry_count"], 0)
        self.assertContains(response, "No exeat records have been recorded")
        self.assertContains(response, "No disciplinary records have been recorded")
        self.assertContains(response, "No roll-call records have been recorded")

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import (
    DisciplinaryRecord,
    Dormitory,
    DormitoryRoom,
    Exeat,
    House,
    HouseMaster,
    Programme,
    StaffRole,
    Student,
    UserProfile,
)
from core.testing import create_active_calendar


User = get_user_model()


class StaffDashboardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_active_calendar()
        cls.house = House.objects.create(name="Tutor House")
        cls.other_house = House.objects.create(name="Other Tutor House")
        cls.dormitory = Dormitory.objects.create(
            house=cls.house,
            name="Tutor Dormitory",
            gender=Dormitory.GenderBlock.MALE,
            capacity=20,
        )
        cls.other_dormitory = Dormitory.objects.create(
            house=cls.other_house,
            name="Other Tutor Dormitory",
            gender=Dormitory.GenderBlock.MALE,
            capacity=20,
        )
        cls.programme = Programme.objects.create(name="Tutor Science", code="TSCI")
        cls.house_student = Student.objects.create(
            admission_no="TUTOR-001",
            index_number="TUTOR-IDX-001",
            full_name="House Student",
            gender=Student.Gender.MALE,
            programme=cls.programme,
            house=cls.house,
            dormitory=cls.dormitory,
            residency=Student.ResidencyStatus.BOARDING,
        )
        cls.other_student = Student.objects.create(
            admission_no="OTHER-001",
            index_number="OTHER-IDX-001",
            full_name="Other House Student",
            gender=Student.Gender.MALE,
            programme=cls.programme,
            house=cls.other_house,
            dormitory=cls.other_dormitory,
            residency=Student.ResidencyStatus.BOARDING,
        )
        cls.housemaster = cls.create_role_user(
            "workspace-housemaster",
            StaffRole.HOUSEMASTER,
        )
        HouseMaster.objects.create(
            user=cls.housemaster,
            full_name="Workspace Housemaster",
            staff_id="WORKSPACE-HM-1",
            phone_number="+233200000004",
            house=cls.house,
        )

        cls.tutor = cls.create_role_user("workspace-tutor", StaffRole.HOUSE_TUTOR)
        HouseMaster.objects.create(
            user=cls.tutor,
            full_name="Workspace House Tutor",
            staff_id="WORKSPACE-TUTOR-1",
            phone_number="+233200000003",
            house=cls.house,
        )
        cls.tutor.profile.roll_call_dormitories.add(cls.dormitory)
        cls.gate_officer = cls.create_role_user(
            "workspace-gate-officer",
            StaffRole.GATE_OFFICER,
        )
        cls.teacher = cls.create_role_user("workspace-teacher", StaffRole.TEACHER)
        cls.academic_head = cls.create_role_user(
            "workspace-academic-head",
            StaffRole.ACADEMIC_HEAD,
        )
        cls.other_staff = cls.create_role_user("workspace-other", StaffRole.ADMIN)

    @classmethod
    def create_role_user(cls, username, role):
        user = User.objects.create_user(username=username, password="password123")
        UserProfile.objects.update_or_create(user=user, defaults={"role": role})
        return user

    @patch("core.views.feature_enabled", return_value=True)
    def test_teacher_dashboard_shows_only_existing_exeat_access(self, _feature_enabled):
        now = timezone.now()
        own_exeat = Exeat.objects.create(
            student=self.house_student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=3),
            destination="Town",
            reason="Teacher-owned request",
            created_by=self.teacher,
        )
        unrelated_exeat = Exeat.objects.create(
            student=self.other_student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=3),
            destination="Town",
            reason="Another staff member's request",
            created_by=self.other_staff,
        )
        self.client.force_login(self.teacher)

        response = self.client.get(reverse("core:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "core/staff_dashboard.html")
        self.assertTrue(response.context["can_view_exeats"])
        self.assertFalse(response.context["can_view_student_records"])
        self.assertFalse(response.context["can_create_exeat"])
        self.assertEqual(response.context["teacher_exeat_count"], 1)
        self.assertEqual(
            [exeat.pk for exeat in response.context["teacher_exeats"]],
            [own_exeat.pk],
        )
        self.assertContains(response, reverse("core:exeat_list"))
        self.assertNotContains(response, reverse("core:house_student_roster"))
        self.assertNotContains(response, 'href="/students/"')
        self.assertNotContains(response, reverse("core:exeat_create"))
        self.assertNotContains(response, reverse("core:incident_create"))
        self.assertNotContains(response, self.other_student.full_name)
        self.assertNotContains(response, "Student Exeat & Gate Register")
        for route_name in ("exeat_create", "incident_create"):
            with self.subTest(route=route_name):
                denied_response = self.client.get(reverse(f"core:{route_name}"))
                self.assertEqual(denied_response.status_code, 302)
                self.assertEqual(
                    denied_response["Location"],
                    reverse("core:dashboard"),
                )

    @patch("core.views.feature_enabled", return_value=True)
    def test_house_tutor_dashboard_links_only_house_workflows(self, _feature_enabled):
        self.client.force_login(self.tutor)

        response = self.client.get(reverse("core:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "core/staff_dashboard.html")
        self.assertTrue(response.context["can_view_student_records"])
        self.assertTrue(response.context["can_create_exeat"])
        self.assertContains(response, self.house.name)
        for route_name in (
            "house_student_roster",
            "exeat_list",
            "exeat_create",
            "roll_call_sessions",
            "conduct_list",
            "incident_create",
        ):
            with self.subTest(route=route_name):
                self.assertContains(response, reverse(f"core:{route_name}"))
        self.assertNotContains(response, 'href="/students/"')
        self.assertNotContains(response, reverse("core:exeat_approvals"))
        self.assertNotContains(response, reverse("core:gate_security"))
        self.assertNotContains(response, "Student Exeat & Gate Register")
        for route_name in ("exeat_approvals", "gate_security"):
            with self.subTest(route=route_name):
                denied_response = self.client.get(reverse(f"core:{route_name}"))
                self.assertEqual(denied_response.status_code, 302)
                self.assertEqual(
                    denied_response["Location"],
                    reverse("core:dashboard"),
                )

    def test_gate_officer_student_search_is_school_wide_and_read_only(self):
        self.client.force_login(self.gate_officer)

        dashboard = self.client.get(reverse("core:gate_security"))
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, 'name="q"')

        response = self.client.get(
            reverse("core:student_search"),
            {"q": "Student"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.house_student.full_name)
        self.assertContains(response, self.other_student.full_name)
        self.assertContains(response, self.programme.name)
        self.assertContains(response, "View-only")
        self.assertContains(response, "House Master/Mistress")
        self.assertNotContains(response, "Select")

    def test_house_tutor_roster_and_student_record_are_house_scoped(self):
        self.client.force_login(self.tutor)

        roster_response = self.client.get(reverse("core:house_student_roster"))

        self.assertEqual(roster_response.status_code, 200)
        self.assertContains(roster_response, self.house_student.full_name)
        self.assertNotContains(roster_response, self.other_student.full_name)
        self.assertNotContains(roster_response, 'href="/students/"')

        other_record_response = self.client.get(
            reverse("core:student_record", args=[self.other_student.pk])
        )
        registry_response = self.client.get(reverse("core:student_registry"))

        self.assertEqual(other_record_response.status_code, 404)
        self.assertEqual(registry_response.status_code, 302)
        self.assertEqual(registry_response["Location"], reverse("core:dashboard"))

    def test_housemaster_can_assign_a_boarder_to_a_room_and_bed_in_house(self):
        room = DormitoryRoom.objects.create(
            dormitory=self.dormitory,
            name="Housemaster Room",
            capacity=2,
        )
        self.client.force_login(self.housemaster)

        roster = self.client.get(reverse("core:house_student_roster"))
        self.assertContains(
            roster,
            reverse("core:house_student_assignment", args=[self.house_student.pk]),
        )
        self.assertNotContains(
            roster,
            reverse("core:house_student_assignment", args=[self.other_student.pk]),
        )

        response = self.client.post(
            reverse("core:house_student_assignment", args=[self.house_student.pk]),
            {
                "dormitory": str(self.dormitory.pk),
                "room": str(room.pk),
                "bed_number": "1",
            },
        )

        self.assertRedirects(response, reverse("core:house_student_roster"))
        self.house_student.refresh_from_db()
        self.assertEqual(self.house_student.dormitory, self.dormitory)
        self.assertEqual(self.house_student.room, room)
        self.assertEqual(self.house_student.bed_number, 1)

        other_house_response = self.client.get(
            reverse("core:house_student_assignment", args=[self.other_student.pk])
        )
        self.assertEqual(other_house_response.status_code, 404)

    def test_global_search_hides_exeat_operations_from_non_admins(self):
        day_student = Student.objects.create(
            admission_no="TUTOR-DAY-001",
            index_number="TUTOR-DAY-IDX-001",
            full_name="House Day Student",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            residency=Student.ResidencyStatus.DAY,
        )
        self.client.force_login(self.tutor)

        boarder_response = self.client.get(
            reverse("core:global_search"),
            {"q": self.house_student.admission_no},
        )
        day_student_response = self.client.get(
            reverse("core:global_search"),
            {"q": day_student.admission_no},
        )

        self.assertContains(boarder_response, self.house_student.full_name)
        self.assertNotContains(boarder_response, reverse("core:exeat_create"))
        self.assertNotContains(boarder_response, "Exeat Passes")
        self.assertContains(day_student_response, day_student.full_name)
        self.assertNotContains(
            day_student_response,
            reverse("core:exeat_create"),
        )
        self.assertNotContains(day_student_response, "Exeat Passes")

    def test_house_tutor_exeat_and_conduct_registers_stay_house_scoped(self):
        now = timezone.now()
        Exeat.objects.create(
            student=self.house_student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=3),
            destination="Town",
            reason="House request",
        )
        Exeat.objects.create(
            student=self.other_student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=3),
            destination="Town",
            reason="Other house request",
        )
        DisciplinaryRecord.objects.create(
            student=self.house_student,
            offense="House incident",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Counseling",
        )
        DisciplinaryRecord.objects.create(
            student=self.other_student,
            offense="Other house incident",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Counseling",
        )
        self.client.force_login(self.tutor)

        exeat_response = self.client.get(reverse("core:exeat_list"))
        conduct_response = self.client.get(reverse("core:conduct_list"))

        self.assertEqual(exeat_response.status_code, 200)
        self.assertContains(exeat_response, self.house_student.full_name)
        self.assertNotContains(exeat_response, self.other_student.full_name)
        self.assertEqual(conduct_response.status_code, 200)
        self.assertContains(conduct_response, "House incident")
        self.assertNotContains(conduct_response, "Other house incident")

    def test_academic_head_dashboard_exposes_only_its_approved_workflows(self):
        self.client.force_login(self.other_staff)
        session = self.client.session
        session["active_workspace"] = "academic_head"
        session.save()
        admin_dashboard = self.client.get(
            reverse("core:dashboard"),
            {"stay": "1"},
        )
        self.assertRedirects(
            admin_dashboard,
            reverse("core:academic_head_dashboard"),
        )

        self.client.force_login(self.academic_head)

        dashboard_redirect = self.client.get(
            reverse("core:dashboard"),
            {"stay": "1"},
        )
        self.assertRedirects(
            dashboard_redirect,
            reverse("core:academic_head_dashboard"),
        )

        response = self.client.get(reverse("core:academic_head_dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_view_conduct"])
        self.assertTrue(response.context["can_access_student_registry"])
        self.assertTrue(response.context["can_review_teacher_incidents"])
        self.assertFalse(response.context["can_manage_students"])
        for route_name in (
            "student_registry",
            "conduct_list",
            "teacher_incident_list",
        ):
            with self.subTest(route=route_name):
                self.assertContains(response, reverse(f"core:{route_name}"))
        self.assertContains(response, 'aria-label="Dashboard"')
        self.assertNotContains(response, 'aria-label="Academic Head"')
        self.assertNotContains(response, reverse("core:configuration"))
        configuration_response = self.client.get(reverse("core:configuration"))
        self.assertEqual(configuration_response.status_code, 302)
        self.assertEqual(
            configuration_response["Location"],
            reverse("core:dashboard"),
        )

    def test_academic_head_can_manage_conduct_across_houses(self):
        DisciplinaryRecord.objects.create(
            student=self.house_student,
            offense="House conduct case",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Counseling",
        )
        DisciplinaryRecord.objects.create(
            student=self.other_student,
            offense="Other house conduct case",
            severity=DisciplinaryRecord.Severity.MAJOR,
            action_taken="Leadership review",
        )
        self.client.force_login(self.academic_head)

        response = self.client.get(reverse("core:conduct_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "House conduct case")
        self.assertContains(response, "Other house conduct case")

        create_response = self.client.post(
            reverse("core:incident_create"),
            {
                "student": str(self.other_student.pk),
                "offense": "Academic Head conduct case",
                "severity": DisciplinaryRecord.Severity.MINOR,
                "action_taken": "Counseling",
                "description": "Reviewed by Academic Head.",
            },
        )

        self.assertRedirects(create_response, reverse("core:conduct_list"))
        created_record = DisciplinaryRecord.objects.get(
            offense="Academic Head conduct case"
        )
        self.assertEqual(created_record.student, self.other_student)


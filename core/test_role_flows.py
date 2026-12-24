"""Each role can reach, open and finish the work its screens offer."""

import re
from datetime import timedelta
from unittest.mock import patch

from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import (
    create_guardian,
    create_house,
    create_staff,
)
from core.models import (
    AcademicTerm,
    Department,
    DisciplinaryCode,
    Dormitory,
    DormitoryCapacityException,
    Exeat,
    ExeatConfirmation,
    FormMasterAssignment,
    StaffRole,
    Student,
    Subject,
    TeacherClassification,
    TeacherIncidentReport,
)
from core.services.guidance import refer_student
from core.test_school_type_views import SchoolTypeFixture


class RoleFlowFixture(SchoolTypeFixture):
    def setUp(self):
        super().setUp()
        self.house = create_house("Alpha")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Dorm A",
            gender=Dormitory.GenderBlock.choices[0][0],
            capacity=10,
        )
        self.other_house = create_house("Beta")
        self.class_group = next(iter(self.classes.values()))
        residency = Student.ResidencyStatus
        self.boarder = self.student("B1", "Kofi Boarder", residency.BOARDING)
        self.day_student = self.student("D1", "Kofi Daystudent", residency.DAY)

    def student(self, admission_no, full_name, residency):
        is_shs = self.class_group.school_level == "SHS"
        if not is_shs:
            residency = Student.ResidencyStatus.DAY
        return Student.objects.create(
            admission_no=admission_no,
            index_number=f"IX-{admission_no}",
            full_name=full_name,
            gender=Student.Gender.MALE,
            residency=residency,
            house=self.house if is_shs else None,
            dormitory=(
                self.dormitory
                if residency == Student.ResidencyStatus.BOARDING
                else None
            ),
            class_group=self.class_group,
            programme=self.class_group.programme,
            guardian=create_guardian(),
        )

    def staff(self, username, role, *, teaches=False, **kwargs):
        user = create_staff(username, role=role, **kwargs)
        if teaches:
            user.profile.is_teacher = True
            user.profile.save(update_fields=["is_teacher"])
            self.assign_subject(user)
        return user

    def assign_subject(self, user):
        # One teacher per subject and class, so each teacher gets a new subject.
        department, _ = Department.objects.get_or_create(
            name="Languages", defaults={"code": "LANG"}
        )
        number = Subject.objects.count() + 1
        subject = Subject.objects.create(
            name=f"Subject {number}", code=f"S{number}", department=department
        )
        TeacherClassification.objects.create(
            teacher=user.profile,
            academic_year=self.year,
            subject=subject,
            class_group=self.class_group,
        )

    def signed_in(self, user, workspace=None):
        client = self.client_for(user)
        if workspace:
            response = client.post(
                reverse("core:switch_workspace"), {"workspace": workspace}
            )
            self.assertEqual(client.session["active_workspace"], workspace)
            self.assertEqual(response.status_code, 302)
        return client

    def make_exeat(self, created_by, student=None):
        now = timezone.now()
        with patch.object(Exeat, "full_clean"):
            exeat = Exeat.objects.create(
                student=student or self.boarder,
                academic_term=AcademicTerm.objects.filter(is_current=True).first(),
                exeat_type=Exeat.ExeatType.TOWN,
                expected_departure=now + timedelta(hours=1),
                expected_return=now + timedelta(hours=4),
                destination="Town",
                reason="Errand",
                status=Exeat.Status.PENDING,
                created_by=created_by,
            )
        ExeatConfirmation.objects.create(exeat=exeat, confirmation_type="teacher")
        return exeat

    def sidebar(self, response):
        page = response.content.decode()
        start = page.index("<!-- Main Navigation Items -->")
        return page[start : page.index("<!-- Pinned Bottom Utility", start)]


class IncidentSearchTests(RoleFlowFixture):
    def search(self, client, mode="incident"):
        return client.get(
            reverse("core:student_search"), {"q": "Kofi", "mode": mode}
        )

    def test_incident_forms_ask_for_the_incident_search(self):
        client = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        response = client.get(reverse("core:incident_create"))
        self.assertContains(
            response, f'hx-get="{reverse("core:student_search")}?mode=incident"'
        )
        response = client.get(
            reverse("core:incident_create"), headers={"HX-Request": "true"}
        )
        self.assertContains(response, "?mode=incident")

    def test_conduct_staff_can_select_boarders_and_day_students(self):
        users = {
            "admin": self.staff("admin", StaffRole.ADMIN),
            "head": self.staff("head", StaffRole.ACADEMIC_HEAD),
            "house": self.staff("house", StaffRole.HOUSEMASTER, house=self.house),
        }
        for name, user in users.items():
            with self.subTest(name):
                response = self.search(self.signed_in(user))
                self.assertContains(response, "Kofi Boarder")
                self.assertContains(response, "Kofi Daystudent")
                self.assertContains(response, 'selectStudent(', count=2)

    def test_housemaster_does_not_find_another_house(self):
        other = self.staff("other", StaffRole.HOUSEMASTER, house=self.other_house)
        response = self.search(self.signed_in(other))
        self.assertNotContains(response, "Kofi Boarder")
        self.assertNotContains(response, "Kofi Daystudent")

    def test_other_searches_stay_closed_to_the_new_users(self):
        head = self.signed_in(self.staff("head", StaffRole.ACADEMIC_HEAD))
        self.assertEqual(self.search(head, mode="").status_code, 403)
        teacher = self.signed_in(self.staff("teacher", StaffRole.TEACHER))
        self.assertEqual(self.search(teacher).status_code, 403)

    def test_exeat_search_still_leaves_out_day_students(self):
        admin = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        response = self.search(admin, mode="")
        self.assertContains(response, "Kofi Boarder")
        self.assertNotContains(response, "Kofi Daystudent")


class BasicSchoolIncidentSearchTests(RoleFlowFixture):
    levels = ("PRIMARY", "JHS")

    def test_basic_school_staff_can_find_a_student(self):
        for role in (StaffRole.ADMIN, StaffRole.ACADEMIC_HEAD):
            with self.subTest(role):
                client = self.signed_in(self.staff(role.lower(), role))
                response = client.get(
                    reverse("core:student_search"), {"q": "Kofi", "mode": "incident"}
                )
                self.assertContains(response, 'selectStudent(', count=2)
                self.assertNotContains(response, "Day Student")

    def test_basic_school_has_no_gate_duty_link(self):
        client = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        response = client.get(reverse("core:dashboard"), follow=True)
        self.assertNotContains(response, reverse("core:gate_duty_assignments"))


class TeacherSignOffTests(RoleFlowFixture):
    def setUp(self):
        super().setUp()
        self.tutor = self.staff("tutor", StaffRole.HOUSE_TUTOR, house=self.house)
        self.exeat = self.make_exeat(self.tutor)
        self.detail = reverse("core:exeat_detail", args=[self.exeat.pk])

    def assert_can_sign_off(self, client, dashboard):
        self.assertContains(client.get(reverse(dashboard)), "Waiting for Your Sign-off")
        self.assertContains(
            client.get(reverse("core:exeat_list")), self.exeat.exeat_number
        )
        self.assertContains(
            client.get(self.detail), 'name="confirmation_type" value="teacher"'
        )
        response = client.post(
            reverse("core:exeat_confirmation", args=[self.exeat.pk]),
            {"confirmation_type": "teacher", "status": "confirmed"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.exeat.confirmations.get(confirmation_type="teacher").status,
            ExeatConfirmation.Status.CONFIRMED,
        )
        self.assertNotContains(
            client.get(reverse(dashboard)), "Waiting for Your Sign-off"
        )

    def test_class_teacher_finds_and_signs_the_pass(self):
        teacher = self.staff("teacher", StaffRole.TEACHER, teaches=True)
        self.assert_can_sign_off(self.signed_in(teacher), "core:teaching_hub")

    def test_form_master_finds_and_signs_the_pass(self):
        master = self.staff("master", StaffRole.FORM_MASTER)
        FormMasterAssignment.objects.create(
            academic_year=self.year,
            class_group=self.class_group,
            teacher=master.profile,
        )
        self.assert_can_sign_off(
            self.signed_in(master, "form_master"), "core:form_master_dashboard"
        )

    def test_heads_and_other_house_staff_who_teach_can_sign(self):
        users = (
            self.staff("hod", StaffRole.HOD, teaches=True),
            self.staff("head", StaffRole.ACADEMIC_HEAD, teaches=True),
            self.staff(
                "house",
                StaffRole.HOUSEMASTER,
                teaches=True,
                house=self.other_house,
            ),
        )
        for user in users:
            with self.subTest(user.username):
                ExeatConfirmation.objects.update(
                    status=ExeatConfirmation.Status.PENDING, confirmed_by=None
                )
                self.assert_can_sign_off(
                    self.signed_in(user, "teaching"), "core:teaching_hub"
                )

    def test_teacher_of_another_class_does_not_see_the_pass(self):
        stranger = self.signed_in(self.staff("stranger", StaffRole.TEACHER))
        self.assertEqual(stranger.get(self.detail).status_code, 404)
        self.assertNotContains(
            stranger.get(reverse("core:exeat_list")), self.exeat.exeat_number
        )

    def test_housemaster_scope_is_unchanged_in_the_boarding_workspace(self):
        user = self.staff(
            "house", StaffRole.HOUSEMASTER, teaches=True, house=self.other_house
        )
        client = self.signed_in(user, "boarding")
        self.assertEqual(client.get(self.detail).status_code, 404)

    def test_heads_who_teach_can_request_an_exeat(self):
        for role in (StaffRole.HOD, StaffRole.ACADEMIC_HEAD):
            with self.subTest(role):
                user = self.staff(role.lower(), role, teaches=True)
                client = self.signed_in(user, "teaching")
                self.assertEqual(
                    client.get(reverse("core:exeat_create")).status_code, 200
                )
                self.assertContains(
                    client.get(reverse("core:student_search"), {"q": "Kofi"}),
                    "Kofi Boarder",
                )

    def test_heads_who_do_not_teach_still_have_no_exeats(self):
        for role in (StaffRole.HOD, StaffRole.ACADEMIC_HEAD):
            with self.subTest(role):
                user = self.staff(role.lower(), role)
                user.profile.is_teacher = False
                user.profile.save(update_fields=["is_teacher"])
                client = self.signed_in(user)
                self.assertNotEqual(
                    client.get(reverse("core:exeat_list")).status_code, 200
                )


class RoleLinkTests(RoleFlowFixture):
    def test_class_results_are_linked(self):
        broadsheet = reverse("core:class_broadsheet", args=[self.class_group.pk])
        report_card = reverse("core:student_report_card", args=[self.boarder.pk])
        head = self.signed_in(self.staff("head", StaffRole.ACADEMIC_HEAD))
        self.assertContains(
            head.get(reverse("core:academic_head_dashboard")), broadsheet
        )
        master = self.staff("master", StaffRole.FORM_MASTER)
        FormMasterAssignment.objects.create(
            academic_year=self.year,
            class_group=self.class_group,
            teacher=master.profile,
        )
        master = self.signed_in(master, "form_master")
        self.assertContains(
            master.get(reverse("core:form_master_dashboard")), broadsheet
        )
        for client in (head, master):
            response = client.get(broadsheet)
            self.assertContains(response, report_card)
            self.assertEqual(client.get(report_card).status_code, 200)

    def test_admin_menu_has_gate_duty(self):
        client = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        url = reverse("core:gate_duty_assignments")
        self.assertIn(url, self.sidebar(client.get(reverse("core:dashboard"), follow=True)))
        self.assertEqual(client.get(url).status_code, 200)

    def test_dashboard_is_the_first_menu_item(self):
        users = (
            (self.staff("teacher", StaffRole.TEACHER, teaches=True), None),
            (self.staff("hod", StaffRole.HOD), None),
            (self.staff("head", StaffRole.ACADEMIC_HEAD), None),
            (self.staff("admin", StaffRole.ADMIN), None),
        )
        for user, workspace in users:
            with self.subTest(user.username):
                client = self.signed_in(user, workspace)
                menu = self.sidebar(client.get(reverse("core:dashboard"), follow=True))
                labels = re.findall(r'aria-label="([^"]+)"', menu)
                self.assertEqual(labels[0], "Dashboard")
                self.assertEqual(labels.count("Dashboard"), 1)

    def test_house_tutor_is_not_offered_disputes(self):
        client = self.signed_in(
            self.staff("tutor", StaffRole.HOUSE_TUTOR, house=self.house)
        )
        url = reverse("core:dispute_cases")
        self.assertNotContains(client.get(reverse("core:dashboard"), follow=True), url)
        self.assertNotContains(client.get(reverse("core:conduct_list")), url)

    def test_housemaster_who_teaches_keeps_boarding_links_in_boarding(self):
        user = self.staff(
            "house", StaffRole.HOUSEMASTER, teaches=True, house=self.house
        )
        url = reverse("core:roll_call_staff_assignments")
        teaching = self.signed_in(user, "teaching")
        self.assertNotContains(teaching.get(reverse("core:teaching_hub")), url)
        boarding = self.signed_in(user, "boarding")
        self.assertIn(
            url, self.sidebar(boarding.get(reverse("core:dashboard"), follow=True))
        )

    def test_boarding_alerts_offer_the_workspace_that_opens_them(self):
        user = self.staff(
            "house", StaffRole.HOUSEMASTER, teaches=True, house=self.house
        )
        exeat = self.make_exeat(self.staff("admin", StaffRole.ADMIN))
        # Only the housemaster's approval is due, not a sign-off.
        exeat.confirmations.all().delete()
        detail = reverse("core:exeat_detail", args=[exeat.pk])

        teaching = self.signed_in(user, "teaching").get(reverse("core:teaching_hub"))
        self.assertContains(teaching, "to act on these alerts")
        self.assertNotContains(teaching, f'href="{detail}"')

        client = self.signed_in(user, "boarding")
        boarding = client.get(reverse("core:dashboard"), follow=True)
        self.assertNotContains(boarding, "to act on these alerts")
        self.assertContains(boarding, f'href="{detail}"')
        self.assertEqual(client.get(detail).status_code, 200)

    def test_academic_head_who_teaches_gets_no_dead_buttons(self):
        head = self.staff("head", StaffRole.ACADEMIC_HEAD, teaches=True)
        TeacherIncidentReport.objects.create(
            student=self.boarder,
            academic_term=AcademicTerm.objects.filter(is_current=True).first(),
            severity=DisciplinaryCode.Severity.choices[0][0],
            reported_by=head,
            offense="Lateness",
            description="Late to class",
        )
        exeat = self.make_exeat(head)
        client = self.signed_in(head, "academic_head")
        self.assertNotContains(
            client.get(reverse("core:teacher_incident_list")),
            reverse("core:teacher_incident_create"),
        )
        record = client.get(reverse("core:student_record", args=[self.boarder.pk]))
        self.assertContains(record, exeat.exeat_number)
        self.assertNotContains(record, reverse("core:exeat_detail", args=[exeat.pk]))
        subject = head.profile.teaching_classifications.get().subject
        marks = client.get(
            reverse("core:subject_assessment", args=[self.class_group.pk, subject.pk])
        )
        self.assertEqual(marks.status_code, 200)

        client = self.signed_in(head, "teaching")
        self.assertContains(
            client.get(reverse("core:teacher_incident_list")),
            reverse("core:teacher_incident_create"),
        )

    def test_whatsapp_inbox_hides_configuration_from_the_domestic_head(self):
        for role, shown in ((StaffRole.ADMIN, True), (StaffRole.DOMESTIC_HEAD, False)):
            with self.subTest(role):
                client = self.signed_in(self.staff(role.lower(), role))
                response = client.get(reverse("core:whatsapp_inbox"))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    "Manage Help Topics" in response.content.decode(), shown
                )


class GuidanceMenuTests(RoleFlowFixture):
    def menu(self, user, workspace=None):
        response = self.signed_in(user, workspace).get(
            reverse("core:dashboard"), follow=True
        )
        self.assertEqual(response.status_code, 200)
        return self.sidebar(response)

    def test_each_role_is_offered_a_guidance_page_that_opens(self):
        users = {
            "guidance_cases": [
                self.staff("counsellor", StaffRole.COUNSELLOR),
                self.staff("admin", StaffRole.ADMIN),
            ],
            "guidance_referrals": [
                self.staff("teacher", StaffRole.TEACHER, teaches=True),
                self.staff("master", StaffRole.FORM_MASTER),
                self.staff("house", StaffRole.HOUSEMASTER, house=self.house),
                self.staff("tutor", StaffRole.HOUSE_TUTOR, house=self.house),
                self.staff("domestic", StaffRole.DOMESTIC_HEAD),
                self.staff("academic", StaffRole.ACADEMIC_HEAD),
                self.staff("medical", StaffRole.MEDICAL),
            ],
        }
        for name, people in users.items():
            url = reverse(f"core:{name}")
            for user in people:
                with self.subTest(user.username):
                    self.assertIn(f'href="{url}"', self.menu(user))
                    client = self.signed_in(user)
                    self.assertEqual(client.get(url).status_code, 200)
                    self.assertEqual(
                        client.get(reverse("core:guidance_refer_search")).status_code,
                        200,
                    )

    def test_other_roles_are_not_offered_guidance(self):
        for role in (StaffRole.GATE_OFFICER, StaffRole.BURSAR):
            with self.subTest(role):
                self.assertNotIn(
                    "/guidance/", self.menu(self.staff(role.lower(), role))
                )

    def test_counsellor_alert_opens_the_case(self):
        counsellor = self.staff("counsellor", StaffRole.COUNSELLOR)
        teacher = self.staff("teacher", StaffRole.TEACHER, teaches=True)
        referral = refer_student(
            self.boarder, actor=teacher, topic="other", details="Quiet lately"
        )
        url = reverse("core:guidance_case_detail", args=[referral.case_id])
        client = self.signed_in(counsellor)
        page = client.get(reverse("core:dashboard"))
        self.assertContains(page, "New guidance referral")
        self.assertContains(page, url)
        self.assertEqual(client.get(url).status_code, 200)


class CapacityExceptionFlowTests(RoleFlowFixture):
    def post(self, client, **changes):
        now = timezone.localtime()
        data = {
            "dormitory": self.dormitory.pk,
            "additional_capacity": 2,
            "starts_at": now.strftime("%Y-%m-%dT%H:%M"),
            "ends_at": (now + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"),
            "reason": "Repairs in another dormitory",
            **changes,
        }
        return client.post(
            reverse("core:dormitory_capacity_exceptions"), data, follow=True
        )

    def test_domestic_head_stays_on_the_page_after_saving(self):
        client = self.signed_in(self.staff("domestic", StaffRole.DOMESTIC_HEAD))
        response = self.post(client)
        self.assertEqual(DormitoryCapacityException.objects.count(), 1)
        self.assertEqual(
            response.redirect_chain[-1][0],
            reverse("core:dormitory_capacity_exceptions"),
        )
        self.assertNotIn("denied", self.messages(response).lower())

    def test_domestic_head_sees_what_to_correct(self):
        client = self.signed_in(self.staff("domestic", StaffRole.DOMESTIC_HEAD))
        response = self.post(client, reason="")
        self.assertEqual(DormitoryCapacityException.objects.count(), 0)
        self.assertEqual(response.redirect_chain, [])
        self.assertTrue(response.context["form"].errors["reason"])

    def messages(self, response):
        return " ".join(str(m) for m in get_messages(response.wsgi_request)) + " ".join(
            str(m) for m in (response.context or {}).get("messages", [])
        )

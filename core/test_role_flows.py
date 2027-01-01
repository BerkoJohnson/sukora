"""Each role can reach, open and finish the work its screens offer."""

import re
from datetime import timedelta
from unittest.mock import patch

from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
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
    DormitoryRoom,
    Exeat,
    ExeatConfirmation,
    FormMasterAssignment,
    SMSDelivery,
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


class GuardianPhonePrivacyTests(RoleFlowFixture):
    """Teaching staff can request an exeat without seeing the parent's number."""

    PHONE = "233200000222"

    def users(self):
        return {
            "teacher": (self.staff("teacher", StaffRole.TEACHER, teaches=True), False),
            "form master": (self.staff("master", StaffRole.FORM_MASTER), False),
            "teaching hod": (self.staff("hod", StaffRole.HOD, teaches=True), False),
            "housemaster": (
                self.staff("house", StaffRole.HOUSEMASTER, house=self.house),
                True,
            ),
            "admin": (self.staff("admin", StaffRole.ADMIN), True),
        }

    def assert_phone(self, response, shown):
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.PHONE in response.content.decode(), shown)

    def test_exeat_search_and_form(self):
        for name, (user, shown) in self.users().items():
            with self.subTest(name):
                workspace = "teaching" if user.profile.role == StaffRole.HOD else None
                client = self.signed_in(user, workspace)
                found = client.get(reverse("core:student_search"), {"q": "Kofi"})
                self.assertContains(found, "selectStudent(", count=1)
                self.assertContains(found, "Test Guardian")
                self.assert_phone(found, shown)
                form = client.get(
                    reverse("core:exeat_create"), {"student_id": self.boarder.pk}
                )
                self.assertContains(form, "Kofi Boarder")
                self.assert_phone(form, shown)

    def test_exeat_details(self):
        teacher = self.staff("teacher", StaffRole.TEACHER, teaches=True)
        house = self.staff("house", StaffRole.HOUSEMASTER, house=self.house)
        exeat = self.make_exeat(teacher)
        detail = reverse("core:exeat_detail", args=[exeat.pk])
        sms = SMSDelivery.objects.create(
            exeat=exeat,
            event_type=SMSDelivery.EventType.REQUESTED,
            phone_number=f"+{self.PHONE}",
            message="Consent link",
            last_error=f"Rejected +{self.PHONE}",
            dedupe_key="guardian-phone-privacy",
        )
        answered = {
            "guardian_decision": "approved",
            "guardian_decided_at": timezone.now(),
            "guardian_decision_phone": f"+{self.PHONE}",
        }
        states = [("generated", {"guardian_decision_phone": f"+{self.PHONE}"})]
        states += [(status, {}) for status in ("queued", "sent", "failed")]
        states += [
            ("by phone", {**answered, "guardian_decision_channel": "phone_call"}),
            ("online", answered),
        ]
        blank = dict.fromkeys(answered) | {
            "guardian_decision": "",
            "guardian_decision_phone": "",
            "guardian_decision_channel": "",
            "guardian_decision_token_hash": "a" * 64,
        }
        for state, changes in states:
            Exeat.objects.filter(pk=exeat.pk).update(**{**blank, **changes})
            if state in ("queued", "sent", "failed"):
                SMSDelivery.objects.filter(pk=sms.pk).update(
                    exeat=exeat, status=state
                )
            else:
                SMSDelivery.objects.filter(pk=sms.pk).update(exeat=None)
            for user, shown in ((teacher, False), (house, True)):
                with self.subTest(state=state, user=user.username):
                    self.assert_phone(self.signed_in(user).get(detail), shown)


class BedAssignmentAccessTests(RoleFlowFixture):
    def test_house_tutor_cannot_assign_a_bed(self):
        room = DormitoryRoom.objects.create(
            dormitory=self.dormitory, name="Room 1", capacity=4
        )
        assign = reverse(
            "core:house_assign_vacant_bed", args=[self.house.pk, room.pk, 2]
        )
        chart = reverse("core:house_bunk_chart", args=[self.house.pk])

        tutor = self.signed_in(
            self.staff("tutor", StaffRole.HOUSE_TUTOR, house=self.house)
        )
        self.assertNotContains(tutor.get(chart), assign)
        self.assertEqual(tutor.get(assign).status_code, 302)
        tutor.post(assign, {"student_id": self.boarder.pk})
        self.boarder.refresh_from_db()
        self.assertIsNone(self.boarder.room)
        self.assertIsNone(self.boarder.bed_number)

        housemaster = self.signed_in(
            self.staff("house", StaffRole.HOUSEMASTER, house=self.house)
        )
        self.assertContains(housemaster.get(chart), assign)
        housemaster.post(assign, {"student_id": self.boarder.pk})
        self.boarder.refresh_from_db()
        self.assertEqual(self.boarder.bed_number, 2)


class BlankCapacityTests(RoleFlowFixture):
    def test_blank_capacity_is_reported_instead_of_crashing(self):
        room = DormitoryRoom.objects.create(
            dormitory=self.dormitory, name="Room 1", capacity=4
        )
        client = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        for entity, record in (("room", room), ("dormitory", self.dormitory)):
            with self.subTest(entity):
                before = record.capacity
                response = client.post(
                    reverse(
                        "core:configuration_entity_update", args=[entity, record.pk]
                    ),
                    {
                        "house": self.house.pk,
                        "dormitory": self.dormitory.pk,
                        "gender": self.dormitory.gender,
                        "name": record.name,
                        "capacity": "",
                    },
                )
                self.assertLess(response.status_code, 500)
                record.refresh_from_db()
                self.assertEqual(record.capacity, before)
                with self.assertRaises(ValidationError) as caught:
                    record.capacity = None
                    record.full_clean()
                self.assertIn("capacity", caught.exception.message_dict)


class DeadAndMissingLinkTests(RoleFlowFixture):
    def test_marks_page_goes_back_to_a_page_that_opens(self):
        teacher = self.staff("teacher", StaffRole.TEACHER, teaches=True)
        hod = self.staff("hod", StaffRole.HOD)
        Department.objects.filter(name="Languages").update(head=hod.profile)
        users = (
            (teacher, reverse("core:teaching_hub"), "Teaching Hub"),
            (hod, reverse("core:hod_dashboard"), "Dashboard"),
            (
                self.staff("head", StaffRole.ACADEMIC_HEAD),
                reverse("core:academic_head_dashboard"),
                "Dashboard",
            ),
            (self.staff("admin", StaffRole.ADMIN), reverse("core:dashboard"), "Dashboard"),
        )
        subject = teacher.profile.teaching_classifications.get().subject
        marks = reverse(
            "core:subject_assessment", args=[self.class_group.pk, subject.pk]
        )
        for user, back, label in users:
            with self.subTest(user.username):
                client = self.signed_in(user)
                page = client.get(marks)
                self.assertRegex(
                    page.content.decode(),
                    rf'<a href="{re.escape(back)}"[^>]*>&larr; {label}</a>',
                )
                self.assertEqual(client.get(back).status_code, 200)

    def test_housemaster_who_teaches_gets_no_boarding_links_while_teaching(self):
        user = self.staff(
            "house", StaffRole.HOUSEMASTER, teaches=True, house=self.house
        )
        self.make_exeat(user)
        links = (
            f'href="{reverse("core:exeat_approvals")}"',
            f'href="{reverse("core:student_record", args=[self.boarder.pk])}"',
        )
        teaching = self.signed_in(user, "teaching").get(reverse("core:exeat_list"))
        self.assertContains(teaching, "Kofi Boarder")
        client = self.signed_in(user, "boarding")
        boarding = client.get(reverse("core:exeat_list"))
        for link in links:
            with self.subTest(link):
                self.assertNotContains(teaching, link)
                self.assertContains(boarding, link)
                self.assertEqual(client.get(link[6:-1]).status_code, 200)

    def test_only_the_open_page_is_highlighted(self):
        client = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        pages = {
            reverse("core:dashboard"): "Dashboard",
            reverse("finance:fees_dashboard"): "School Fees",
            reverse("core:incident_create"): "Student Conduct",
            reverse("core:teacher_incident_list"): "Teacher Reports",
            reverse("core:exeat_review_queue"): "Override Reviews",
            reverse("core:movement_concerns"): "Public Concerns",
            reverse("core:parent_follow_ups"): "Parent Follow-ups",
            reverse("core:activity_history"): "Reports &amp; Stats",
            reverse("core:grading_scales"): "Configuration",
        }
        for url, label in pages.items():
            with self.subTest(label):
                menu = self.sidebar(client.get(url))
                current = [
                    tag for tag in re.findall(r"<a\b[^>]*>", menu) if "aria-current" in tag
                ]
                self.assertEqual(len(current), 1, current)
                self.assertIn(f'aria-label="{label}"', current[0])

    def test_override_reviews_are_offered_to_those_who_can_open_them(self):
        url = reverse("core:exeat_review_queue")
        for role, shown in (
            (StaffRole.ADMIN, True),
            (StaffRole.DOMESTIC_HEAD, True),
            (StaffRole.SENIOR_HOUSEMASTER, False),
        ):
            with self.subTest(role):
                client = self.signed_in(self.staff(role.lower(), role))
                page = client.get(reverse("core:dashboard"), follow=True)
                self.assertEqual(url in self.sidebar(page), shown)
                if shown:
                    self.assertEqual(client.get(url).status_code, 200)

    def test_every_link_has_an_icon_and_stays_when_the_menu_is_collapsed(self):
        for role in (StaffRole.ADMIN, StaffRole.BURSAR):
            client = self.signed_in(self.staff(role.lower(), role))
            menu = self.sidebar(client.get(reverse("core:dashboard"), follow=True))
            links = re.findall(r"(<a\b[^>]*>)(.*?)</a>", menu, re.DOTALL)
            self.assertTrue([tag for tag, _ in links if "ml-7" in tag])
            for tag, inside in links:
                self.assertIn("<svg", inside, tag)
                self.assertNotIn('x-show="!sidebarCollapsed"', tag)

    def test_roll_call_corrections_are_linked(self):
        url = reverse("core:roll_call_corrections")
        domestic = self.signed_in(self.staff("domestic", StaffRole.DOMESTIC_HEAD))
        self.assertContains(
            domestic.get(reverse("core:dashboard"), follow=True), f'href="{url}"'
        )
        housemaster = self.signed_in(
            self.staff("house", StaffRole.HOUSEMASTER, house=self.house)
        )
        sessions = reverse("core:roll_call_sessions")
        self.assertContains(housemaster.get(sessions), f'href="{url}"')
        self.assertEqual(housemaster.get(url).status_code, 200)
        tutor = self.signed_in(
            self.staff("tutor", StaffRole.HOUSE_TUTOR, house=self.house)
        )
        self.assertNotContains(tutor.get(sessions), f'href="{url}"')


class HomeAndMenuTests(RoleFlowFixture):
    GROUPS = ("students", "academics", "boarding", "welfare", "fees", "settings")

    def home(self, user, workspace=None):
        return self.signed_in(user, workspace).get(reverse("core:dashboard"), follow=True)

    def links(self, response):
        return re.findall(r'<a href="([^"]+)"', self.sidebar(response))

    def test_every_role_has_one_highlighted_dashboard(self):
        homes = {
            StaffRole.ADMIN: "core:dashboard",
            StaffRole.ACADEMIC_HEAD: "core:academic_head_dashboard",
            StaffRole.DOMESTIC_HEAD: "core:domestic_head_dashboard",
            StaffRole.SENIOR_HOUSEMASTER: "core:dashboard",
            StaffRole.HOUSEMASTER: "core:dashboard",
            StaffRole.HOUSE_TUTOR: "core:dashboard",
            StaffRole.FORM_MASTER: "core:form_master_dashboard",
            StaffRole.TEACHER: "core:teaching_hub",
            StaffRole.MEDICAL: "core:sick_bay_visits",
            StaffRole.COUNSELLOR: "core:dashboard",
            StaffRole.BURSAR: "finance:fees_dashboard",
            StaffRole.GATE_OFFICER: "core:gate_dashboard",
        }
        for role, name in homes.items():
            with self.subTest(role):
                house_role = role in (StaffRole.HOUSEMASTER, StaffRole.HOUSE_TUTOR)
                page = self.home(
                    self.staff(role.lower(), role, house=self.house if house_role else None)
                )
                self.assertEqual(page.status_code, 200)
                self.assertEqual(page.request["PATH_INFO"], reverse(name))
                self.assertEqual(self.links(page).count(reverse(name)), 1)
                current = [
                    tag
                    for tag in re.findall(r"<a\b[^>]*>", self.sidebar(page))
                    if "aria-current" in tag
                ]
                self.assertEqual(len(current), 1, current)
                self.assertIn('aria-label="Dashboard"', current[0])

    def test_only_the_admin_menu_is_grouped(self):
        menu = self.sidebar(self.home(self.staff("admin", StaffRole.ADMIN)))
        for key in self.GROUPS:
            with self.subTest(key):
                self.assertEqual(menu.count(f'id="nav-group-{key}"'), 1)
        self.assertEqual(menu.count("<div"), menu.count("</div>"))
        for role in (StaffRole.DOMESTIC_HEAD, StaffRole.BURSAR, StaffRole.TEACHER):
            with self.subTest(role):
                menu = self.sidebar(self.home(self.staff(role.lower(), role)))
                self.assertNotIn("nav-group-", menu)
                self.assertEqual(menu.count("<div"), menu.count("</div>"))

    def test_every_menu_link_opens(self):
        for role in StaffRole.values:
            house_role = role in (StaffRole.HOUSEMASTER, StaffRole.HOUSE_TUTOR)
            user = self.staff(role.lower(), role, house=self.house if house_role else None)
            client = self.signed_in(user)
            page = client.get(reverse("core:dashboard"), follow=True)
            # The support desk only exists on the hosted service.
            support = reverse("core:tenant_support")
            for link in set(self.links(page)) - {support}:
                with self.subTest(role=role, link=link):
                    self.assertEqual(client.get(link).status_code, 200)

    def test_added_links(self):
        reports = reverse("core:teacher_incident_list")
        teaching_hod = self.staff("hod", StaffRole.HOD, teaches=True)
        self.assertIn(reports, self.links(self.home(teaching_hod, "hod")))
        # The page lists only their own reports, so it is empty without teaching.
        plain_hod = self.staff("plain", StaffRole.HOD)
        self.assertNotIn(reports, self.links(self.home(plain_hod)))
        form_master = self.staff("master", StaffRole.FORM_MASTER)
        self.assertIn(
            reverse("core:teacher_student_lookup"), self.links(self.home(form_master))
        )

    def test_housemaster_page_is_named_after_the_house(self):
        user = self.staff("house", StaffRole.HOUSEMASTER, house=self.house)
        page = self.home(user)
        self.assertContains(page, "Alpha</h1>")
        self.assertNotContains(page, "Campus dashboard")

    def test_unassigned_staff_have_no_search_bar(self):
        search = reverse("core:global_search")
        self.assertNotContains(self.home(self.staff("new", StaffRole.UNASSIGNED)), search)
        self.assertContains(self.home(self.staff("admin", StaffRole.ADMIN)), search)

    def test_teacher_is_told_when_academic_features_are_off(self):
        client = self.signed_in(self.staff("teacher", StaffRole.TEACHER, teaches=True))
        with patch(
            "tenancy.entitlements._subscription_enables",
            side_effect=lambda key, **kwargs: key != "academic_features",
        ):
            page = client.get(reverse("core:dashboard"), follow=True)
            self.assertTemplateUsed(page, "core/access_pending.html")


class BasicSchoolMenuTests(RoleFlowFixture):
    levels = ("PRIMARY", "JHS")

    def test_there_is_no_boarding_group(self):
        client = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        menu = self.sidebar(client.get(reverse("core:dashboard")))
        self.assertNotIn("nav-group-boarding", menu)
        self.assertIn("nav-group-students", menu)
        self.assertEqual(menu.count("<div"), menu.count("</div>"))

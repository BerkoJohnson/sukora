"""Several Senior Housemasters (D42) and pupils without an index number (D43)."""

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.urls import reverse

from core.api.tests.factories import create_house, create_staff, create_student
from core.forms import ExeatApprovalForm, StaffAccountForm, StudentRegistrationForm
from core.models import (
    Campus,
    ClassGroup,
    HouseMaster,
    StaffInvite,
    StaffRole,
    Student,
    get_approvable_pending_for_user,
    senior_housemasters_for,
)
from core.permissions import can_approve_exeat_check
from core.services.student_completeness import (
    student_information_completeness_percentage,
)
from core.services.student_import import import_student_roster
from core.services.whatsapp import _build_housemaster_contact_reply
from core.test_school_type_views import SchoolTypeFixture
from core.test_staff_invites import PAGE, InviteFixture

SENIOR = StaffRole.SENIOR_HOUSEMASTER
JHS_SCHOOL = ("KG", "PRIMARY", "JHS")
MIXED_SCHOOL = ("PRIMARY", "JHS", "SHS")


class SeniorHousemasterTests(InviteFixture):
    def setUp(self):
        super().setUp()
        self.north = Campus.objects.create(name="North", code="N")
        self.south = Campus.objects.create(name="South", code="S")
        self.north_house = create_house("North House")
        self.north_house.campus = self.north
        self.north_house.save()
        self.student = create_student("NORTH-1", house=self.north_house)

    def senior(self, name, campus=None, **details):
        user = self.staff(name, SENIOR, senior=True, **details)
        user.profile.campus = campus
        user.profile.save()
        return user

    def covering(self, student):
        return [senior.full_name for senior in senior_housemasters_for(student)]

    def test_each_student_gets_the_seniors_of_their_own_campus(self):
        # South comes first by name, so picking just any of them would be wrong.
        self.senior("a-south", self.south)
        self.senior("b-everywhere")
        self.senior("c-north", self.north)
        self.senior("d-left", self.north, is_active=False)
        self.assertEqual(self.covering(self.student), ["c-north", "b-everywhere"])
        # A day student may have no house, and neither does a Senior Housemaster.
        day = create_student("DAY-1")
        self.assertEqual(self.covering(day), ["b-everywhere"])
        north = "c-north - Senior Housemaster (North)"
        everywhere = "b-everywhere - Senior Housemaster (School-Wide)"
        for student, names in (
            (self.student, {north, everywhere}), (day, {everywhere}),
        ):
            with self.subTest(student.admission_no):
                offered = ExeatApprovalForm(
                    instance=self.make_exeat(self.admin, student), student=student
                ).fields["approved_by"].queryset
                self.assertEqual({str(person) for person in offered}, names)
        reply = _build_housemaster_contact_reply([self.student])
        self.assertIn("Senior Housemaster c-north", reply)
        self.assertNotIn("a-south", reply)

    def test_the_request_page_names_the_right_senior(self):
        self.senior("a-south", self.south)
        north = self.senior("c-north", self.north)
        page = self.signed_in(north).get(
            reverse("core:exeat_create"), {"student_id": self.student.pk}
        )
        self.assertEqual(
            page.context["routing_target"]["senior_housemaster"], north.housemaster
        )

    def test_two_on_one_campus_share_the_work_but_not_their_own_requests(self):
        first = self.senior("first", self.north)
        second = self.senior("second", self.north)
        elsewhere = self.senior("elsewhere", self.south)
        exeat = self.make_exeat(first, self.student)
        self.assertNotIn(exeat, get_approvable_pending_for_user(first))
        self.assertIn(exeat, get_approvable_pending_for_user(second))
        self.assertTrue(can_approve_exeat_check(second, exeat))
        self.assertFalse(can_approve_exeat_check(elsewhere, exeat))

    def account(self, **changes):
        return {
            "username": "second", "first_name": "Esi", "last_name": "Mensah",
            "phone_number": "+233201234567", "role": SENIOR,
            "password": "FreshPassw0rd!2026", "account_active": "on", **changes,
        }

    def test_staff_accounts_allow_another_and_name_those_already_there(self):
        self.assertNotIn("role", StaffAccountForm(self.account()).errors)
        self.senior("first")
        client = self.signed_in(self.admin)
        address = reverse("core:configuration_entity_create", args=["staff"])
        response = client.post(address, self.account(), follow=True)
        self.assertContains(response, "already has a Senior Housemaster (first)")
        self.assertEqual(
            HouseMaster.objects.filter(is_senior_housemaster=True).count(), 2
        )
        # Saving the same person again is not news.
        second = HouseMaster.objects.get(user__username="second").user
        response = client.post(
            reverse("core:configuration_entity_update", args=["staff", second.pk]),
            self.account(last_name="Owusu"),
            follow=True,
        )
        self.assertContains(response, "Staff account saved.")
        self.assertNotContains(response, "already has a Senior Housemaster")

    def test_the_first_one_brings_no_notice(self):
        response = self.signed_in(self.admin).post(
            reverse("core:configuration_entity_create", args=["staff"]),
            self.account(),
            follow=True,
        )
        self.assertContains(response, "Staff account saved.")
        self.assertNotContains(response, "already has a Senior Housemaster")

    def test_an_invited_senior_can_join_beside_another(self):
        self.senior("first", self.north)
        response = self.signed_in(self.admin).post(
            reverse(PAGE),
            {
                "role": SENIOR, "phone_number": "0244123456", "send_by": "code",
                "campus": str(self.south.pk),
            },
        )
        self.assertContains(response, "already has a Senior Housemaster (first)")
        self.join(response.context["new_code"])
        joined = HouseMaster.objects.get(user__username="esi")
        self.assertTrue(joined.is_senior_housemaster)
        self.assertEqual(joined.user.profile.campus, self.south)
        self.assertTrue(StaffInvite.objects.get().accepted_by)


class IndexNumberTests(SchoolTypeFixture):
    levels = JHS_SCHOOL

    def details(self, class_group, **changes):
        return {
            "admission_no": "AD-1", "index_number": "", "full_name": "Kofi Mensah",
            "gender": Student.Gender.MALE, "date_of_birth": "2015-02-01",
            "class_group": str(class_group.pk), "guardian_name": "Ama Mensah",
            "guardian_phone": "+233200000222", **changes,
        }

    def shs_details(self, **changes):
        return self.details(
            self.classes["SHS"], programme=str(self.programme.pk), residency="Day",
            **changes,
        )

    def pupil(self, number, level="PRIMARY", **changes):
        return Student.objects.create(
            admission_no=number, full_name=f"Pupil {number}", gender="male",
            residency=Student.ResidencyStatus.DAY, class_group=self.classes[level],
            **changes,
        )

    def load(self, *rows, header="Admission No,Index Number,Full Name,Gender,Class"):
        data = "\n".join((header, *rows)).encode()
        return import_student_roster(SimpleUploadedFile("roster.csv", data))

    def test_basic_pupils_are_registered_without_one(self):
        client = self.client_for(create_staff("head"))
        page = client.get(reverse("core:student_create"))
        self.assertContains(page, "Leave empty for a KG, Primary or JHS pupil")
        for number, level in enumerate(JHS_SCHOOL):
            response = client.post(
                reverse("core:student_create"),
                self.details(self.classes[level], admission_no=f"AD-{number}"),
            )
            self.assertEqual(response.status_code, 302, level)
        self.assertEqual(Student.objects.filter(index_number="").count(), 3)

    def test_shs_students_still_need_one(self):
        self.classes["SHS"] = ClassGroup.objects.create(
            name="1A1", school_level="SHS", grade_number=1, programme=self.programme
        )
        for levels in (("SHS",), MIXED_SCHOOL):
            with self.subTest(levels):
                self.set_levels(*levels)
                form = StudentRegistrationForm(self.shs_details())
                self.assertEqual(len(form.errors["index_number"]), 1)
                form = StudentRegistrationForm(self.shs_details(index_number="IX-1"))
                self.assertNotIn("index_number", form.errors)
        with self.assertRaises(ValidationError) as caught:
            self.pupil("AD-9", "SHS", programme=self.programme)
        self.assertIn("index_number", caught.exception.message_dict)

    def test_a_number_that_is_given_is_still_unique(self):
        self.pupil("AD-1", index_number="IX-1")
        form = StudentRegistrationForm(
            self.details(self.classes["JHS"], admission_no="AD-2", index_number="ix-1")
        )
        self.assertIn("index_number", form.errors)
        with self.assertRaises(ValidationError):
            self.pupil("AD-2", index_number="IX-1")
        other = self.pupil("AD-2")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Student.objects.filter(pk=other.pk).update(index_number="IX-1")

    def test_a_basic_school_list_may_leave_the_column_out(self):
        self.assertEqual(
            self.load(
                "A1,Ama Mensah,Female,KG1A", "A2,Kofi Boateng,Male,JHS1A",
                header="Admission No,Full Name,Gender,Class",
            ),
            (2, []),
        )
        self.assertEqual(
            self.load("A3,,Esi Owusu,Female,P1A", "A4,IX-4,Yaw Owusu,Male,P1A"),
            (2, []),
        )
        self.assertEqual(Student.objects.filter(index_number="").count(), 3)

    def test_a_mixed_school_list_is_checked_row_by_row(self):
        self.set_levels(*MIXED_SCHOOL)
        ClassGroup.objects.create(
            name="1A1", school_level="SHS", grade_number=1, programme=self.programme
        )
        header = (
            "Admission No,Index Number,Full Name,Gender,Class,Programme,Residency"
        )
        rows = ["B1,,Ama Mensah,Female,P1A,,Day", "B2,,Kofi Boateng,Male,JHS1A,,Day"]
        shs = "B3,{},Esi Owusu,Female,1A1,General Arts,Day"
        imported, errors = self.load(*rows, shs.format(""), header=header)
        self.assertEqual(imported, 0)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("row 4", errors[0])
        self.assertIn("SHS and SHTS students need an index number", errors[0])
        self.assertEqual(
            self.load(*rows, shs.format("IX-3"), header=header), (3, [])
        )

    def test_an_shs_list_must_have_the_column(self):
        self.set_levels("SHS")
        imported, errors = self.load(
            "A1,Ama Mensah,Female,General Arts",
            header="Admission No,Full Name,Gender,Programme",
        )
        self.assertEqual(imported, 0)
        self.assertIn("missing required columns: index number", " ".join(errors))

    def test_a_pupil_who_moves_to_an_shs_class_needs_one(self):
        self.set_levels(*MIXED_SCHOOL)
        student = self.pupil("AD-1", "JHS")
        head = create_staff("academic", role=StaffRole.ACADEMIC_HEAD)

        def edit(details):
            form = StudentRegistrationForm(
                details, instance=Student.objects.get(pk=student.pk), actor=head
            )
            return form.errors.get("index_number")

        self.assertIsNone(edit(self.details(self.classes["JHS"], residency="Day")))
        self.classes["SHS"] = ClassGroup.objects.create(
            name="1A1", school_level="SHS", grade_number=1, programme=self.programme
        )
        needed = ["SHS and SHTS students need an index number."]
        self.assertEqual(edit(self.shs_details()), needed)
        self.assertIsNone(edit(self.shs_details(index_number="IX-1")))

        # A re-admission saves the record without asking. The next edit asks.
        student.class_group = self.classes["SHS"]
        student.programme = self.programme
        student.save()
        self.assertEqual(edit(self.shs_details()), needed)

    def test_the_completion_figure_expects_one_from_shs_only(self):
        figure = student_information_completeness_percentage
        student = self.pupil("AD-1")
        self.assertEqual(figure(student), 100)
        self.assertEqual(figure(student, uses_programmes=False), 100)
        shs = Student(
            admission_no="AD-2", full_name="Esi Owusu", gender="female",
            residency="Day", programme=self.programme,
            class_group=ClassGroup(name="1A1", school_level="SHS", grade_number=1),
        )
        self.assertEqual(figure(shs), 83)
        shs.index_number = "IX-2"
        self.assertEqual(figure(shs), 100)

    def test_pages_leave_out_an_empty_number(self):
        without, given = self.pupil("AD-1"), self.pupil("AD-2", index_number="IX-2")
        client = self.client_for(create_staff("head"))
        for name, words in (
            ("student_record", "Index IX-2"), ("student_id_card", "Index No."),
        ):
            with self.subTest(name):
                address = f"core:{name}"
                self.assertContains(
                    client.get(reverse(address, args=[given.pk])), words
                )
                page = client.get(reverse(address, args=[without.pk]))
                self.assertNotContains(page, "· Index")
                self.assertNotContains(page, "Index No.")
        record = client.get(reverse("core:student_record", args=[without.pk]))
        self.assertContains(record, "Not recorded")
        page = client.get(reverse("core:student_import"))
        self.assertContains(page, "Index Number can be left empty")

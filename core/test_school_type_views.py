"""What each type of school sees: basic, JHS, SHS and combined (DECISIONS D24)."""

import html
import re
from datetime import timedelta

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from core import urls as core_urls
from core.api.tests.factories import (
    PASSWORD,
    auth,
    create_house,
    create_school,
    create_staff,
    create_student,
    login,
    token_from,
)
from core.forms import (
    GroupSMSForm,
    SchoolIdentityForm,
    StaffAccountForm,
    StudentRegistrationForm,
)
from core.models import (
    AcademicTerm,
    AcademicYear,
    ClassGroup,
    Department,
    DisciplinaryCode,
    DisciplinaryRecord,
    Exeat,
    FormMasterAssignment,
    Guardian,
    Programme,
    SchoolConfiguration,
    SickBayVisit,
    StaffNotification,
    StaffRole,
    Student,
    Subject,
    TeacherClassification,
    WhatsAppHelpTopic,
)
from core.permissions import works_with_secondary_students
from core.services.daily_digest import generate_daily_boarding_digest
from core.services.student_import import import_student_roster
from core.services.teaching_learning import assign_or_reassign_form_master
from finance import urls as finance_urls
from finance.forms import FeePriceForm

BASIC = ("KG", "PRIMARY")
JHS = ("JHS",)
SHS = ("SHS",)
COMBINED = ("PRIMARY", "JHS", "SHS")

# Leaving the session, service endpoints and slow background work.
SKIPPED = {
    "logout", "login", "pwa_manifest", "pwa_service_worker", "whatsapp_webhook",
}
# Pages that have nothing to do with a basic school.
SECONDARY_PAGES = (
    "exeat_list", "exeat_create", "house_list", "roll_call_sessions", "gate_security",
    "boarding_kpi", "boarding_demographics", "domestic_head_dashboard",
    "gate_dashboard", "gate_visitors", "late_return_incidents", "exeat_approvals",
    "movement_concerns",
    "subject_choices",
)
BASIC_ROLES = (
    StaffRole.ADMIN, StaffRole.ACADEMIC_HEAD, StaffRole.HOD, StaffRole.FORM_MASTER,
    StaffRole.TEACHER, StaffRole.MEDICAL, StaffRole.COUNSELLOR, StaffRole.BURSAR,
)
SECONDARY_WORDS = re.compile(
    r"exeat|house ?master|house tutor|\bhouses?\b|dormitor|\bdorm\b|boarding"
    r"|boarders?\b|programme|form master|roll[- ]call|\bgate\b|\bbunk",
    re.IGNORECASE,
)


def visible_text(response):
    """The words a person sees or hears, without scripts and styling."""
    page = response.content.decode()
    page = re.sub(r"(?s)<!--.*?-->|<(script|style|svg)\b.*?</\1>", " ", page)
    spoken = re.findall(r'(?:placeholder|title|aria-label|alt)="([^"]*)"', page)
    text = re.sub(r"(?s)<[^>]+>", " ", page)
    return html.unescape(re.sub(r"\s+", " ", " | ".join([text, *spoken])))


@override_settings(TENANCY_ENABLED=False)
class SchoolTypeFixture(TestCase):
    levels = SHS

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        create_school("Test School")
        self.set_levels(*self.levels)
        self.year = AcademicYear.objects.filter(is_current=True).first()
        self.programme, _ = Programme.objects.get_or_create(
            name="General Arts", defaults={"code": "A"}
        )
        self.classes = {
            level: ClassGroup.objects.create(
                name=name,
                school_level=level,
                grade_number=1,
                programme=self.programme if level == "SHS" else None,
            )
            for level, name in (
                ("KG", "KG1A"), ("PRIMARY", "P1A"), ("JHS", "JHS1A"), ("SHS", "1A1"),
            )
            if level in self.levels
        }

    def set_levels(self, *levels):
        school = SchoolConfiguration.get_solo()
        school.enabled_levels = list(levels)
        school.save(update_fields=["enabled_levels"])
        cache.clear()

    def teach(self, user, class_group):
        department, _ = Department.objects.get_or_create(
            name="Languages", defaults={"code": "LANG"}
        )
        subject, _ = Subject.objects.get_or_create(
            name="English Language",
            defaults={"code": "ENG", "department": department},
        )
        return TeacherClassification.objects.create(
            teacher=user.profile,
            academic_year=self.year,
            subject=subject,
            class_group=class_group,
        )

    def client_for(self, user):
        client = Client()
        client.force_login(user)
        return client


class PageSweep(SchoolTypeFixture):
    """Open every page that needs no form data, as each kind of staff."""

    def populate(self):
        # Starting conduct categories and parent help topics are school data that
        # setup can edit.
        for topic in WhatsAppHelpTopic.objects.all():
            words = f"{topic.title} {topic.short_description} {topic.answer_text}"
            if SECONDARY_WORDS.search(words):
                topic.delete()
        for code in DisciplinaryCode.objects.all():
            words = f"{code.name} {code.description} {code.default_action}"
            if SECONDARY_WORDS.search(words):
                code.delete()
        self.guardian = Guardian.objects.create(
            full_name="Ama Mensah", phone_number="+233200000222"
        )
        self.students = {}
        for level, class_group in self.classes.items():
            self.students[level] = Student.objects.create(
                admission_no=f"AD-{level}",
                index_number=f"IX-{level}",
                full_name=f"Kofi {level}",
                gender=Student.Gender.MALE,
                residency=Student.ResidencyStatus.DAY,
                class_group=class_group,
                programme=class_group.programme,
                guardian=self.guardian,
            )
        self.staff = {}
        for role in self.roles:
            user = create_staff(f"staff-{role.lower()}", role=role)
            self.staff[role] = user
        first_class = next(iter(self.classes.values()))
        for role in (StaffRole.TEACHER, StaffRole.FORM_MASTER, StaffRole.HOD):
            if role in self.staff:
                self.teach_once(self.staff[role], first_class)
        if StaffRole.FORM_MASTER in self.staff:
            FormMasterAssignment.objects.create(
                academic_year=self.year,
                class_group=first_class,
                teacher=self.staff[StaffRole.FORM_MASTER].profile,
            )
        self.first_class = first_class

    def teach_once(self, user, class_group):
        subject = Subject.objects.filter(code=f"S{user.pk}").first()
        department, _ = Department.objects.get_or_create(
            name="Languages", defaults={"code": "LANG"}
        )
        if user.profile.role == StaffRole.HOD:
            department.head = user.profile
            department.save()
        subject = subject or Subject.objects.create(
            name=f"Subject {user.pk}", code=f"S{user.pk}", department=department
        )
        TeacherClassification.objects.create(
            teacher=user.profile,
            academic_year=self.year,
            subject=subject,
            class_group=class_group,
        )
        self.subject = subject

    def addresses(self):
        student = next(iter(self.students.values()))
        arguments = {
            "pk": student.pk, "class_group_id": self.first_class.pk,
            "class_pk": self.first_class.pk, "student_id": student.pk,
            "student_pk": student.pk, "subject_id": self.subject.pk,
        }
        by_name = {
            "classroom_timetable": self.first_class.pk,
            "print_classroom_timetable": self.first_class.pk,
            "form_master_detail": self.first_class.pk,
            "class_broadsheet": self.first_class.pk,
        }
        for prefix, patterns in (
            ("core", core_urls.urlpatterns), ("finance", finance_urls.urlpatterns)
        ):
            for pattern in patterns:
                name = getattr(pattern, "name", None)
                if not name or name in SKIPPED:
                    continue
                names = pattern.pattern.converters
                values = {
                    key: by_name.get(name, arguments.get(key)) for key in names
                }
                if any(value is None for value in values.values()):
                    continue
                try:
                    yield name, reverse(f"{prefix}:{name}", kwargs=values)
                except NoReverseMatch:
                    continue

    def open_all(self):
        """Yield (role, page name, response) for every page and role."""
        self.populate()
        addresses = list(self.addresses())
        for role, user in self.staff.items():
            client = self.client_for(user)
            client.raise_request_exception = False
            for name, address in addresses:
                yield role, name, client.get(address)


def is_page(response):
    return response.status_code == 200 and "html" in response.headers.get(
        "Content-Type", ""
    )


class BasicPageTests(PageSweep):
    levels = BASIC
    roles = BASIC_ROLES
    MUST_OPEN = (
        ("dashboard", StaffRole.ADMIN), ("configuration", StaffRole.ADMIN),
        ("student_create", StaffRole.ADMIN), ("student_edit", StaffRole.ADMIN),
        ("student_record", StaffRole.ADMIN), ("student_registry", StaffRole.ADMIN),
        ("student_contacts", StaffRole.ADMIN),
        ("parent_follow_ups", StaffRole.ADMIN),
        ("parent_follow_ups", StaffRole.ACADEMIC_HEAD),
        ("activity_history", StaffRole.ADMIN), ("grading_scales", StaffRole.ADMIN),
        ("student_import", StaffRole.ADMIN), ("admission_create", StaffRole.ADMIN),
        ("reports", StaffRole.ADMIN), ("hod_dashboard", StaffRole.ADMIN),
        ("fees_dashboard", StaffRole.BURSAR), ("sick_bay_visits", StaffRole.MEDICAL),
        ("academic_head_dashboard", StaffRole.ACADEMIC_HEAD),
        ("form_master_dashboard", StaffRole.FORM_MASTER),
        ("teaching_hub", StaffRole.TEACHER),
        ("teacher_student_lookup", StaffRole.TEACHER),
    )

    maxDiff = None

    def test_no_page_mentions_shs_only_things(self):
        leftovers = {}
        opened = set()
        for role, name, response in self.open_all():
            self.assertLess(response.status_code, 500, f"{name} as {role}")
            if name in SECONDARY_PAGES:
                self.assertNotEqual(response.status_code, 200, f"{name} as {role}")
            if response.status_code == 200:
                opened.add((name, role))
            if not is_page(response):
                continue
            text = visible_text(response)
            for found in SECONDARY_WORDS.finditer(text):
                around = text[max(0, found.start() - 40): found.end() + 40]
                leftovers.setdefault(around, f"{name} as {role}")
        self.assertEqual(leftovers, {})
        for page in self.MUST_OPEN:
            self.assertIn(page, opened)


class JhsPageTests(BasicPageTests):
    levels = JHS


class SharedPageTests(PageSweep):
    """Pages every school uses, with the records that fill them in."""

    levels = JHS
    roles = BASIC_ROLES

    def setUp(self):
        super().setUp()
        self.populate()
        self.student = self.students["JHS"]
        self.admin = self.client_for(self.staff[StaffRole.ADMIN])

    def assertBasic(self, response):
        self.assertEqual(response.status_code, 200)
        text = visible_text(response)
        self.assertNotRegex(text, SECONDARY_WORDS)
        self.assertNotIn("Unassigned", text)
        return text

    def test_reports_group_students_by_class(self):
        SickBayVisit.objects.create(student=self.student)
        for offense in ("Late to class", "Noise in class"):
            DisciplinaryRecord.objects.create(
                student=self.student,
                offense=offense,
                severity=DisciplinaryRecord.Severity.MINOR,
                action_taken="Warned",
                academic_term=AcademicTerm.objects.get(is_current=True),
            )
        for report in (
            "discipline", "welfare_infirmary", "data_completeness",
            "intervention_effectiveness",
        ):
            for page in ("reports", "reports_print"):
                with self.subTest(report=report, page=page):
                    response = self.admin.get(
                        reverse(f"core:{page}"), {"report": report}
                    )
                    text = self.assertBasic(response)
                    self.assertIn(self.first_class.name, text)
                    result = response.context["report"]
                    for table in (result, *result["sections"]):
                        for row in table["rows"]:
                            self.assertEqual(len(row), len(table["headers"]))
        self.assertEqual(
            self.admin.get(
                reverse("core:reports"), {"report": "staff_activity"}
            ).status_code,
            403,
        )

    def test_search_offers_nothing_a_basic_school_lacks(self):
        words = ("Kofi", "dash", "house", "roll", "gate", "exeat", "report", "zzzz")
        for role in (StaffRole.ADMIN, StaffRole.ACADEMIC_HEAD, StaffRole.TEACHER):
            client = self.client_for(self.staff[role])
            for word in words:
                with self.subTest(role=role, word=word):
                    response = client.get(reverse("core:global_search"), {"q": word})
                    page = visible_text(response).replace(f'"{word}"', "")
                    page = page.replace(f'" {word} "', "")
                    self.assertNotRegex(page, SECONDARY_WORDS)
                    self.assertNotIn("Unassigned", page)
        self.assertContains(
            self.admin.get(reverse("core:global_search"), {"q": "Kofi"}),
            self.first_class.name,
        )

    def test_a_pupil_can_be_checked_in_to_the_sick_bay(self):
        nurse = self.client_for(self.staff[StaffRole.MEDICAL])
        found = nurse.get(
            reverse("core:student_search"), {"q": "Kofi", "mode": "sick_bay"}
        )
        self.assertContains(found, "selectStudent(")
        self.assertBasic(found)
        page = reverse("core:sick_bay_visits")
        self.assertRedirects(nurse.post(page, {"student": self.student.pk}), page)
        self.assertIn(self.first_class.name, self.assertBasic(nurse.get(page)))
        # Checking the same pupil in again redraws the form with the pupil chosen.
        self.assertBasic(nurse.post(page, {"student": self.student.pk}))

    def test_fee_pages_leave_out_day_and_boarding(self):
        self.assertTrue(FeePriceForm().fields["residency"].widget.is_hidden)
        response = self.admin.get(
            reverse(
                "finance:fees_student_account", kwargs={"student_pk": self.student.pk}
            )
        )
        self.assertNotRegex(self.assertBasic(response), r"\bDay\b")

    def test_the_class_teacher_is_named_on_the_timetable_and_notice(self):
        teacher = self.staff[StaffRole.FORM_MASTER]
        assign_or_reassign_form_master(
            self.year, self.first_class, teacher.profile, self.staff[StaffRole.ADMIN]
        )
        self.first_class.form_master = teacher.profile
        self.first_class.save()
        response = self.admin.get(
            reverse(
                "core:print_classroom_timetable",
                kwargs={"class_pk": self.first_class.pk},
            )
        )
        self.assertIn("Class Teacher:", self.assertBasic(response))
        notice = StaffNotification.objects.get(user=teacher)
        self.assertIn("Class Teacher", notice.title)
        self.assertNotRegex(f"{notice.title} {notice.message}", SECONDARY_WORDS)

    def test_there_is_no_boarding_digest(self):
        self.assertEqual(generate_daily_boarding_digest(), 0)
        self.set_levels(*SHS)
        self.assertGreater(generate_daily_boarding_digest(), 0)


class SecondaryPageTests(PageSweep):
    levels = SHS
    roles = tuple(role for role in StaffRole.values if role != StaffRole.UNASSIGNED)

    def test_every_page_still_opens(self):
        opened = set()
        for role, name, response in self.open_all():
            self.assertLess(response.status_code, 500, f"{name} as {role}")
            if response.status_code == 200:
                opened.add((name, role))
        for name in SECONDARY_PAGES:
            self.assertTrue(
                [role for page, role in opened if page == name], f"nobody opens {name}"
            )


class CombinedPageTests(PageSweep):
    """The class staff here only look after the Primary class."""

    levels = COMBINED
    roles = SecondaryPageTests.roles

    def test_basic_class_staff_do_not_see_exeats(self):
        class_staff = (StaffRole.TEACHER, StaffRole.FORM_MASTER)
        opened = set()
        for role, name, response in self.open_all():
            self.assertLess(response.status_code, 500, f"{name} as {role}")
            if response.status_code == 200:
                opened.add((name, role))
            if role in class_staff and is_page(response):
                self.assertNotRegex(
                    visible_text(response), r"(?i)exeat|dormitor", f"{name} as {role}"
                )
        teacher = self.client_for(self.staff[StaffRole.TEACHER])
        for word in ("Kofi", "zzzz"):
            response = teacher.get(reverse("core:global_search"), {"q": word})
            self.assertNotRegex(
                visible_text(response), r"(?i)exeat|dormitor|pass check"
            )
        # The pages above opened the Primary class, which has no subject choices.
        self.assertFalse([role for name, role in opened if name == "subject_choices"])
        admin = self.client_for(self.staff[StaffRole.ADMIN])
        shs = reverse("core:subject_choices", args=[self.classes["SHS"].pk])
        self.assertEqual(admin.get(shs).status_code, 200)
        for name in SECONDARY_PAGES:
            if name != "subject_choices":
                self.assertIn((name, StaffRole.ADMIN), opened)
            for role in class_staff:
                self.assertNotIn((name, role), opened)


class StudentRecordRuleTests(SchoolTypeFixture):
    def details(self, class_group, **extra):
        return {
            "admission_no": "AD-1",
            "index_number": "IX-1",
            "full_name": "Kofi Mensah",
            "gender": Student.Gender.MALE,
            "date_of_birth": "2015-02-01",
            "class_group": str(class_group.pk),
            "guardian_name": "Ama Mensah",
            "guardian_phone": "+233200000222",
            **extra,
        }

    def test_a_basic_school_adds_a_student_without_shs_fields(self):
        self.set_levels(*BASIC)
        primary = ClassGroup.objects.create(
            name="P2A", school_level="PRIMARY", grade_number=2
        )
        form = StudentRegistrationForm(self.details(primary))
        for name in StudentRegistrationForm.SECONDARY_ONLY_FIELDS:
            self.assertNotIn(name, form.fields)
        client = self.client_for(create_staff("head"))
        response = client.post(reverse("core:student_create"), self.details(primary))
        self.assertEqual(response.status_code, 302, getattr(response, "context", None))
        student = Student.objects.get(admission_no="AD-1")
        self.assertEqual(student.residency, Student.ResidencyStatus.DAY)
        self.assertEqual(student.class_group, primary)
        self.assertIsNone(student.programme)
        self.assertFalse(student.uses_secondary_records)

    def test_a_basic_school_asks_for_the_class(self):
        self.set_levels(*BASIC)
        details = {**self.details(self.classes["SHS"]), "class_group": ""}
        self.assertIn("class_group", StudentRegistrationForm(details).errors)

    def test_a_known_parent_is_found_by_phone_in_a_basic_school(self):
        self.set_levels(*BASIC)
        Guardian.objects.create(full_name="Ama Mensah", phone_number="+233200000222")
        client = self.client_for(create_staff("head"))
        address = reverse("core:student_registration_options")
        found = client.get(
            address, {"type": "guardian_lookup", "phone": "+233200000222"}
        )
        self.assertContains(found, "Ama Mensah")
        for hidden in ("dormitories", "rooms", "beds"):
            self.assertEqual(client.get(address, {"type": hidden}).status_code, 400)

    def test_an_shs_only_school_keeps_every_field(self):
        form = StudentRegistrationForm()
        for name in StudentRegistrationForm.SECONDARY_ONLY_FIELDS:
            self.assertIn(name, form.fields)

    def test_basic_students_cannot_board_or_go_on_exeat(self):
        self.set_levels(*COMBINED)
        house = create_house()
        primary = ClassGroup.objects.create(
            name="P2A", school_level="PRIMARY", grade_number=2
        )
        student = Student(
            admission_no="AD-2", index_number="IX-2", full_name="Esi Mensah",
            gender=Student.Gender.FEMALE, class_group=primary, house=house,
            residency=Student.ResidencyStatus.DAY,
        )
        with self.assertRaises(ValidationError) as caught:
            student.save()
        self.assertIn("house", caught.exception.message_dict)
        student.house = None
        student.save()
        with self.assertRaises(ValidationError):
            self.exeat(student)

    def test_an_older_placement_is_kept_when_the_record_is_edited(self):
        self.set_levels(*COMBINED)
        primary = ClassGroup.objects.create(
            name="P2A", school_level="PRIMARY", grade_number=2
        )
        house = create_house()
        student = create_student("AD-3", house=house, residency="Day")
        Student.objects.filter(pk=student.pk).update(
            class_group=primary, programme=None
        )
        student = Student.objects.get(pk=student.pk)
        student.full_name = "New Name"
        student.save()
        student.refresh_from_db()
        self.assertEqual(student.house, house)

    def test_the_school_cannot_drop_shs_while_an_exeat_is_open(self):
        student = create_student(
            "AD-4", house=create_house(), class_group=self.classes["SHS"]
        )
        exeat = self.exeat(student)
        school = SchoolConfiguration.objects.get()
        school.enabled_levels = list(JHS)
        with self.assertRaises(ValidationError) as caught:
            school.full_clean()
        self.assertIn("enabled_levels", caught.exception.message_dict)
        Exeat.objects.filter(pk=exeat.pk).update(
            status=Exeat.Status.REJECTED, is_active=False
        )
        SchoolConfiguration.objects.get().full_clean()
        school.clean()
        # The old exeat stays on record, only the pages are hidden.
        self.set_levels(*JHS)
        self.assertTrue(Exeat.objects.filter(pk=exeat.pk).exists())

    def exeat(self, student):
        return Exeat.objects.create(
            student=student,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Errand",
            destination="Town",
            expected_departure=timezone.now() + timedelta(hours=1),
            expected_return=timezone.now() + timedelta(hours=3),
        )


class RosterImportTests(SchoolTypeFixture):
    levels = BASIC

    def load(self, extra_heading="", extra_value=""):
        rows = (
            f"Admission No.,Index Number,Full Name,Gender,Class{extra_heading}\n"
            f"AD-9,IX-9,Yaa Mensah,Female,P1A{extra_value}\n"
        )
        return import_student_roster(
            SimpleUploadedFile("students.csv", rows.encode(), "text/csv")
        )

    def test_basic_students_load_without_shs_columns(self):
        created, errors = self.load()
        self.assertEqual((created, list(errors)), (1, []))
        student = Student.objects.get(admission_no="AD-9")
        self.assertEqual(student.residency, Student.ResidencyStatus.DAY)

    def test_shs_values_are_refused(self):
        for heading, value in (
            (",Programme", ",General Arts"), (",Residency", ",Boarding"),
        ):
            with self.subTest(heading=heading):
                created, errors = self.load(heading, value)
                self.assertEqual(created, 0)
                self.assertTrue(errors)
        self.assertFalse(Student.objects.exists())


class StaffRuleTests(SchoolTypeFixture):
    def roles(self, *levels):
        self.set_levels(*levels)
        return dict(StaffAccountForm().fields["role"].choices)

    def test_roles_follow_the_school_level(self):
        primary, jhs, shs = self.roles(*BASIC), self.roles(*JHS), self.roles(*SHS)
        for role in (
            StaffRole.DOMESTIC_HEAD, StaffRole.SENIOR_HOUSEMASTER,
            StaffRole.HOUSEMASTER, StaffRole.HOUSE_TUTOR, StaffRole.GATE_OFFICER,
        ):
            self.assertNotIn(role, primary)
            self.assertNotIn(role, jhs)
            self.assertIn(role, shs)
        self.assertNotIn(StaffRole.HOD, primary)
        self.assertIn(StaffRole.HOD, jhs)
        self.assertEqual(primary[StaffRole.FORM_MASTER], "Class Teacher")
        self.assertEqual(jhs[StaffRole.FORM_MASTER], "Class Teacher")
        self.assertEqual(shs[StaffRole.FORM_MASTER], "Form Master")

    def test_a_leftover_house_role_gets_an_explanation(self):
        user = create_staff("house", role=StaffRole.HOUSEMASTER, house=create_house())
        self.set_levels(*JHS)
        response = self.client_for(user).get(reverse("core:dashboard"), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This role is not used here")

    def test_combined_school_teachers_follow_their_classes(self):
        self.set_levels(*COMBINED)
        primary = ClassGroup.objects.create(
            name="P2A", school_level="PRIMARY", grade_number=2
        )
        basic, both, idle = (
            create_staff(name, role=StaffRole.TEACHER)
            for name in ("basic", "both", "idle")
        )
        self.teach(basic, primary)
        self.teach(both, self.classes["SHS"])
        address = reverse("core:exeat_create")
        for user, allowed in ((basic, False), (idle, False), (both, True)):
            with self.subTest(user=user.username):
                user = type(user).objects.get(pk=user.pk)
                self.assertEqual(works_with_secondary_students(user), allowed)
                status = self.client_for(user).get(address).status_code
                self.assertEqual(status == 200, allowed)

    def test_every_shs_teacher_keeps_access_in_an_shs_school(self):
        self.assertTrue(
            works_with_secondary_students(create_staff("t", role=StaffRole.TEACHER))
        )


class SetupRuleTests(SchoolTypeFixture):
    levels = BASIC

    def test_programmes_and_houses_cannot_be_added(self):
        client = self.client_for(create_staff("head"))
        for entity in ("programme", "house", "dormitory", "room"):
            with self.subTest(entity=entity):
                response = client.post(
                    reverse("core:configuration_entity_create", args=(entity,)),
                    {"name": "Science", "code": "S"},
                )
                self.assertIn(response.status_code, (302, 403))
        self.assertFalse(Programme.objects.filter(name="Science").exists())

    def test_department_edit_keeps_saved_programmes_and_head(self):
        department = Department.objects.create(name="Languages", code="LANG")
        department.programmes.add(self.programme)
        client = self.client_for(create_staff("head"))
        client.post(
            reverse(
                "core:configuration_entity_update",
                args=("department", department.pk),
            ),
            {"name": "Language Arts", "code": "LANG"},
        )
        department.refresh_from_db()
        self.assertEqual(department.name, "Language Arts")
        self.assertEqual(list(department.programmes.all()), [self.programme])

    def test_group_messages_go_to_a_class_year_or_everyone(self):
        def groups():
            return [value for value, _ in GroupSMSForm().fields["scope"].choices]

        self.assertEqual(groups(), ["form", "all_students"])
        self.set_levels(*COMBINED)
        self.assertIn("all_boarders", groups())
        self.assertIn("all_students", groups())
        self.set_levels(*SHS)
        self.assertNotIn("all_students", groups())

    def test_a_level_change_is_seen_at_once(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.assertFalse(SchoolConfiguration.for_levels().has_secondary_levels)
        with self.assertNumQueries(0):
            SchoolConfiguration.for_levels()
        school = SchoolConfiguration.objects.get()
        school.enabled_levels = ["SHS"]
        school.save()
        self.assertTrue(SchoolConfiguration.for_levels().has_secondary_levels)
        with self.captureOnCommitCallbacks(execute=True):
            SchoolConfiguration.for_levels()
        SchoolConfiguration.objects.update(enabled_levels=["PRIMARY"])
        self.assertFalse(SchoolConfiguration.for_levels().has_secondary_levels)

    def test_boarding_settings_are_hidden(self):
        form = SchoolIdentityForm(instance=SchoolConfiguration.objects.get())
        self.assertTrue(form.fields["residency_mode"].widget.is_hidden)


class MobileApiTests(SchoolTypeFixture):
    levels = JHS

    def headers(self, username, **staff):
        create_staff(username, **staff)
        return auth(token_from(login(self.client, username, PASSWORD)))

    def test_shs_only_calls_are_refused(self):
        headers = self.headers("head")
        for path in ("exeats/", "houses/occupancy/"):
            with self.subTest(path=path):
                response = self.client.get(f"/api/v1/{path}", **headers)
                self.assertEqual(response.status_code, 403, response.content)
        self.set_levels(*SHS)
        self.assertEqual(
            self.client.get("/api/v1/exeats/", **headers).status_code, 200
        )

    def test_reports_open_on_one_the_school_uses(self):
        headers = self.headers("head")
        for path in ("reports/", "reports/export/"):
            with self.subTest(path=path):
                response = self.client.get(f"/api/v1/{path}", **headers)
                self.assertEqual(response.status_code, 200, response.content)

    def test_a_programme_cannot_be_added(self):
        response = self.client.post(
            "/api/v1/configuration/entities/programme/",
            data={"name": "Science", "code": "S"},
            content_type="application/json",
            **self.headers("head"),
        )
        self.assertNotIn(response.status_code, (200, 201))
        self.assertFalse(Programme.objects.filter(name="Science").exists())

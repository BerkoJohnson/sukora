from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse

from core.api.tests.factories import (
    auth,
    create_school,
    create_staff,
    login,
    token_from,
)
from core.forms import ClassGroupForm, StudentRegistrationForm
from core.models import (
    AcademicTerm,
    AcademicYear,
    Campus,
    ClassGroup,
    Programme,
    SchoolConfiguration,
    SchoolLevel,
    StaffRole,
    Student,
    UserProfile,
)
from core.services.calendar_guard import get_active_academic_term
from core.services.student_completeness import (
    student_information_completeness_percentage,
)
from core.teacher_views import _resolve_active_year_and_term

User = get_user_model()


@override_settings(TENANCY_ENABLED=False)
class SchoolLevelsAndCampusesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.school = create_school()
        self.school.enabled_levels = list(SchoolLevel.values)
        self.school.save()
        cache.clear()

    def test_school_profile_validates_and_caches_all_configuration_fields(self):
        self.school.legal_name = "Example Education Trust"
        self.school.school_code = "SCH-01"
        self.school.ges_code = "GES-01"
        self.school.ownership_category = "private"
        self.school.residency_mode = "day"
        self.school.timezone = "Africa/Accra"
        self.school.currency = "GHS"
        self.school.language_code = "en"
        self.school.locale = "en_GH"
        self.school.save()
        cache.clear()

        with self.captureOnCommitCallbacks(execute=True):
            SchoolConfiguration.get_solo()
        cached_profile = SchoolConfiguration.get_solo()
        self.assertEqual(cached_profile.enabled_levels, list(SchoolLevel.values))
        self.assertEqual(cached_profile.legal_name, "Example Education Trust")
        self.assertEqual(cached_profile.school_code, "SCH-01")
        self.assertEqual(cached_profile.ges_code, "GES-01")
        self.assertEqual(cached_profile.ownership_category, "private")
        self.assertEqual(cached_profile.residency_mode, "day")
        self.assertEqual(cached_profile.currency, "GHS")
        self.assertEqual(cached_profile.locale, "en_GH")

        self.school.enabled_levels = ["UNKNOWN"]
        with self.assertRaises(ValidationError):
            self.school.full_clean()

    def test_class_group_form_generates_level_names_and_preserves_shs_names(self):
        programme = Programme.objects.create(name="Visual Arts", code="VA")
        cases = (
            (SchoolLevel.KG, 1, "A", None, "KG1A"),
            (SchoolLevel.PRIMARY, 4, "B", None, "P4B"),
            (SchoolLevel.JHS, 2, "A", None, "JHS2A"),
            (SchoolLevel.SHS, 2, "3", programme, "2VA3"),
            (SchoolLevel.SHTS, 2, "1", programme, "SHTS2VA-1"),
        )

        for school_level, grade, stream, selected_programme, expected_name in cases:
            with self.subTest(school_level=school_level):
                data = {
                    "school_level": school_level,
                    "grade_number": grade,
                    "stream": stream,
                    "programme": selected_programme.pk if selected_programme else "",
                    "campus": "",
                }
                form = ClassGroupForm(data=data)
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.save().name, expected_name)

        legacy_form = ClassGroupForm(
            data={
                "form_level": "1",
                "division": "1",
                "programme": programme.pk,
                "campus": "",
            }
        )
        self.assertTrue(legacy_form.is_valid(), legacy_form.errors)
        self.assertEqual(legacy_form.save().name, "1VA1")

    def test_migration_backfills_legacy_shs_grade_and_stream(self):
        programme = Programme.objects.create(name="Agriculture", code="VA")
        legacy_group = ClassGroup.objects.create(
            name="2VA3",
            programme=programme,
        )
        migration = import_module(
            "core.migrations.0102_school_profile_levels_and_campuses"
        )

        migration.backfill_shs_class_group_levels(
            apps,
            SimpleNamespace(connection=connection),
        )

        legacy_group.refresh_from_db()
        self.assertEqual(legacy_group.school_level, SchoolLevel.SHS)
        self.assertEqual(legacy_group.grade_number, 2)
        self.assertEqual(legacy_group.stream, "3")

    def test_day_only_basic_school_enrolls_without_programme_or_boarding(self):
        self.school.enabled_levels = [SchoolLevel.PRIMARY]
        self.school.residency_mode = "day"
        self.school.save()
        cache.clear()
        class_group = ClassGroup.objects.create(
            name="P4A",
            school_level=SchoolLevel.PRIMARY,
            grade_number=4,
            stream="A",
        )

        student = Student.objects.create(
            admission_no="DAY-001",
            index_number="DAY-IDX-001",
            full_name="Day Student",
            gender=Student.Gender.FEMALE,
            class_group=class_group,
            residency=Student.ResidencyStatus.DAY,
        )

        self.assertIsNone(student.programme)
        self.assertEqual(student.school_level, SchoolLevel.PRIMARY)
        self.assertIsNone(student.house)
        self.assertIsNone(student.dormitory)

    def test_basic_school_registration_accepts_a_class_instead_of_a_programme(self):
        class_group = ClassGroup.objects.create(
            name="P4A", school_level=SchoolLevel.PRIMARY, grade_number=4, stream="A"
        )
        self.assertIn(
            class_group, StudentRegistrationForm().fields["class_group"].queryset
        )
        data = {
            "admission_no": "BAS-001",
            "index_number": "BAS-IDX-001",
            "full_name": "Basic Student",
            "gender": Student.Gender.FEMALE,
            "residency": Student.ResidencyStatus.DAY,
        }
        form = StudentRegistrationForm({**data, "class_group": class_group.pk})
        self.assertTrue(form.is_valid(), form.errors)
        student = form.save()
        self.assertIsNone(student.programme)
        self.assertEqual(student_information_completeness_percentage(student), 100)

        self.assertEqual(
            StudentRegistrationForm(data).errors["programme"],
            ["Choose a programme, or a basic-level class group."],
        )

    def test_basic_class_options_load_without_a_programme(self):
        class_group = ClassGroup.objects.create(
            name="P4A", school_level=SchoolLevel.PRIMARY, grade_number=4, stream="A"
        )
        self.client.force_login(create_staff("options_admin", role=StaffRole.ADMIN))
        url = reverse("core:student_registration_options")
        params = {"type": "class_groups", "programme_id": ""}
        self.assertEqual(
            [row["id"] for row in self.client.get(url, params).json()["results"]],
            [str(class_group.pk)],
        )

        self.school.enabled_levels = [SchoolLevel.SHS]
        self.school.save()
        cache.clear()
        self.assertEqual(self.client.get(url, params).status_code, 400)

    def test_residency_modes_reject_the_opposite_student_type(self):
        self.school.residency_mode = "day"
        self.school.save()
        cache.clear()
        boarding_student = Student(
            admission_no="MODE-BOARD",
            index_number="MODE-BOARD-IDX",
            full_name="Boarding Student",
            gender=Student.Gender.MALE,
            residency=Student.ResidencyStatus.BOARDING,
        )
        with self.assertRaises(ValidationError) as day_error:
            boarding_student.full_clean()
        self.assertIn("residency", day_error.exception.message_dict)

        self.school.residency_mode = "boarding"
        self.school.save()
        cache.clear()
        day_student = Student(
            admission_no="MODE-DAY",
            index_number="MODE-DAY-IDX",
            full_name="Day Student",
            gender=Student.Gender.MALE,
            residency=Student.ResidencyStatus.DAY,
        )
        with self.assertRaises(ValidationError) as boarding_error:
            day_student.full_clean()
        self.assertIn("residency", boarding_error.exception.message_dict)

    def test_campus_main_is_demoted_and_student_campus_must_match_class(self):
        main_campus = Campus.objects.create(name="Main", code="MAIN", is_main=True)
        Campus.objects.create(name="West", code="WEST", is_main=True)
        main_campus.refresh_from_db()
        self.assertFalse(main_campus.is_main)

        class_group = ClassGroup.objects.create(
            name="P3A",
            school_level=SchoolLevel.PRIMARY,
            grade_number=3,
            stream="A",
            campus=main_campus,
        )
        student = Student(
            admission_no="CAMPUS-001",
            index_number="CAMPUS-IDX-001",
            full_name="Campus Student",
            gender=Student.Gender.FEMALE,
            class_group=class_group,
            campus=Campus.objects.get(code="WEST"),
            residency=Student.ResidencyStatus.DAY,
        )
        with self.assertRaises(ValidationError) as error:
            student.full_clean()
        self.assertIn("class_group", error.exception.message_dict)

    def test_campus_web_crud_and_delete_guard(self):
        admin = User.objects.create_superuser(
            username="campus-web-admin",
            email="campus@example.com",
            password="test-password-123",
        )
        UserProfile.objects.filter(user=admin).update(role=StaffRole.ADMIN)
        self.client.force_login(admin)

        created = self.client.post(
            reverse("core:configuration_entity_create", args=["campus"]),
            {
                "name": "North Campus",
                "code": "NORTH",
                "residency_mode": "",
                "is_main": "on",
                "is_active": "on",
            },
        )
        campus = Campus.objects.get(code="NORTH")
        self.assertEqual(created.status_code, 302)
        ClassGroup.objects.create(
            name="KG1A",
            school_level=SchoolLevel.KG,
            grade_number=1,
            campus=campus,
        )

        deleted = self.client.post(
            reverse(
                "core:configuration_entity_delete",
                args=["campus", campus.pk],
            ),
            follow=True,
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertTrue(Campus.objects.filter(pk=campus.pk).exists())
        self.assertContains(
            deleted,
            "Cannot remove this campus",
        )

    def test_campus_api_crud_and_delete_guard(self):
        cache.clear()
        admin = create_staff("campus-api-admin", role=StaffRole.ADMIN)
        token = token_from(login(self.client, admin.username))
        headers = auth(token)
        create_response = self.client.post(
            "/api/v1/configuration/entities/campus/",
            data='{"name":"East Campus","code":"EAST","is_main":true}',
            content_type="application/json",
            **headers,
        )
        self.assertEqual(create_response.status_code, 201, create_response.content)
        campus_id = create_response.json()["data"]["id"]
        campus = Campus.objects.get(pk=campus_id)
        ClassGroup.objects.create(
            name="P2B",
            school_level=SchoolLevel.PRIMARY,
            grade_number=2,
            campus=campus,
        )

        update_response = self.client.patch(
            f"/api/v1/configuration/entities/campus/{campus_id}/",
            data='{"name":"East Campus Updated"}',
            content_type="application/json",
            **headers,
        )
        self.assertEqual(update_response.status_code, 200, update_response.content)
        self.assertEqual(update_response.json()["data"]["name"], "East Campus Updated")

        delete_response = self.client.delete(
            f"/api/v1/configuration/entities/campus/{campus_id}/delete/",
            **headers,
        )
        self.assertEqual(delete_response.status_code, 409, delete_response.content)
        self.assertTrue(Campus.objects.filter(pk=campus_id).exists())

    def test_term_resolution_prefers_cohort_then_school_level_then_all_then_any(self):
        year = AcademicYear.objects.get(is_current=True)
        class_group = ClassGroup.objects.create(
            name="P4A",
            school_level=SchoolLevel.PRIMARY,
            grade_number=4,
            stream="A",
        )
        student = Student(class_group=class_group)

        def create_term(level):
            return AcademicTerm.objects.create(
                academic_year=year,
                term=AcademicTerm.TermChoice.TERM_1,
                level=level,
                start_date=year.start_date,
                end_date=year.end_date,
                is_current=True,
            )

        primary_term = create_term(AcademicTerm.LevelChoice.PRIMARY)
        cohort_term = create_term(AcademicTerm.LevelChoice.PRIMARY_4)
        any_term = create_term(AcademicTerm.LevelChoice.SHS_1)
        all_term = AcademicTerm.objects.get(
            academic_year=year,
            level=AcademicTerm.LevelChoice.ALL,
            is_current=True,
        )

        self.assertEqual(get_active_academic_term(student), cohort_term)
        _, teacher_term = _resolve_active_year_and_term(
            SimpleNamespace(GET={}, POST={}), class_group
        )
        self.assertEqual(teacher_term, cohort_term)

        cohort_term.is_current = False
        cohort_term.save()
        self.assertEqual(get_active_academic_term(student), primary_term)

        primary_term.is_current = False
        primary_term.save()
        self.assertEqual(get_active_academic_term(student), all_term)

        all_term.is_current = False
        all_term.save()
        self.assertEqual(get_active_academic_term(student), any_term)

    def test_terminal_basic_cohort_gets_expected_completion_year(self):
        self.school.enabled_levels = [SchoolLevel.PRIMARY]
        self.school.residency_mode = "day"
        self.school.save()
        cache.clear()
        year = AcademicYear.objects.get(is_current=True)
        class_group = ClassGroup.objects.create(
            name="P6A",
            school_level=SchoolLevel.PRIMARY,
            grade_number=6,
            stream="A",
        )

        student = Student.objects.create(
            admission_no="TERMINAL-001",
            index_number="TERMINAL-IDX-001",
            full_name="Terminal Grade Student",
            gender=Student.Gender.FEMALE,
            class_group=class_group,
            residency=Student.ResidencyStatus.DAY,
        )

        self.assertTrue(student.is_terminal_cohort)
        self.assertEqual(student.expected_completion_year, year)

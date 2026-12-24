"""School setup by level (D29): every step asks only for what the levels need."""
from datetime import date
from unittest.mock import patch

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase
from django_pgschemas.schema import activate_public

from core.models import (
    AcademicTerm,
    AcademicYear,
    ClassGroup,
    House,
    SchoolConfiguration,
    StaffRole,
    Student,
    UserProfile,
)
from platform_console.forms.onboarding import (
    MAX_CLASS_GROUP_ROWS,
    OnboardingCalendarForm,
    OnboardingFeaturesForm,
    OnboardingIdentityForm,
    OnboardingStructureForm,
    build_onboarding_structure_formsets,
    structure_sections,
)
from platform_console.tests.test_console_audit import ConsoleAuditTestCase
from tenancy.entitlements import feature_enabled, feature_fits_school_level
from tenancy.models import (
    OnboardingSession,
    OnboardingStatus,
    PlatformJob,
    PlatformJobStatus,
    Tenant,
)
from tenancy.services.jobs import process_platform_jobs
from tenancy.services.onboarding import SetupProfile
from tenancy.services.provisioning import provision_tenant
from tenancy.services.school_setup import create_basic_classes, set_school_levels

SCHOOL = {
    "name": "Levels School",
    "schema_name": "levels_school",
    "domain_name": "levels.example.test",
}
PRIMARY = SetupProfile(("PRIMARY",))
SHS = SetupProfile(("SHS",), "mixed")
COMBINED = SetupProfile(("JHS", "SHS"), "mixed")
CALENDAR = {
    "academic_year_start": "2026-09-08",
    "academic_year_end": "2027-07-30",
    "term": "1",
    "term_start": "2026-09-08",
    "term_end": "2026-12-17",
}


class SetupFormTests(SimpleTestCase):
    def identity(self, **values):
        return OnboardingIdentityForm(
            {
                "school_name": "Hill School",
                "schema_name": "hill",
                "domain": "hill.example.test",
                "confirmed": "on",
                **values,
            }
        )

    def test_levels_are_required_and_boarding_is_asked_for_shs_only(self):
        form = self.identity()
        self.assertIn("Choose at least one school level.", form.errors["enabled_levels"])

        form = self.identity(enabled_levels=["KG", "PRIMARY"], residency_mode="mixed")
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["residency_mode"], "")

        for level in ("SHS", "SHTS"):
            self.assertIn("residency_mode", self.identity(enabled_levels=[level]).errors)
        self.assertTrue(
            self.identity(enabled_levels=["SHTS"], residency_mode="day").is_valid()
        )

    def test_basic_school_keeps_the_features_it_is_not_asked_about(self):
        form = OnboardingFeaturesForm(
            {"addon_features": ["student_identity"]}, profile=PRIMARY
        )
        shown = [key for key, _ in form.fields["addon_features"].choices]
        self.assertNotIn("boarding_management", shown)
        self.assertEqual(
            OnboardingFeaturesForm(profile=PRIMARY).initial["addon_features"], shown
        )
        self.assertNotIn("movement_safety", shown)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            form.cleaned_data["addon_features"],
            ["student_identity", "boarding_management", "movement_safety"],
        )

    def test_boarding_starts_unticked_for_a_day_shs(self):
        day = OnboardingFeaturesForm(profile=SetupProfile(("SHS",), "day"))
        self.assertNotIn("boarding_management", day.initial["addon_features"])
        self.assertIn("movement_safety", day.initial["addon_features"])
        self.assertIn(
            "boarding_management",
            OnboardingFeaturesForm(profile=SHS).initial["addon_features"],
        )

    def test_calendar_choices_follow_the_levels(self):
        def terms(profile, name="term"):
            return [
                key for key, _ in OnboardingCalendarForm(profile=profile).fields[name].choices
            ]

        self.assertEqual(terms(PRIMARY), ["1", "2", "3"])
        self.assertEqual(terms(SHS), ["SEM1", "SEM2", "1", "2", "3"])
        self.assertEqual(terms(COMBINED), ["1", "2", "3"])
        self.assertEqual(
            terms(COMBINED, "secondary_term"), ["SEM1", "SEM2", "1", "2", "3"]
        )
        self.assertNotIn(
            "secondary_term", OnboardingCalendarForm(profile=SHS).fields
        )

    def test_term_must_fall_inside_the_academic_year(self):
        form = OnboardingCalendarForm(
            {**CALENDAR, "term_end": "2027-08-20"}, profile=PRIMARY
        )
        self.assertEqual(
            form.errors["term_end"], ["This date is outside the academic year."]
        )
        self.assertTrue(OnboardingCalendarForm(CALENDAR, profile=PRIMARY).is_valid())
        self.assertIn(
            "secondary_term_start",
            OnboardingCalendarForm(CALENDAR, profile=COMBINED).errors,
        )

    def test_sections_follow_levels_and_boarding(self):
        self.assertEqual(structure_sections(PRIMARY), ())
        self.assertEqual(
            structure_sections(SetupProfile(("SHS",), "day")),
            ("houses", "programmes", "class_groups"),
        )
        self.assertEqual(len(structure_sections(SHS)), 5)
        # Setups started before levels were asked for are SHS schools.
        self.assertEqual(len(structure_sections(SetupProfile())), 5)

    def test_class_counts_and_skip_cannot_be_mixed(self):
        def form(**values):
            return OnboardingStructureForm(
                values, profile=PRIMARY, class_counts={"P1": 2}
            )

        self.assertNotIn("create_houses", form().fields)
        self.assertFalse(form().is_valid())
        self.assertTrue(form(classes_P1="2", skip_structure="on").is_valid())
        self.assertFalse(form(classes_P1="3", skip_structure="on").is_valid())
        self.assertFalse(form(classes_P1="21").is_valid())
        entered = form(classes_P1="3", classes_P2="0")
        self.assertTrue(entered.is_valid(), entered.errors)
        self.assertEqual(entered.class_counts(), {"P1": 3, "P2": 0})

    def class_rows(self, rows, levels):
        data = {
            "class_groups-TOTAL_FORMS": str(len(rows)),
            "class_groups-INITIAL_FORMS": "0",
        }
        for index, row in enumerate(rows):
            for key, value in row.items():
                data[f"class_groups-{index}-{key}"] = value
        return build_onboarding_structure_formsets(
            data=data,
            programme_choices=(),
            class_programme_choices=[
                (name, name) for name in {row["programme_name"] for row in rows}
            ],
            class_levels=levels,
            sections=("class_groups",),
        )["class_groups"]

    def test_level_is_asked_per_class_only_when_shs_and_shts_are_both_run(self):
        row = {"form_level": "1", "programme_name": "Business", "divisions": "1"}

        for levels, expected in ((["SHS"], None), (["SHTS"], "SHTS")):
            formset = self.class_rows([row], levels)
            self.assertTrue(formset.is_valid(), formset.errors)
            self.assertNotIn("school_level", formset.forms[0].fields)
            self.assertEqual(formset.cleaned_data[0].get("school_level"), expected)

        both = [{**row, "school_level": level} for level in ("SHS", "SHTS")]
        self.assertTrue(self.class_rows(both, ["SHS", "SHTS"]).is_valid())
        self.assertFalse(
            self.class_rows([both[0], both[0]], ["SHS", "SHTS"]).is_valid()
        )

    def test_every_form_of_seven_programmes_fits(self):
        rows = [
            {"form_level": form, "programme_name": f"Programme {n}", "divisions": "1"}
            for form in "123"
            for n in range(7)
        ]
        self.assertTrue(self.class_rows(rows, ["SHS"]).is_valid())
        self.assertGreaterEqual(MAX_CLASS_GROUP_ROWS, 42)


class SetupJourneyTests(ConsoleAuditTestCase):
    """Take schools from the first step to activation in a real school database."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        activate_public()
        # Migrated once. Each test repeats the setup of this inactive school, and
        # its changes are rolled back.
        provision_tenant(**SCHOOL)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        activate_public()
        with connection.cursor() as cursor:
            cursor.execute('DROP SCHEMA IF EXISTS "levels_school" CASCADE')

    def setUp(self):
        super().setUp()
        # The school's tables are already there, so do not migrate them again.
        commands = patch(
            "tenancy.services.provisioning.call_command",
            side_effect=lambda name, **options: (
                None if name == "migrate" else call_command(name, **options)
            ),
        )
        commands.start()
        self.addCleanup(commands.stop)
        self.school = Tenant.objects.get(schema_name="levels_school")

    def step(self, session, step, **values):
        response = self.post(f"/onboarding/{session.pk}/", step=str(step), **values)
        session.refresh_from_db()
        return response

    def saved(self, session, step, **values):
        response = self.step(session, step, **values)
        form = (response.context or {}).get("step_form") if response.context else None
        self.assertEqual(
            response.status_code,
            302,
            f"step {step}: {getattr(form, 'errors', '')} {self.messages_from(response)}",
        )
        self.assertGreaterEqual(
            session.completed_step, step, self.messages_from(response)
        )
        return response

    def page(self, session, step):
        return self.get(f"/onboarding/{session.pk}/?step={step}")

    def create_school(self, levels, residency=""):
        self.post(
            "/onboarding/new/",
            step="1",
            school_name=SCHOOL["name"],
            schema_name=SCHOOL["schema_name"],
            domain=SCHOOL["domain_name"],
            enabled_levels=levels,
            residency_mode=residency,
            confirmed="on",
        )
        session = OnboardingSession.objects.get()
        self.saved(session, 2, domain=SCHOOL["domain_name"], confirmed="on")
        self.saved(
            session, 3, plan_tier="starter", billing_cycle="termly", currency="GHS"
        )
        shown = self.page(session, 4).context["step_form"]
        self.saved(session, 4, addon_features=shown.initial["addon_features"])
        self.post(f"/onboarding/{session.pk}/provision/")
        process_platform_jobs()
        activate_public()
        session.refresh_from_db()
        self.assertEqual(session.job.status, PlatformJobStatus.SUCCEEDED, session.job.log)
        self.saved(
            session,
            6,
            create_admin="on",
            username="levels-head",
            email="levels-head@example.test",
        )
        self.assert_administrator()
        return session

    @staticmethod
    def management(*keys):
        return {
            f"{key}-{name}": value
            for key in keys
            for name, value in (("TOTAL_FORMS", "1"), ("INITIAL_FORMS", "0"))
        }

    def import_students(self, session, text):
        for intent in ("preview", "import"):
            response = self.step(
                session,
                9,
                intent=intent,
                roster_file=SimpleUploadedFile(
                    "students.csv", text.encode(), content_type="text/csv"
                ),
            )
            preview = (response.context or {}).get("roster_preview") if (
                response.context
            ) else None
            self.assertFalse((preview or {}).get("errors"), preview)
        self.assertEqual(session.completed_step, 9)

    def finish(self, session):
        page = self.page(session, 10)
        self.saved(session, 10, activate_after_ready="on")
        self.assertEqual(session.status, OnboardingStatus.COMPLETED)
        self.school.refresh_from_db()
        self.assertTrue(self.school.is_active)
        cache.clear()
        return page

    def classes(self):
        with self.school:
            return sorted(ClassGroup.objects.values_list("name", flat=True))

    def terms(self):
        with self.school:
            return sorted(
                AcademicTerm.objects.filter(is_current=True).values_list("level", "term")
            )

    def assert_administrator(self):
        with self.school:
            profile = UserProfile.objects.get(user__username="levels-head")
            self.assertEqual(profile.role, StaffRole.ADMIN)

    def test_primary_school(self):
        session = self.create_school(["PRIMARY"])
        self.assertNotContains(self.page(session, 7), "Semester")
        self.saved(session, 7, **CALENDAR)

        page = self.page(session, 8)
        self.assertContains(page, "Primary 6")
        for hidden in ("Dormitories", "Programmes", "JHS 1", "data-structure-builder"):
            self.assertNotContains(page, hidden)
        # Hidden records sent by hand are ignored.
        self.saved(
            session,
            8,
            classes_P1="1",
            classes_P4="2",
            create_houses="on",
            **{"houses-0-name": "Red", **self.management("houses")},
        )
        self.assertEqual(self.classes(), ["P1", "P4A", "P4B"])

        page = self.page(session, 9)
        self.assertNotContains(page, "Gender, Programme")
        self.assertContains(page, "Repeat the Admission No there")
        self.import_students(
            session,
            "Admission No,Index Number,Full Name,Gender,Class\n"
            "L1,L1,Ama Mensah,Female,P1\nL2,L2,Kofi Boateng,Male,P4B\n",
        )
        page = self.finish(session)
        self.assertContains(page, "Primary: 3 classes")
        self.assertNotContains(page, "Day or boarding")

        with self.school:
            self.assertFalse(House.objects.exists())
            self.assertEqual(
                set(Student.objects.values_list("residency", flat=True)),
                {Student.ResidencyStatus.DAY},
            )
            self.assertFalse(SchoolConfiguration.objects.get().has_secondary_levels)
            self.assertFalse(feature_fits_school_level("movement_safety"))
        # In the plan, so exeats work at once if the school adds SHS later.
        self.assertTrue(feature_enabled("movement_safety", schema_name="levels_school"))
        self.assertTrue(
            feature_enabled("boarding_management", schema_name="levels_school")
        )
        self.assertContains(self.get("/schools/levels_school/"), "School levels")
        self.assertContains(self.get("/onboarding/"), "Primary")

    def test_kg_to_jhs_school(self):
        session = self.create_school(["KG", "PRIMARY", "JHS"])
        self.saved(session, 7, **CALENDAR)
        self.assertEqual(self.terms(), [("ALL", "1")])
        self.saved(session, 8, classes_KG1="1", classes_P6="1", classes_JHS2="3")
        self.assertEqual(self.classes(), ["JHS2A", "JHS2B", "JHS2C", "KG1", "P6"])
        self.saved(session, 9, skip_roster="on")
        self.finish(session)
        with self.school:
            self.assertTrue(SchoolConfiguration.objects.get().has_subject_departments)

    def test_shs_setup_works_as_before(self):
        session = self.create_school(["SHS"], "mixed")
        self.saved(
            session, 7, **{**CALENDAR, "term": "SEM1", "term_end": "2027-01-29"}
        )
        self.assertEqual(self.terms(), [("ALL", "SEM1")])
        page = self.page(session, 8)
        self.assertContains(page, "Dormitories")
        self.assertNotContains(page, "data-class-counts")
        self.saved(
            session,
            8,
            **self.management(
                "houses", "dormitories", "rooms", "programmes", "class_groups"
            ),
            **{
                "create_houses": "on",
                "houses-0-name": "Red",
                "create_dormitories": "on",
                "dormitories-0-house_name": "Red",
                "dormitories-0-name": "Block A",
                "dormitories-0-gender": "F",
                "create_programmes": "on",
                "programmes-0-name": "Business",
                "programmes-0-code": "B",
                "create_class_groups": "on",
                "class_groups-0-form_level": "1",
                "class_groups-0-programme_name": "Business",
                "class_groups-0-divisions": "2",
            },
        )
        self.assertEqual(self.classes(), ["1B1", "1B2"])
        self.import_students(
            session,
            "Admission No,Index Number,Full Name,Gender,Programme,Class,House,Residency\n"
            "S1,100,Esi Owusu,Female,Business,1B1,Red,Boarding\n",
        )
        self.finish(session)
        with self.school:
            self.assertEqual(Student.objects.get().house.name, "Red")
            self.assertEqual(SchoolConfiguration.objects.get().residency_mode, "mixed")
            self.assertTrue(feature_fits_school_level("movement_safety"))

    def test_shts_day_school(self):
        session = self.create_school(["SHTS"], "day")
        self.saved(session, 7, **{**CALENDAR, "term": "SEM1"})
        page = self.page(session, 8)
        self.assertContains(page, "this is a day school")
        self.assertNotContains(page, 'data-structure-section="dormitories"')
        self.saved(
            session,
            8,
            **self.management("houses", "programmes", "class_groups"),
            **{
                "create_programmes": "on",
                "programmes-0-name": "Technical Studies",
                "programmes-0-code": "TS",
                "create_class_groups": "on",
                "class_groups-0-form_level": "2",
                "class_groups-0-programme_name": "Technical Studies",
                "class_groups-0-divisions": "2",
            },
        )
        with self.school:
            self.assertEqual(
                sorted(
                    ClassGroup.objects.values_list("name", "school_level", "grade_number")
                ),
                [("SHTS2TS-1", "SHTS", 2), ("SHTS2TS-2", "SHTS", 2)],
            )
        self.saved(session, 9, skip_roster="on")
        self.finish(session)
        self.assertFalse(
            feature_enabled("boarding_management", schema_name="levels_school")
        )

    def test_jhs_and_shs_school(self):
        session = self.create_school(["JHS", "SHS"], "mixed")
        page = self.page(session, 7)
        self.assertContains(page, "KG, Primary and JHS")
        self.assertContains(page, "SHS and SHTS")
        second = {
            "secondary_term": "SEM1",
            "secondary_term_start": "2026-09-18",
            "secondary_term_end": "2027-01-29",
        }
        self.saved(session, 7, **CALENDAR, **second)
        self.assertEqual(self.terms(), [("JHS", "1"), ("SHS", "SEM1")])

        self.saved(
            session,
            8,
            **self.management(
                "houses", "dormitories", "rooms", "programmes", "class_groups"
            ),
            **{
                "classes_JHS1": "1",
                "create_houses": "on",
                "houses-0-name": "Red",
                "create_programmes": "on",
                "programmes-0-name": "Business",
                "programmes-0-code": "B",
                "create_class_groups": "on",
                "class_groups-0-form_level": "1",
                "class_groups-0-programme_name": "Business",
                "class_groups-0-divisions": "1",
            },
        )
        self.assertEqual(self.classes(), ["1B", "JHS1"])
        self.import_students(
            session,
            "Admission No,Index Number,Full Name,Gender,Programme,Class,House,Residency\n"
            "C1,C1,Yaw Addo,Male,,JHS1,,\n"
            "C2,200,Akua Sarpong,Female,Business,1B,Red,Day\n",
        )
        self.finish(session)
        with self.school:
            pupil = Student.objects.get(admission_no="C1")
            self.assertEqual(pupil.school_level, "JHS")
            self.assertEqual(pupil.residency, Student.ResidencyStatus.DAY)

    def test_calendar_can_be_corrected(self):
        session = self.create_school(["JHS", "SHS"], "mixed")
        second = {
            "secondary_term": "SEM1",
            "secondary_term_start": "2026-09-18",
            "secondary_term_end": "2027-01-29",
        }
        self.saved(session, 7, **CALENDAR, **second)
        self.assertContains(self.page(session, 7), 'value="2026-09-08"')

        self.saved(
            session,
            7,
            **{**CALENDAR, "academic_year_start": "2026-09-01", "term": "2"},
            **second,
        )

        self.assertEqual(self.terms(), [("JHS", "2"), ("SHS", "SEM1")])
        with self.school:
            self.assertEqual(AcademicYear.objects.get().start_date, date(2026, 9, 1))

    def test_levels_can_be_corrected_until_classes_use_them(self):
        session = self.create_school(["PRIMARY"])
        page = self.page(session, 1)
        self.assertContains(page, "You can still correct the school levels")
        self.assertNotContains(page, 'name="schema_name"')

        self.saved(session, 1, enabled_levels=["PRIMARY", "JHS"], residency_mode="")
        self.assertEqual(session.current_step, 7)
        self.saved(session, 7, **CALENDAR)
        self.assertContains(self.page(session, 8), "JHS 1")
        self.saved(session, 8, classes_P1="1")

        self.saved(session, 9, skip_roster="on")
        page = self.page(session, 10)
        self.assertContains(page, "No classes yet for Junior High School.")

        response = self.step(session, 1, enabled_levels=["JHS"], residency_mode="")
        self.assertIn(
            "Primary already has classes, so it cannot be removed.",
            self.messages_from(response),
        )
        with self.school:
            self.assertEqual(
                SchoolConfiguration.objects.get().enabled_levels, ["PRIMARY", "JHS"]
            )

    def test_answers_used_to_create_the_school_are_locked(self):
        session = self.create_school(["PRIMARY"])
        for step in (2, 3, 4):
            page = self.page(session, step)
            self.assertContains(page, "can no longer be changed here")
            self.assertContains(page, "/schools/levels_school/")
        response = self.step(
            session, 3, plan_tier="premium", billing_cycle="termly", currency="GHS"
        )
        self.assertIn("can no longer be changed", self.messages_from(response))
        self.assertEqual(session.step_data["plan_tier"], "starter")

    def test_class_numbers_only_add_classes(self):
        with self.school:
            set_school_levels(enabled_levels=["PRIMARY", "JHS"])
            create_basic_classes({"P4": 1})
            first = ClassGroup.objects.get(name="P4")
            create_basic_classes({"P4": 1, "P5": 0})
            create_basic_classes({"P4": 3})
            first.refresh_from_db()
            self.assertEqual((first.name, first.stream), ("P4A", "A"))
            self.assertEqual(ClassGroup.objects.count(), 3)
            with self.assertRaisesMessage(ValidationError, "already has 3 classes"):
                create_basic_classes({"P5": 2, "P4": 2})
            self.assertEqual(ClassGroup.objects.count(), 3)
            with self.assertRaisesMessage(ValidationError, "not a KG, Primary or JHS"):
                create_basic_classes({"SHS1": 1})


class UnfinishedSetupTests(ConsoleAuditTestCase):
    def draft(self, **step_data):
        return OnboardingSession.objects.create(
            operator="audit-owner",
            status=OnboardingStatus.READY,
            current_step=5,
            completed_step=4,
            step_data={
                "school_name": "Old Draft",
                "schema_name": "old_draft",
                "domain": "old-draft.example.test",
                **step_data,
            },
        )

    def test_a_draft_without_levels_is_asked_for_them_first(self):
        session = self.draft()

        response = self.post(f"/onboarding/{session.pk}/provision/")

        self.assertRedirects(
            response, f"/onboarding/{session.pk}/?step=1", fetch_redirect_response=False
        )
        self.assertIn("Choose the school's levels", self.messages_from(response))
        self.assertFalse(PlatformJob.objects.exists())
        self.assertContains(
            self.get(f"/onboarding/{session.pk}/?step=1"), 'value="old_draft"'
        )

    def test_answers_are_locked_while_the_school_is_being_created(self):
        session = self.draft(enabled_levels=["JHS"])
        self.post(f"/onboarding/{session.pk}/provision/")
        self.assertEqual(PlatformJob.objects.count(), 1)

        self.assertContains(
            self.get(f"/onboarding/{session.pk}/?step=1"), "The school is being created"
        )
        response = self.post(f"/onboarding/{session.pk}/", step="1", school_name="Other")

        self.assertIn("setup has started", self.messages_from(response))
        session.refresh_from_db()
        self.assertEqual(session.step_data["school_name"], "Old Draft")

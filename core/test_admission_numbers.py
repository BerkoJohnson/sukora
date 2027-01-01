"""Numbers filled in for new students from the school's own setting (D44)."""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from core.api.tests.factories import create_school, create_staff, create_student
from core.forms import StudentRegistrationForm
from core.models import (
    AcademicYear,
    ClassGroup,
    ConfigurationAuditLog,
    SchoolConfiguration,
    StaffRole,
    Student,
)
from core.services.admission_numbers import next_admission_number
from core.testing import ensure_active_calendar


class AdmissionNumberFixture(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        year, _ = ensure_active_calendar()
        self.year = year.start_date.year
        self.admin = create_staff("numbers-admin")
        self.client.force_login(self.admin)
        self.settings_url = reverse("core:school_identity_settings")

    def set_numbers(self, **changes):
        school = SchoolConfiguration.get_solo()
        values = {"auto": True, "prefix": "ATS", **changes}
        for name, value in values.items():
            setattr(school, f"admission_number_{name}", value)
        school.save()

    def post_settings(self, **changes):
        values = {
            "settings_part": "admission_numbers",
            "admission_number_auto": "on",
            "admission_number_prefix": "ATS",
            "admission_number_use_year": "on",
            "admission_number_digits": "3",
            "admission_number_start": "1",
            **changes,
        }
        return self.client.post(
            self.settings_url,
            {name: value for name, value in values.items() if value is not None},
            headers={"X-Dialog-Form": "1"},
        )


class NextNumberTests(AdmissionNumberFixture):
    def test_nothing_is_filled_in_until_the_school_asks(self):
        self.assertEqual(next_admission_number(), "")
        page = self.client.get(reverse("core:student_create"))
        self.assertNotIn("admission_no", page.context["form"].initial)

    def test_it_follows_the_highest_number_with_the_same_beginning(self):
        self.set_numbers()
        self.assertEqual(next_admission_number(), f"ATS-{self.year}-001")
        for number in (
            f"ATS-{self.year}-009",
            f"ats-{self.year}-0012",
            f"ATS-{self.year}-X99",
            f"ATS-{self.year - 1}-500",
            "777",
        ):
            create_student(number)
        self.assertEqual(next_admission_number(), f"ATS-{self.year}-013")

    def test_a_student_who_left_keeps_their_number(self):
        self.set_numbers()
        student = create_student(f"ATS-{self.year}-004")
        Student.all_objects.filter(pk=student.pk).update(
            status=Student.EnrollmentStatus.WITHDRAWN
        )
        self.assertEqual(next_admission_number(), f"ATS-{self.year}-005")

    def test_numbers_may_leave_out_the_year_or_the_beginning(self):
        create_student(f"ATS-{self.year}-050")
        self.set_numbers(use_year=False, digits=4)
        self.assertEqual(next_admission_number(), "ATS-0001")
        self.set_numbers(prefix="", use_year=True, digits=2)
        self.assertEqual(next_admission_number(), f"{self.year}-01")

    def test_the_starting_number_counts_in_its_own_year_only(self):
        self.post_settings(admission_number_start="613")
        self.assertEqual(next_admission_number(), f"ATS-{self.year}-613")
        old = AcademicYear.objects.get(is_current=True)
        AcademicYear.objects.update(is_current=False)
        AcademicYear.objects.create(
            start_date=old.start_date + timedelta(days=366),
            end_date=old.end_date + timedelta(days=366),
            is_current=True,
        )
        self.assertEqual(next_admission_number(), f"ATS-{self.year + 1}-001")

    def test_no_number_is_guessed_without_a_current_year(self):
        self.set_numbers()
        AcademicYear.objects.update(is_current=False)
        self.assertEqual(next_admission_number(), "")


class RegistrationTests(AdmissionNumberFixture):
    def setUp(self):
        super().setUp()
        school = SchoolConfiguration.get_solo()
        school.enabled_levels = ["JHS"]
        school.save()
        self.set_numbers()
        self.first = f"ATS-{self.year}-001"
        self.second = f"ATS-{self.year}-002"
        self.class_group = ClassGroup.objects.create(
            name="JHS1A", school_level="JHS", grade_number=7
        )

    def details(self, number, suggested=None, **changes):
        return {
            "admission_no": number,
            "suggested_admission_no": number if suggested is None else suggested,
            "full_name": "Ama Mensah",
            "gender": "female",
            "class_group": self.class_group.pk,
            **changes,
        }

    def register(self, *args, **changes):
        return self.client.post(
            reverse("core:student_create"), self.details(*args, **changes), follow=True
        )

    def numbers(self):
        return set(Student.objects.values_list("admission_no", flat=True))

    def test_the_form_opens_with_the_next_number(self):
        page = self.client.get(reverse("core:student_create"))
        self.assertContains(page, f'value="{self.first}"', count=2)
        self.assertContains(page, "Filled in for you.")
        self.register(self.first)
        self.assertEqual(self.numbers(), {self.first})

    def test_staff_may_type_another_number(self):
        self.register("OLD-77", self.first)
        self.assertEqual(self.numbers(), {"OLD-77"})

    def test_two_people_with_the_same_page_open_get_two_numbers(self):
        self.register(self.first)
        page = self.register(self.first, full_name="Kofi Boateng")
        self.assertEqual(self.numbers(), {self.first, self.second})
        self.assertContains(page, f"the admission number is {self.second}.")

    def test_a_number_used_between_checking_and_saving_is_replaced(self):
        form = StudentRegistrationForm(self.details(self.first), actor=self.admin)
        self.assertTrue(form.is_valid(), form.errors)
        create_student(self.first)
        self.assertEqual(form.save().admission_no, self.second)

    def test_a_used_number_that_staff_typed_is_refused_not_swapped(self):
        create_student("OLD-77")
        self.register("OLD-77", self.first)
        self.assertEqual(self.numbers(), {"OLD-77"})
        self.set_numbers(auto=False)
        self.register("OLD-77")
        self.assertEqual(self.numbers(), {"OLD-77"})

    def test_editing_a_student_never_changes_their_number(self):
        student = create_student("OLD-77")
        page = self.client.get(reverse("core:student_edit", args=[student.pk]))
        self.assertContains(page, 'value="OLD-77"')
        self.assertNotContains(page, "Filled in for you.")


class TwoPeopleAtOnceTests(TransactionTestCase):
    """Real database locks, which a normal test's single transaction hides."""

    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Row locks need PostgreSQL.")
        cache.clear()
        if not SchoolConfiguration.objects.exists():
            create_school()
        ensure_active_calendar()
        school = SchoolConfiguration.objects.get(pk=1)
        school.enabled_levels = ["JHS"]
        school.admission_number_auto = True
        school.admission_number_prefix = "ATS"
        school.save()
        self.class_group = ClassGroup.objects.create(
            name="JHS1A", school_level="JHS", grade_number=7
        )

    def test_both_students_are_saved_with_their_own_number(self):
        number = next_admission_number()
        barrier = threading.Barrier(2)

        def register(name):
            close_old_connections()
            try:
                form = StudentRegistrationForm(
                    {
                        "admission_no": number,
                        "suggested_admission_no": number,
                        "full_name": name,
                        "gender": "female",
                        "class_group": self.class_group.pk,
                    }
                )
                valid = form.is_valid()
                barrier.wait(timeout=10)
                return form.save().admission_no if valid else form.errors
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            saved = list(pool.map(register, ("Ama Mensah", "Esi Owusu"), timeout=30))
        self.assertEqual(len(set(saved)), 2)
        self.assertIn(number, saved)
        self.assertEqual(
            set(saved), set(Student.objects.values_list("admission_no", flat=True))
        )


class SettingsTests(AdmissionNumberFixture):
    def test_the_school_sets_its_numbers_in_configuration(self):
        response = self.post_settings(admission_number_digits="4")
        self.assertEqual(response.status_code, 200)
        page = self.client.get(reverse("core:configuration"))
        self.assertContains(page, f"Next number: ATS-{self.year}-0001")
        log = ConfigurationAuditLog.objects.get(actor=self.admin)
        self.assertFalse(log.details["previous"]["admission_number_auto"])
        self.assertTrue(log.details["current"]["admission_number_auto"])

    def test_mistakes_are_named_and_nothing_is_saved(self):
        for changes, words in (
            ({"admission_number_prefix": "A S!"}, "Use letters and numbers"),
            ({"admission_number_digits": "9"}, "less than or equal to 6"),
            (
                {"admission_number_prefix": "", "admission_number_use_year": None},
                "or include the year",
            ),
        ):
            with self.subTest(words):
                response = self.post_settings(**changes)
                self.assertEqual(response.status_code, 422)
                self.assertIn(words, " ".join(response.json()["errors"]))
        self.assertFalse(SchoolConfiguration.objects.get(pk=1).admission_number_auto)

    def test_a_starting_number_is_never_dropped_without_a_word(self):
        AcademicYear.objects.update(is_current=False)
        response = self.post_settings(admission_number_start="250")
        self.assertEqual(response.status_code, 422)
        self.assertIn(
            "Set the current academic year first", " ".join(response.json()["errors"])
        )
        # Chosen without the year, then kept when the year is added.
        self.post_settings(
            admission_number_start="250", admission_number_use_year=None
        )
        self.assertEqual(next_admission_number(), "ATS-250")
        AcademicYear.objects.update(is_current=True)
        self.post_settings(admission_number_start="250")
        self.assertEqual(next_admission_number(), f"ATS-{self.year}-250")

    def test_saving_the_school_identity_leaves_the_numbers_alone(self):
        self.set_numbers()
        self.client.post(
            self.settings_url, {"name": "New Name", "short_name": "NN"}
        )
        school = SchoolConfiguration.objects.get(pk=1)
        self.assertEqual(school.name, "New Name")
        self.assertTrue(school.admission_number_auto)

    def test_other_staff_cannot_change_them(self):
        self.client.force_login(create_staff("teacher", role=StaffRole.TEACHER))
        self.post_settings()
        self.assertFalse(SchoolConfiguration.objects.get(pk=1).admission_number_auto)

    def test_an_old_starting_number_is_shown_as_one(self):
        with patch("core.forms.current_admission_year", return_value=self.year - 1):
            self.post_settings(admission_number_start="613")
        page = self.client.get(reverse("core:configuration"))
        form = page.context["config_admission_number_form"]
        self.assertEqual(form["admission_number_start"].value(), 1)

"""Tests for the one-workbook school setup (D49)."""

import io
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from core.api.tests.factories import create_school, create_staff
from core.models import (
    ClassGroup,
    Department,
    Dormitory,
    House,
    PastResult,
    Programme,
    StaffInvite,
    StaffRole,
    Student,
    Subject,
)
from finance.models import StudentBill

STUDENT_COLUMNS = [
    "Admission No.",
    "Index Number",
    "Full Name",
    "Gender",
    "Programme",
    "Class",
    "Residency",
    "House",
    "Guardian Name",
    "Guardian Contact",
]


def workbook(**sheets):
    """An upload built from ``{sheet_name: [header_row, *rows]}``."""
    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name.replace("_", " "))
        for row in rows:
            sheet.append(row)
    data = io.BytesIO()
    book.save(data)
    return SimpleUploadedFile("setup.xlsx", data.getvalue())


def full_workbook(**changes):
    sheets = {
        "Programmes": [["Programme"], ["General Arts"]],
        "Subjects": [
            ["Subject", "Code", "Department", "Type"],
            ["Economics", "ECON", "Business", "Elective"],
        ],
        "Classes": [
            ["Class", "Level", "Year", "Programme"],
            ["1A1", "SHS", 1, "General Arts"],
        ],
        "Houses": [
            ["House", "Dormitory", "For", "Beds"],
            ["Unity", "Unity Girls", "Girls", 40],
        ],
        "Students": [
            STUDENT_COLUMNS,
            [
                "W-1",
                "0100001001",
                "Ama Mensah",
                "F",
                "General Arts",
                "1A1",
                "Boarding",
                "Unity",
                "Efua Mensah",
                "0244000111",
            ],
        ],
        "Fee_balances": [
            ["Admission No.", "Amount owed (GHS)", "Note"],
            ["W-1", 250.5, "From last year"],
        ],
        "Past_results": [
            ["Admission No.", "Academic Year", "Term", "Subject", "Score", "Grade"],
            ["W-1", "2025/2026", 1, "Economics", 72, "B3"],
        ],
    }
    sheets.update(changes)
    return workbook(**{name: rows for name, rows in sheets.items() if rows})


class SetupWorkbookTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_school()
        cls.admin = create_staff("wb-admin", role=StaffRole.ADMIN)
        cls.teacher = create_staff("wb-teacher", role=StaffRole.TEACHER)

    def setUp(self):
        cache.clear()
        self.client.force_login(self.admin)

    def upload(self, file, action="import"):
        return self.client.post(
            reverse("core:setup_workbook"), {"file": file, "action": action}
        )

    def errors(self, response):
        return " ".join(
            error
            for sheet in response.context["result"].sheets
            for error in sheet.errors
        )

    def nothing_saved(self):
        for model in (Programme, Subject, ClassGroup, House, Dormitory, PastResult):
            self.assertFalse(model.objects.exists(), model.__name__)
        self.assertFalse(Student.objects.exists())
        self.assertFalse(StudentBill.objects.exists())


class ImportTests(SetupWorkbookTestCase):
    def test_one_file_sets_everything_up(self):
        response = self.upload(full_workbook())

        self.assertEqual(self.errors(response), "")
        self.assertTrue(response.context["result"].saved)
        student = Student.objects.get(admission_no="W-1")
        self.assertEqual(student.class_group.name, "1A1")
        self.assertEqual(student.house.name, "Unity")
        self.assertEqual(Dormitory.objects.get().capacity, 40)
        self.assertEqual(Department.objects.get(name="Business").subjects.count(), 1)
        bill = StudentBill.objects.get(student=student)
        self.assertEqual(bill.lines.get().amount, Decimal("250.50"))
        result = PastResult.objects.get(student=student)
        self.assertEqual((result.term, result.score), (1, Decimal("72")))

    def test_checking_a_good_file_saves_nothing(self):
        response = self.upload(full_workbook(), action="check")

        self.assertFalse(response.context["result"].saved)
        self.assertEqual(self.errors(response), "")
        self.assertContains(response, "Nothing has been saved")
        self.nothing_saved()

    def test_one_bad_row_saves_nothing_at_all(self):
        response = self.upload(
            full_workbook(
                Fee_balances=[
                    ["Admission No.", "Amount owed (GHS)", "Note"],
                    ["NOBODY", 10, ""],
                ]
            )
        )

        self.assertIn("NOBODY", self.errors(response))
        self.assertFalse(response.context["result"].saved)
        self.nothing_saved()

    def test_every_sheet_reports_its_own_mistakes(self):
        response = self.upload(
            full_workbook(
                Classes=[["Class", "Level", "Year", "Programme"], ["1X", "UNI", 1, ""]],
                Past_results=[
                    [
                        "Admission No.",
                        "Academic Year",
                        "Term",
                        "Subject",
                        "Score",
                        "Grade",
                    ],
                    ["W-1", "last year", 4, "", 140, ""],
                ],
            )
        )

        errors = self.errors(response)
        for words in ("UNI", "2025/2026", "Term", "0 to 100"):
            self.assertIn(words, errors)
        self.nothing_saved()

    def test_things_already_set_up_are_left_alone(self):
        self.upload(full_workbook(Students=None, Fee_balances=None, Past_results=None))

        response = self.upload(
            full_workbook(Students=None, Fee_balances=None, Past_results=None)
        )

        self.assertTrue(response.context["result"].saved)
        self.assertEqual(ClassGroup.objects.count(), 1)
        self.assertEqual(
            sum(sheet.added for sheet in response.context["result"].sheets), 0
        )

    def test_an_opening_balance_is_entered_once(self):
        self.upload(full_workbook())

        response = self.upload(
            workbook(
                Fee_balances=[
                    ["Admission No.", "Amount owed (GHS)", "Note"],
                    ["W-1", 99, ""],
                ]
            )
        )

        self.assertIn("already", self.errors(response))
        self.assertEqual(StudentBill.objects.count(), 1)

    def test_staff_are_invited_only_by_a_real_import(self):
        file = lambda: workbook(
            Staff=[
                ["Name", "Role", "Phone", "Email"],
                ["Yaw Boateng", "Teacher", "0244000222", "yaw@example.com"],
            ]
        )
        with mock.patch("core.services.staff_invites._enqueue_email") as send:
            with self.captureOnCommitCallbacks(execute=True):
                checked = self.upload(file(), action="check")
            self.assertEqual(self.errors(checked), "")
            self.assertFalse(StaffInvite.objects.exists())
            send.assert_not_called()

            with self.captureOnCommitCallbacks(execute=True):
                self.upload(file())

        self.assertEqual(StaffInvite.objects.count(), 1)
        send.assert_called_once()


class PageTests(SetupWorkbookTestCase):
    def test_only_administrators_and_the_headmaster_may_use_it(self):
        self.client.force_login(self.teacher)

        response = self.upload(full_workbook())

        self.assertEqual(response.status_code, 302)
        self.nothing_saved()

    def test_the_blank_workbook_has_a_sheet_for_each_part(self):
        response = self.client.get(reverse("core:setup_workbook_template"))

        book = load_workbook(io.BytesIO(response.content))
        for name in (
            "Read me",
            "Programmes",
            "Subjects",
            "Classes",
            "Houses",
            "Staff",
            "Students",
            "Fee balances",
            "Past results",
        ):
            self.assertIn(name, book.sheetnames)

    def test_uploading_the_blank_workbook_says_it_is_empty(self):
        blank = self.client.get(reverse("core:setup_workbook_template")).content

        response = self.upload(SimpleUploadedFile("setup.xlsx", blank))

        self.assertContains(response, "nothing to import")

    def test_a_file_that_is_not_excel_is_refused(self):
        response = self.upload(SimpleUploadedFile("setup.xlsx", b"hello"))

        self.assertContains(response, "could not be read")

"""The five serious bugs from the audit of 27 December 2026."""

import io
from datetime import date, datetime, timedelta

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook, load_workbook

from core.api.tests.factories import (
    PASSWORD,
    create_guardian,
    create_house,
    create_school,
    create_staff,
    create_student,
)
from core.models import (
    Exeat,
    ExeatMovement,
    Guardian,
    Programme,
    StaffNotification,
    StaffRole,
    Student,
    WhatsAppConfiguration,
    WhatsAppDelivery,
)
from core.services.sms import normalize_phone_number
from core.services.student_import import import_student_roster
from core.tasks import enqueue_overdue_exeat_reminders


class SchoolWifiLoginTests(TestCase):
    """A whole school often shares one internet connection."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        create_school()

    def sign_in(self, username, password=PASSWORD):
        return Client().post(
            reverse("core:login"), {"username": username, "password": password}
        )

    def test_more_than_ten_staff_can_sign_in_from_one_connection(self):
        for number in range(12):
            create_staff(f"teacher{number}", role=StaffRole.TEACHER)
        for number in range(12):
            with self.subTest(number=number):
                self.assertEqual(self.sign_in(f"teacher{number}").status_code, 302)

    @override_settings(LOGIN_RATE_LIMIT=3)
    def test_guessing_one_password_is_still_stopped(self):
        create_staff("ama", role=StaffRole.TEACHER)
        create_staff("kofi", role=StaffRole.TEACHER)
        for guess in ("ama", "AMA", " ama "):
            self.assertEqual(self.sign_in(guess, "wrong").status_code, 200)

        response = self.sign_in("ama")
        self.assertEqual(response.status_code, 429)
        self.assertTemplateUsed(response, "registration/login.html")
        self.assertContains(response, "Too many tries", status_code=429)
        self.assertNotContains(
            response, "Invalid username or password", status_code=429
        )
        self.assertEqual(response["Retry-After"], "300")
        self.assertNotIn("_auth_user_id", response.client.session)
        self.assertEqual(self.sign_in("kofi").status_code, 302)

    @override_settings(LOGIN_IP_RATE_LIMIT=4)
    def test_guessing_many_usernames_is_still_stopped(self):
        create_staff("ama", role=StaffRole.TEACHER)
        for number in range(4):
            self.assertEqual(self.sign_in(f"nobody{number}", "x").status_code, 200)
        self.assertEqual(self.sign_in("ama").status_code, 429)


class OverdueStudentTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        create_school()
        self.house = create_house("Unity House")
        # Signed the passes but has since left, so is never the one alerted.
        former = create_staff(
            "former-senior",
            role=StaffRole.SENIOR_HOUSEMASTER,
            senior=True,
            is_active=False,
        )
        self.approver = former.housemaster

    def overdue(self, number, *, late=timedelta(minutes=30)):
        now = timezone.now()
        guardian = create_guardian(f"Guardian {number}", f"+23320000010{number}")
        Guardian.objects.filter(pk=guardian.pk).update(whatsapp_opt_in=True)
        exeat = Exeat.objects.create(
            student=create_student(
                f"LATE-{number}", house=self.house, guardian=guardian
            ),
            expected_departure=now - timedelta(days=3),
            expected_return=now - late,
            reason="Family visit",
            destination="Kumasi",
            status=Exeat.Status.APPROVED,
            approved_by=self.approver,
        )
        ExeatMovement.objects.create(
            exeat=exeat, actual_departure=now - timedelta(days=3)
        )
        return exeat

    def alerted(self):
        return set(
            StaffNotification.objects.filter(
                title="Student missed expected return"
            ).values_list("user__username", flat=True)
        )

    @override_settings(WHATSAPP_ENABLED=True)
    def test_whatsapp_reminders_reach_every_overdue_family(self):
        WhatsAppConfiguration.objects.update_or_create(
            pk=1, defaults={"enabled": True}
        )
        exeats = [self.overdue(number, late=timedelta(days=1)) for number in (1, 2)]

        enqueue_overdue_exeat_reminders()

        self.assertEqual(
            set(
                WhatsAppDelivery.objects.filter(
                    event_type=WhatsAppDelivery.EventType.OVERDUE
                ).values_list("exeat_id", flat=True)
            ),
            {exeat.pk for exeat in exeats},
        )

    def test_the_housemaster_is_alerted_and_not_the_tutor(self):
        create_staff("a-tutor", role=StaffRole.HOUSE_TUTOR, house=self.house)
        create_staff("z-master", role=StaffRole.HOUSEMASTER, house=self.house)
        self.overdue(1)
        enqueue_overdue_exeat_reminders()
        self.assertEqual(self.alerted(), {"z-master"})

    def test_senior_staff_are_alerted_when_the_house_has_only_a_tutor(self):
        create_staff("a-tutor", role=StaffRole.HOUSE_TUTOR, house=self.house)
        create_staff("domestic", role=StaffRole.DOMESTIC_HEAD)
        self.overdue(1)
        enqueue_overdue_exeat_reminders()
        self.assertEqual(self.alerted(), {"domestic"})


class PhoneNumberTests(SimpleTestCase):
    def test_every_way_of_writing_a_ghana_number_gives_the_same_number(self):
        for written in (
            "0244123456",
            "244123456",
            "+244123456",
            "233244123456",
            "+233 24 412 3456",
            "00233244123456",
            "+2330244123456",
        ):
            with self.subTest(written=written):
                self.assertEqual(normalize_phone_number(written), "+233244123456")

    def test_foreign_numbers_are_left_alone(self):
        for written, saved in (
            ("+447911123456", "+447911123456"),
            ("00447911123456", "+447911123456"),
            ("+14155550123", "+14155550123"),
        ):
            with self.subTest(written=written):
                self.assertEqual(normalize_phone_number(written), saved)


class ExcelStudentListTests(TestCase):
    HEADERS = (
        "Admission No.", "Index Number", "Full Name", "Gender", "Date of Birth",
        "Guardian Name", "Guardian Contact", "Programme", "Residency",
    )

    def setUp(self):
        create_school()
        Programme.objects.create(name="General Science", code="GSCI")

    def load(self, birthday, phone):
        workbook = Workbook()
        workbook.active.append(self.HEADERS)
        workbook.active.append(
            ("ADM-1", "IDX-1", "Ama Mensah", "Female", birthday, "Yaw Mensah",
             phone, "General Science", "Day")
        )
        data = io.BytesIO()
        workbook.save(data)
        return import_student_roster(
            SimpleUploadedFile("students.xlsx", data.getvalue())
        )

    def test_a_real_excel_date_and_a_number_without_its_zero_are_understood(self):
        for birthday in (date(2010, 5, 1), datetime(2010, 5, 1), "01/05/2010"):
            with self.subTest(birthday=birthday):
                Student.objects.all().delete()
                Guardian.objects.all().delete()
                imported, errors = self.load(birthday, 244123456)
                self.assertEqual((imported, errors), (1, []))
                student = Student.objects.get()
                self.assertEqual(student.date_of_birth, date(2010, 5, 1))
                self.assertEqual(student.guardian.phone_number, "+233244123456")

    def test_a_ghana_number_with_missing_digits_is_refused_with_its_row(self):
        imported, errors = self.load("01/05/2010", "024412345")
        self.assertEqual(imported, 0)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("row 2", errors[0])
        self.assertIn("not a complete Ghana number", errors[0])
        self.assertFalse(Student.objects.exists())

    def test_the_template_keeps_zeros_and_can_be_uploaded_again(self):
        client = Client()
        client.force_login(create_staff("office", role=StaffRole.ADMIN))
        response = client.get(reverse("core:student_import_template"))
        self.assertIn("student-import-template.xlsx", response["Content-Disposition"])
        sheet = load_workbook(io.BytesIO(response.content)).active
        columns = {cell.value: cell.column_letter for cell in sheet[1]}
        for name in ("Admission No.", "Index Number", "Guardian Contact"):
            with self.subTest(name=name):
                self.assertEqual(
                    sheet.column_dimensions[columns[name]].number_format, "@"
                )

        workbook = sheet.parent
        for name, value in {
            "Admission No.": "ADM-1", "Index Number": "0012345",
            "Full Name": "Ama Mensah", "Gender": "Female",
            "Date of Birth": date(2010, 5, 1), "Residency": "Day",
            "Programme": "General Science",
            "Guardian Name": "Yaw Mensah", "Guardian Contact": "0244123456",
        }.items():
            sheet[f"{columns[name]}2"] = value
        data = io.BytesIO()
        workbook.save(data)
        imported, errors = import_student_roster(
            SimpleUploadedFile("students.xlsx", data.getvalue())
        )
        self.assertEqual((imported, errors), (1, []))
        self.assertEqual(Student.objects.get().index_number, "0012345")

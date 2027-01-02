"""Tests for health alerts and medicines (D50)."""

import io

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook

from core.api.tests.factories import (
    create_house,
    create_school,
    create_staff,
    create_student,
)
from core.models import (
    AuditEvent,
    ClassGroup,
    HealthAlert,
    MedicineGiven,
    StaffRole,
    Student,
    get_user_profile,
)
from core.services import health

DETAILS = "Diagnosed at Korle Bu in 2024."


class HealthTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_school()
        cls.house = create_house("Unity House")
        cls.other_house = create_house("Aggrey House")
        cls.nurse = create_staff("h-nurse", role=StaffRole.MEDICAL)
        cls.admin = create_staff("h-admin", role=StaffRole.ADMIN)
        cls.head = create_staff("h-head", role=StaffRole.HEADMASTER)
        cls.housemaster = create_staff(
            "h-hm", role=StaffRole.HOUSEMASTER, house=cls.house
        )
        cls.form_master = create_staff("h-form", role=StaffRole.FORM_MASTER)
        cls.teacher = create_staff("h-teacher", role=StaffRole.TEACHER)
        cls.classroom = ClassGroup.objects.create(
            name="1A1", form_master=get_user_profile(cls.form_master)
        )
        cls.ama = create_student("H-1", full_name="Ama Serwaa", house=cls.house)
        cls.kofi = create_student(
            "H-2", full_name="Kofi Antwi", house=cls.other_house
        )
        Student.objects.filter(pk=cls.kofi.pk).update(class_group=cls.classroom)

    def setUp(self):
        cache.clear()

    def alert(self, student, share=True, **fields):
        fields.setdefault("condition", HealthAlert.Condition.ASTHMA)
        fields.setdefault("care_note", "Sit them up and call the nurse.")
        return health.save_alert(
            HealthAlert(student=student, **fields),
            actor=self.nurse,
            share_with_staff=share,
            details=DETAILS,
        )

    def page(self, user, name, *args, **query):
        self.client.force_login(user)
        return self.client.get(reverse(f"core:{name}", args=args), query)


class WhoSeesTests(HealthTestCase):
    def setUp(self):
        super().setUp()
        self.mine = self.alert(self.ama)
        self.other = self.alert(self.kofi)

    def seen(self, user):
        return set(health.shared_alerts(user))

    def test_house_staff_see_their_own_house(self):
        self.assertEqual(self.seen(self.housemaster), {self.mine})

    def test_a_class_teacher_sees_their_own_class(self):
        self.assertEqual(self.seen(self.form_master), {self.other})

    def test_others_see_nothing(self):
        for user in (self.admin, self.head, self.teacher):
            with self.subTest(user.username):
                self.assertEqual(self.seen(user), set())

    def test_an_alert_kept_private_is_not_shared(self):
        private = self.alert(
            self.ama, share=False, condition=HealthAlert.Condition.SICKLE_CELL
        )

        self.assertNotIn(private, self.seen(self.housemaster))

    def test_an_ended_alert_is_not_shared(self):
        health.end_alert(self.mine, actor=self.nurse)

        self.assertEqual(self.seen(self.housemaster), set())

    def test_the_shared_page_never_shows_the_details(self):
        response = self.page(self.housemaster, "health_alerts")

        self.assertContains(response, "Sit them up")
        self.assertContains(response, "Ama Serwaa")
        self.assertNotContains(response, DETAILS)
        self.assertNotContains(response, "Kofi Antwi")

    def test_the_student_record_shows_the_shared_note(self):
        response = self.page(self.housemaster, "student_record", self.ama.pk)

        self.assertContains(response, "Sit them up")
        self.assertNotContains(response, DETAILS)

    def test_only_the_medical_lead_opens_health_records(self):
        for user in (self.admin, self.head, self.housemaster):
            with self.subTest(user.username):
                self.assertEqual(
                    self.page(user, "health_student", self.ama.pk).status_code, 403
                )
        self.assertContains(
            self.page(self.nurse, "health_student", self.ama.pk), DETAILS
        )


class RecordingTests(HealthTestCase):
    def post(self, name, *args, **data):
        self.client.force_login(self.nurse)
        return self.client.post(reverse(f"core:{name}", args=args), data, follow=True)

    def test_the_nurse_adds_an_alert(self):
        self.post(
            "health_student",
            self.ama.pk,
            form="alert",
            condition="allergy",
            care_note="No groundnuts.",
            details="Swells quickly.",
            share_with_staff="on",
        )

        alert = HealthAlert.objects.get()
        self.assertTrue(alert.share_with_staff)
        self.assertEqual(alert.recorded_by, self.nurse)
        event = AuditEvent.objects.get(action=AuditEvent.Action.HEALTH_RECORD)
        self.assertNotIn("groundnut", event.summary.lower())
        self.assertNotIn("allergy", event.summary.lower())

    def test_a_medicine_is_recorded_and_cannot_be_changed(self):
        self.post(
            "health_student",
            self.ama.pk,
            form="medicine",
            medicine="Paracetamol",
            dose="500 mg",
            note="Headache",
        )

        given = MedicineGiven.objects.get()
        self.assertEqual(given.given_by, self.nurse)
        with self.assertRaises(ValidationError):
            given.save()
        with self.assertRaises(ValidationError):
            given.delete()

    def test_the_nurse_finds_a_student_by_name(self):
        response = self.page(self.nurse, "health_records", q="serw")

        self.assertContains(response, "Ama Serwaa")
        self.assertNotContains(response, "Kofi Antwi")

    def upload(self, rows):
        book = Workbook()
        for row in rows:
            book.active.append(row)
        data = io.BytesIO()
        book.save(data)
        return self.post(
            "health_upload",
            file=SimpleUploadedFile("health.xlsx", data.getvalue()),
        )

    HEADERS = ["Admission No.", "Condition", "What to do", "Details", "Share"]

    def test_a_list_of_alerts_can_be_uploaded(self):
        self.upload(
            [
                self.HEADERS,
                ["H-1", "Asthma", "Call the nurse.", "Since 2020", "Yes"],
                ["H-2", "Sickle cell", "Give water.", "", "No"],
            ]
        )

        self.assertEqual(HealthAlert.objects.count(), 2)
        self.assertEqual(HealthAlert.objects.filter(share_with_staff=True).count(), 1)

    def test_one_bad_row_uploads_nothing(self):
        response = self.upload(
            [
                self.HEADERS,
                ["H-1", "Asthma", "Call the nurse.", "", "Yes"],
                ["NOBODY", "Flu-ish", "", "", "maybe"],
            ]
        )

        self.assertFalse(HealthAlert.objects.exists())
        self.assertContains(response, "NOBODY")

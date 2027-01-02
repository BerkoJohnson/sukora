"""Tests for the speak-up box: unsigned reports from students (D48)."""

from unittest import mock

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from core.api.tests.factories import create_school, create_staff
from core.models import (
    AuditEvent,
    Campus,
    SchoolConfiguration,
    SpeakUpBox,
    SpeakUpNote,
    SpeakUpReport,
    StaffNotification,
    StaffRole,
)
from core.services import speak_up

SECRET = "A senior boy takes my food every night."


class SpeakUpTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_school()
        cls.counsellor = create_staff("su-counsellor", role=StaffRole.COUNSELLOR)
        cls.head = create_staff("su-head", role=StaffRole.HEADMASTER)
        cls.admin = create_staff("su-admin", role=StaffRole.ADMIN)
        cls.teacher = create_staff("su-teacher", role=StaffRole.TEACHER)

    def setUp(self):
        cache.clear()
        self.box = speak_up.open_box(self.admin)

    def url(self, token=None):
        return reverse("core:speak_up_public", args=[token or self.box.token])

    def post(self, **changes):
        self.client.logout()
        data = {"category": "bullying", "details": SECRET, **changes}
        return self.client.post(self.url(), data)

    def report(self, **fields):
        fields.setdefault("details", SECRET)
        return speak_up.submit(category="bullying", **fields)

    def staff_page(self, user, name, *args):
        self.client.force_login(user)
        return self.client.get(reverse(f"core:{name}", args=args))


class PublicPageTests(SpeakUpTestCase):
    def test_a_student_reports_without_signing_in(self):
        response = self.post()

        report = SpeakUpReport.objects.get()
        self.assertEqual(report.details, SECRET)
        self.assertEqual(report.status, SpeakUpReport.Status.NEW)
        self.assertFalse(report.about_headmaster)
        self.assertRedirects(response, f"{self.url()}?sent=1")
        self.assertContains(self.client.get(f"{self.url()}?sent=1"), "has been sent")

    def test_the_page_shows_who_to_call(self):
        self.box.school_contact = "Ask for Madam Efua in the guidance office."
        self.box.save()

        response = self.client.get(self.url())

        for words in ("112", "0800 800 800", "Madam Efua"):
            self.assertContains(response, words)
        self.assertIn("noindex", response["X-Robots-Tag"])

    def test_the_page_lets_a_browser_say_where_the_form_came_from(self):
        # With "no-referrer" a browser posts Origin: null and CSRF refuses it.
        response = self.client.get(self.url())

        self.assertContains(response, 'content="same-origin"')

    def test_the_headmaster_box_is_kept(self):
        self.post(about_headmaster="on")

        self.assertTrue(SpeakUpReport.objects.get().about_headmaster)

    def test_an_empty_report_is_not_kept(self):
        response = self.post(details="  ")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(SpeakUpReport.objects.exists())

    def test_a_closed_box_takes_nothing(self):
        speak_up.close_box(self.admin)

        response = self.post()

        self.assertContains(response, "not taking reports")
        self.assertFalse(SpeakUpReport.objects.exists())

    def test_an_old_poster_stops_working_after_a_new_link(self):
        old = self.box.token

        speak_up.new_link(self.admin)

        self.assertEqual(self.client.get(self.url(old)).status_code, 404)

    def test_one_network_cannot_flood_the_box(self):
        with mock.patch("core.speak_up_views.RATE_LIMIT", 2):
            responses = [self.post() for _ in range(3)]

        self.assertEqual(responses[-1].status_code, 429)
        self.assertEqual(SpeakUpReport.objects.count(), 2)

    def test_nothing_identifying_is_stored(self):
        stored = {field.name for field in SpeakUpReport._meta.get_fields()}

        self.assertEqual(
            stored,
            {
                "id",
                "created_at",
                "updated_at",
                "category",
                "details",
                "about_headmaster",
                "campus",
                "status",
                "notes",
            },
        )

    def test_a_basic_school_has_the_box_too(self):
        SchoolConfiguration.objects.update(enabled_levels=["PRIMARY"])
        cache.clear()

        self.assertEqual(self.client.get(self.url()).status_code, 200)


class WhoReadsTests(SpeakUpTestCase):
    def setUp(self):
        super().setUp()
        self.plain = self.report()
        self.about_head = self.report(about_headmaster=True, details="About the head")

    def listed(self, user):
        return set(speak_up.reports_for(user))

    def test_the_counsellor_reads_every_report(self):
        self.assertEqual(self.listed(self.counsellor), {self.plain, self.about_head})

    def test_the_headmaster_never_sees_a_report_about_the_headmaster(self):
        self.assertEqual(self.listed(self.head), {self.plain})
        response = self.staff_page(self.head, "speak_up_report", self.about_head.pk)
        self.assertEqual(response.status_code, 404)
        self.assertNotContains(
            self.staff_page(self.head, "speak_up_reports"), "About the head"
        )

    def test_administrators_manage_the_box_but_read_nothing(self):
        self.assertEqual(self.listed(self.admin), set())
        response = self.staff_page(self.admin, "speak_up_reports")
        self.assertContains(response, "Print the poster")
        self.assertNotContains(response, SECRET)
        response = self.staff_page(self.admin, "speak_up_report", self.plain.pk)
        self.assertEqual(response.status_code, 404)

    def test_teachers_are_turned_away(self):
        self.assertEqual(
            self.staff_page(self.teacher, "speak_up_reports").status_code, 302
        )

    def test_only_those_who_may_read_are_told(self):
        told = lambda report: set(
            StaffNotification.objects.filter(
                url=reverse("core:speak_up_report", args=[report.pk])
            ).values_list("user__username", flat=True)
        )

        self.assertEqual(told(self.plain), {"su-counsellor", "su-head"})
        self.assertEqual(told(self.about_head), {"su-counsellor"})
        self.assertFalse(
            StaffNotification.objects.filter(message__contains="food").exists()
        )

    def test_a_counsellor_on_one_campus_sees_their_own_and_unplaced_reports(self):
        north = Campus.objects.create(name="North", code="N")
        south = Campus.objects.create(name="South", code="S")
        profile = self.counsellor.profile
        profile.campus = north
        profile.save(update_fields=["campus"])
        mine = self.report(campus=north)
        self.report(campus=south)

        self.assertEqual(
            self.listed(self.counsellor), {self.plain, self.about_head, mine}
        )


class FollowUpTests(SpeakUpTestCase):
    def setUp(self):
        super().setUp()
        self.item = self.report()

    def note(self, user, **data):
        self.client.force_login(user)
        data = {"text": "Spoke to the house staff.", "status": "in_hand", **data}
        return self.client.post(
            reverse("core:speak_up_report", args=[self.item.pk]), data
        )

    def test_a_reader_records_what_was_done(self):
        self.note(self.counsellor)

        self.item.refresh_from_db()
        note = self.item.notes.get()
        self.assertEqual(self.item.status, SpeakUpReport.Status.IN_HAND)
        self.assertEqual(note.author, self.counsellor)
        self.assertFalse(AuditEvent.objects.filter(target_id=str(self.item.pk)))

    def test_notes_cannot_be_changed_or_removed(self):
        self.note(self.head)
        note = SpeakUpNote.objects.get()

        with self.assertRaises(ValidationError):
            note.save()
        with self.assertRaises(ValidationError):
            note.delete()

    def test_an_administrator_cannot_add_a_note(self):
        self.assertEqual(self.note(self.admin).status_code, 404)
        self.assertFalse(SpeakUpNote.objects.exists())


class ManageBoxTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_school()
        cls.admin = create_staff("box-admin", role=StaffRole.ADMIN)
        cls.teacher = create_staff("box-teacher", role=StaffRole.TEACHER)

    def setUp(self):
        cache.clear()

    def act(self, user, action, **data):
        self.client.force_login(user)
        return self.client.post(
            reverse("core:speak_up_box", args=[action]), data, follow=True
        )

    def test_the_box_cannot_open_with_no_counsellor(self):
        response = self.act(self.admin, "open")

        self.assertContains(response, "School Counsellor account")
        self.assertFalse(SpeakUpBox.objects.filter(is_open=True).exists())

    def test_managers_open_and_close_it_and_it_is_recorded(self):
        create_staff("box-counsellor", role=StaffRole.COUNSELLOR)

        self.act(self.admin, "open")
        self.assertTrue(SpeakUpBox.objects.get().is_open)
        self.act(self.admin, "contact", school_contact="Room 4")
        self.act(self.admin, "close")

        box = SpeakUpBox.objects.get()
        self.assertFalse(box.is_open)
        self.assertEqual(box.school_contact, "Room 4")
        self.assertEqual(
            AuditEvent.objects.filter(action=AuditEvent.Action.SPEAK_UP_BOX).count(),
            3,
        )

    def test_teachers_cannot_change_the_box(self):
        create_staff("box-counsellor-2", role=StaffRole.COUNSELLOR)

        self.act(self.teacher, "open")

        self.assertFalse(SpeakUpBox.objects.filter(is_open=True).exists())

    def test_the_poster_has_a_qr_code_and_the_link(self):
        create_staff("box-counsellor-3", role=StaffRole.COUNSELLOR)
        self.act(self.admin, "open")
        box = SpeakUpBox.objects.get()

        response = self.client.get(reverse("core:speak_up_poster"))

        self.assertContains(response, "data:image/svg+xml;base64,")
        self.assertContains(
            response, reverse("core:speak_up_public", args=[box.token])
        )

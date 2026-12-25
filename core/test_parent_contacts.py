"""The parent contact log: who reads and writes it, and its follow-ups (D34)."""

from datetime import timedelta

from django.contrib import admin
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AcademicTerm,
    AuditEvent,
    Campus,
    Guardian,
    ParentConversation,
    StaffRole,
    Student,
)
from core.services.sms import _conversation_for_exeat
from core.services.student_contacts import block_contact, contact_list
from core.test_role_flows import RoleFlowFixture

FOLLOW_UPS = reverse("core:parent_follow_ups")
NOTES = "Mother asked about the fees"
READERS = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.ACADEMIC_HEAD,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.HOUSEMASTER,
)


class ParentContactFixture(RoleFlowFixture):
    def setUp(self):
        super().setUp()
        self.outsider = self.student("B2", "Yaw Other", Student.ResidencyStatus.DAY)
        if self.house and self.outsider.house_id:
            Student.objects.filter(pk=self.outsider.pk).update(house=self.other_house)
            self.outsider.refresh_from_db()

    def add(self, student=None, **fields):
        return ParentConversation.objects.create(
            student=student or self.boarder,
            **{
                "summary": "Fees",
                "notes": NOTES,
                "follow_up_date": timezone.localdate(),
                **fields,
            },
        )

    def data(self, **changes):
        return {
            "guardian": self.boarder.guardian_id,
            "channel": "phone",
            "initiated_by": "parent",
            "summary": "Fees",
            "notes": NOTES,
            "outcome": "resolved",
            "follow_up_date": "",
            **changes,
        }

    def record(self, client, student=None, **changes):
        student = student or self.boarder
        return client.post(
            reverse("core:parent_contact_create", args=[student.pk]),
            self.data(**changes),
            follow=True,
        )

    def done(self, client, contact, **data):
        return client.post(
            reverse("core:parent_follow_up_done", args=[contact.pk]), data, follow=True
        )

    def record_url(self, student=None):
        return reverse("core:student_record", args=[(student or self.boarder).pk])


class ParentContactAccessTests(ParentContactFixture):
    def test_only_the_agreed_roles_read_or_write(self):
        contact = self.add()
        for role in StaffRole.values:
            with self.subTest(role):
                house = self.house if role in ("HOUSEMASTER", "HOUSE_TUTOR") else None
                client = self.signed_in(self.staff(role.lower(), role, house=house))
                page = client.get(self.record_url())
                before = ParentConversation.objects.count()
                self.record(client)
                added = ParentConversation.objects.count() - before
                if role in READERS:
                    self.assertContains(page, NOTES)
                    self.assertIn(f'href="{FOLLOW_UPS}"', self.sidebar(page))
                    self.assertContains(client.get(FOLLOW_UPS), NOTES)
                    self.assertEqual(added, 1)
                    continue
                self.assertNotIn(NOTES, page.content.decode())
                self.assertNotIn("Parent contact log", page.content.decode())
                self.assertNotEqual(client.get(FOLLOW_UPS).status_code, 200)
                self.done(client, contact)
                contact.refresh_from_db()
                self.assertFalse(contact.follow_up_completed)
                self.assertEqual(added, 0)

    def test_house_tutor_opens_the_record_without_the_log(self):
        self.add()
        client = self.signed_in(
            self.staff("tutor", StaffRole.HOUSE_TUTOR, house=self.house)
        )
        page = client.get(self.record_url())
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, NOTES)

    def test_housemaster_reaches_only_their_own_house(self):
        other = self.add(self.outsider, notes="Another family")
        client = self.signed_in(
            self.staff("house", StaffRole.HOUSEMASTER, house=self.house)
        )
        self.assertNotContains(client.get(FOLLOW_UPS), "Another family")
        self.assertEqual(self.record(client, self.outsider).status_code, 404)
        self.assertEqual(self.done(client, other).status_code, 404)

    def test_another_campus_is_not_reachable(self):
        north = Campus.objects.create(name="North", code="N", is_main=True)
        south = Campus.objects.create(name="South", code="S")
        Student.objects.filter(pk=self.boarder.pk).update(campus=south)
        type(self.house).objects.filter(pk=self.house.pk).update(campus=south)
        contact = self.add()
        for role in (StaffRole.ACADEMIC_HEAD, StaffRole.DOMESTIC_HEAD):
            user = self.staff(role.lower(), role)
            user.profile.campus = north
            user.profile.save(update_fields=["campus"])
            with self.subTest(role):
                client = self.signed_in(user)
                self.assertNotContains(client.get(FOLLOW_UPS), NOTES)
                self.assertEqual(self.record(client).status_code, 404)
                self.assertEqual(self.done(client, contact).status_code, 404)

    def test_django_admin_cannot_change_an_entry(self):
        model_admin = admin.site._registry[ParentConversation]
        for allowed in ("add", "change", "delete"):
            self.assertFalse(getattr(model_admin, f"has_{allowed}_permission")(None))


class ParentContactWorkTests(ParentContactFixture):
    def setUp(self):
        super().setUp()
        self.user = self.staff("admin", StaffRole.ADMIN)
        self.client = self.signed_in(self.user)

    def test_an_entry_keeps_who_wrote_it(self):
        self.assertContains(self.record(self.client), "The parent contact was saved.")
        contact = ParentConversation.objects.get()
        self.assertEqual(contact.recorded_by, self.user)
        self.assertEqual(contact.guardian, self.boarder.guardian)
        self.assertTrue(contact.academic_term.is_current)
        event = AuditEvent.objects.get(action="parent_contact")
        self.assertNotIn(NOTES, f"{event.summary}{event.metadata}{event.after}")

    def test_mistakes_keep_what_was_typed(self):
        yesterday = timezone.localdate() - timedelta(days=1)
        for changes, message in (
            ({"notes": ""}, "This field is required."),
            ({"outcome": "pending_action"}, "Choose when to follow this up."),
            ({"follow_up_date": yesterday}, "Choose today or a later date."),
        ):
            with self.subTest(message):
                page = self.record(self.client, summary="Typed words", **changes)
                self.assertContains(page, message)
                self.assertContains(page, "Typed words")
        self.assertFalse(ParentConversation.objects.exists())

    def test_another_familys_guardian_is_refused(self):
        page = self.record(self.client, guardian=self.outsider.guardian_id)
        self.assertEqual(page.status_code, 200)
        self.assertFalse(ParentConversation.objects.exists())

    def test_a_blocked_person_is_not_offered(self):
        second = Guardian.objects.create(
            full_name="Yaw Mensah", phone_number="+233200000888"
        )
        self.boarder.secondary_guardian = second
        self.boarder.save()
        block_contact(self.boarder, second.pk, actor=self.user, reason="Court order")
        self.assertTrue(any(entry.is_blocked for entry in contact_list(self.boarder)))
        self.record(self.client, guardian=second.pk)
        self.assertFalse(ParentConversation.objects.exists())

    def test_outside_a_term_the_page_says_why(self):
        contact = self.add()
        AcademicTerm.objects.update(is_current=False)
        page = self.client.get(self.record_url())
        self.assertContains(page, "only while a school term is active")
        self.assertContains(page, NOTES)
        self.assertEqual(self.record(self.client).status_code, 200)
        self.assertEqual(ParentConversation.objects.count(), 1)
        self.done(self.client, contact)
        contact.refresh_from_db()
        self.assertTrue(contact.follow_up_completed)

    def test_follow_ups_are_due_later_or_done(self):
        today = timezone.localdate()
        due = self.add(summary="Due one", follow_up_date=today)
        self.add(summary="Later one", follow_up_date=today + timedelta(days=1))
        self.add(summary="Unplanned one", follow_up_date=None)
        for show, words in (("due", "Due one"), ("later", "Later one")):
            page = self.client.get(FOLLOW_UPS, {"show": show})
            self.assertContains(page, words)
            self.assertEqual(page.context["follow_ups_page"].paginator.count, 1)
        self.done(self.client, due)
        self.done(self.client, due)
        self.assertEqual(AuditEvent.objects.filter(action="parent_contact").count(), 1)
        self.assertNotContains(self.client.get(FOLLOW_UPS), "Due one")
        self.assertContains(self.client.get(FOLLOW_UPS, {"show": "done"}), "Due one")

    def test_automatic_exeat_messages_are_kept_apart(self):
        exeat = self.make_exeat(self.user)
        self.assertIsNotNone(_conversation_for_exeat(exeat))
        page = self.client.get(self.record_url())
        self.assertEqual(page.context["parent_contacts_page"].paginator.count, 0)
        self.assertContains(page, "Automatic exeat messages (1)")

    def test_long_logs_are_paged(self):
        for number in range(12):
            self.add(summary=f"Entry {number}")
        page = self.client.get(self.record_url(), {"contacts_page": 2})
        self.assertEqual(len(page.context["parent_contacts_page"]), 2)


class BasicSchoolContactTests(ParentContactFixture):
    levels = ("PRIMARY", "JHS")

    def test_a_basic_school_keeps_the_log_too(self):
        for role in (StaffRole.ADMIN, StaffRole.ACADEMIC_HEAD):
            with self.subTest(role):
                client = self.signed_in(self.staff(role.lower(), role))
                self.assertContains(self.record(client), NOTES)
                self.assertNotContains(client.get(self.record_url()), "exeat")

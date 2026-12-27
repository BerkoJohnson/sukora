"""Tests for guardian contacts, collection permission and blocked people."""

import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import (
    auth,
    create_guardian,
    create_house,
    create_school,
    create_staff,
    create_student,
    login,
    token_from,
)
from core.models import (
    AcademicYear,
    AuditEvent,
    ClassGroup,
    Exeat,
    FormMasterAssignment,
    GateVisitorLog,
    Guardian,
    SMSConfiguration,
    SMSDelivery,
    StaffRole,
    Student,
    StudentContact,
)
from core.services.guardian_decisions import (
    LINK_LIVE,
    LINK_UNKNOWN,
    decision_link_status,
    issue_decision_link,
)
from core.services.sms import enqueue_exeat_event_sms
from core.services.student_contacts import (
    BLOCKED_NOTICE,
    BLOCKED_VISITOR_MESSAGE,
    add_contact,
    block_contact,
    block_new_person,
    blocked_match,
    confirm_phone,
    contact_history,
    contact_list,
    contacts_for,
    nobody_may_collect,
    remove_contact,
    unblock_contact,
    update_contact,
)

YES = StudentContact.Collection.YES
NO = StudentContact.Collection.NO
UNCONFIRMED = StudentContact.Collection.UNCONFIRMED
REASON = "Court order of 3 March"


class ContactsTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school = create_school()
        cls.house = create_house()
        cls.admin = create_staff("contacts-admin", first_name="Ama", last_name="Admin")
        cls.head = create_staff("contacts-head", role=StaffRole.DOMESTIC_HEAD)
        cls.main = create_guardian("Efua Mensah", "+233200000301")
        cls.second = create_guardian("Kojo Mensah", "+233200000302")
        cls.student = create_student(
            "SC-1", house=cls.house, guardian=cls.main, full_name="Yaw Mensah"
        )
        Student.objects.filter(pk=cls.student.pk).update(secondary_guardian=cls.second)
        cls.student.refresh_from_db()

    def add(self, name="Grace Boateng", phone="0200000303", **details):
        return add_contact(
            self.student,
            actor=self.admin,
            name=name,
            phone=phone,
            relationship=details.pop("relationship", "relative"),
            can_collect=details.pop("can_collect", YES),
            **details,
        )

    def block(self, guardian, **details):
        return block_contact(
            self.student, guardian.pk, actor=self.admin, reason=REASON, **details
        )

    def entry(self, guardian):
        return next(
            entry
            for entry in contact_list(self.student)
            if entry.guardian.pk == guardian.pk
        )


class ContactRuleTests(ContactsTestCase):
    def test_existing_guardians_show_as_not_confirmed_without_any_row(self):
        entries = contact_list(self.student)
        self.assertEqual(
            [(e.guardian.pk, e.role) for e in entries],
            [(self.main.pk, "Main guardian"), (self.second.pk, "Second guardian")],
        )
        self.assertTrue(all(e.can_collect == UNCONFIRMED for e in entries))
        self.assertTrue(nobody_may_collect(entries))
        self.assertFalse(StudentContact.objects.exists())

    def test_adding_a_contact_leaves_the_guardians_alone(self):
        row = self.add()
        self.student.refresh_from_db()
        self.assertEqual(row.guardian.phone_number, "+233200000303")
        self.assertEqual(self.student.guardian, self.main)
        self.assertEqual(self.student.secondary_guardian, self.second)
        self.assertFalse(nobody_may_collect(contact_list(self.student)))

    def test_a_person_is_listed_once(self):
        with self.assertRaises(ValidationError):
            self.add("Efua Mensah", "0200000301")

    def test_a_number_already_used_by_someone_else_is_refused(self):
        with self.assertRaises(ValidationError) as caught:
            self.add("Another Person", "0200000301")
        self.assertIn("phone_number", caught.exception.message_dict)

    def test_call_order_stays_complete_when_people_move(self):
        first, second = self.add(), self.add("Kwesi Driver", "0200000304")
        for guardian in (self.main, first.guardian, second.guardian):
            update_contact(
                self.student,
                guardian.pk,
                actor=self.admin,
                relationship="other",
                can_collect=NO,
                emergency_order=1,
            )

        def order():
            return [
                (e.emergency_order, e.guardian.pk)
                for e in contact_list(self.student)
                if e.emergency_order
            ]

        self.assertEqual(
            order(), [(1, second.guardian_id), (2, first.guardian_id), (3, self.main.pk)]
        )
        remove_contact(self.student, first.guardian_id, actor=self.admin)
        self.assertEqual(order(), [(1, second.guardian_id), (2, self.main.pk)])

    def test_a_changed_number_needs_checking_again(self):
        confirm_phone(self.student, self.main.pk, actor=self.admin)
        entry = self.entry(self.main)
        self.assertTrue(entry.phone_is_checked)
        self.assertEqual(entry.row.phone_checked_by_name, "Ama Admin")

        self.main.phone_number = "+233200000399"
        self.main.save()
        self.assertFalse(self.entry(self.main).phone_is_checked)

    def test_correcting_a_shared_contact_does_not_change_another_child(self):
        sibling = create_student(
            "SC-2", house=self.house, guardian=self.main, full_name="Esi Mensah"
        )
        row = self.add()
        add_contact(
            sibling,
            actor=self.admin,
            name="Grace Boateng",
            phone="0200000303",
            relationship="relative",
            can_collect=YES,
        )
        update_contact(
            self.student,
            row.guardian_id,
            actor=self.admin,
            relationship="relative",
            can_collect=YES,
            name="Grace Boateng",
            phone="0200000305",
        )
        numbers = {
            student.pk: [
                e.guardian.phone_number for e in contact_list(student) if e.is_extra
            ]
            for student in (self.student, sibling)
        }
        self.assertEqual(numbers[self.student.pk], ["+233200000305"])
        self.assertEqual(numbers[sibling.pk], ["+233200000303"])

    def test_guardians_cannot_be_removed_as_contacts(self):
        with self.assertRaises(ValidationError):
            remove_contact(self.student, self.main.pk, actor=self.admin)

    def test_every_change_is_kept_with_who_made_it(self):
        row = self.add()
        confirm_phone(self.student, row.guardian_id, actor=self.admin)
        update_contact(
            self.student,
            row.guardian_id,
            actor=self.admin,
            relationship="driver",
            can_collect=NO,
        )
        remove_contact(self.student, row.guardian_id, actor=self.admin)
        history = list(contact_history(self.student))
        self.assertEqual(
            [event.metadata["event"].removeprefix("student_contact_") for event in history],
            ["removed", "changed", "phone_checked", "added"],
        )
        self.assertEqual({event.actor for event in history}, {self.admin})
        self.assertEqual(history[1].before["can_collect"], YES)
        self.assertEqual(history[1].after["can_collect"], NO)

    def test_changes_saved_at_the_same_moment_keep_their_order(self):
        with patch("django.utils.timezone.now", return_value=timezone.now()):
            row = self.add()
            for _ in range(10):
                confirm_phone(self.student, row.guardian_id, actor=self.admin)
            remove_contact(self.student, row.guardian_id, actor=self.admin)
        history = list(contact_history(self.student))
        self.assertEqual(len({event.created_at for event in history}), 1)
        self.assertEqual(
            [event.metadata["event"].removeprefix("student_contact_") for event in history],
            ["removed", *["phone_checked"] * 10, "added"],
        )

    def test_a_whole_class_is_read_in_two_queries(self):
        students = [
            create_student(f"SC-P{n}", house=self.house, guardian=self.main)
            for n in range(3)
        ]
        with self.assertNumQueries(2):
            contacts_for(students)

    def test_a_past_student_cannot_be_changed(self):
        Student.objects.filter(pk=self.student.pk).update(
            status=Student.EnrollmentStatus.TRANSFERRED
        )
        with self.assertRaises(ValidationError):
            self.add()


class BlockingRuleTests(ContactsTestCase):
    def test_the_main_guardian_must_be_replaced_first(self):
        with self.assertRaises(ValidationError) as caught:
            self.block(self.main)
        self.assertIn("replacement", caught.exception.message_dict)

        self.block(self.main, replacement_id=self.second.pk)
        self.student.refresh_from_db()
        self.assertEqual(self.student.guardian, self.second)
        self.assertIsNone(self.student.secondary_guardian)
        self.assertTrue(self.entry(self.main).is_blocked)

    def test_another_contact_can_become_the_main_guardian(self):
        row = self.add()
        self.block(self.main, replacement_id=row.guardian_id)
        self.student.refresh_from_db()
        self.assertEqual(self.student.guardian, row.guardian)
        self.assertEqual(self.student.secondary_guardian, self.second)

    def test_blocking_takes_the_second_guardian_off_the_record(self):
        self.block(self.second)
        self.student.refresh_from_db()
        self.assertIsNone(self.student.secondary_guardian)
        entry = self.entry(self.second)
        self.assertEqual(entry.can_collect, NO)
        self.assertEqual(entry.collection_label, BLOCKED_NOTICE)

    def test_a_block_applies_to_one_child_only(self):
        sibling = create_student(
            "SC-3", house=self.house, guardian=self.second, full_name="Esi Mensah"
        )
        self.block(self.second)
        sibling.refresh_from_db()
        self.assertEqual(sibling.guardian, self.second)
        self.assertFalse(contact_list(sibling)[0].is_blocked)

    def test_a_person_is_recognised_by_name_or_by_number(self):
        self.block(self.second)
        for details in (
            {"name": "  kojo   MENSAH "},
            {"name": "Someone Else", "phones": ("0200000302",)},
            {"guardian_id": self.second.pk},
        ):
            with self.subTest(details):
                self.assertIsNotNone(blocked_match(self.student.pk, **details))
        self.assertIsNone(blocked_match(self.student.pk, name="Efua Mensah"))

    def test_a_blocked_person_cannot_be_added_back(self):
        self.block(self.second)
        for name, phone in (
            ("Kojo Mensah", "0200000302"),
            ("Kojo Mensah", "0200000388"),
        ):
            with self.subTest(phone), self.assertRaises(ValidationError):
                self.add(name, phone)

    def test_the_student_model_refuses_a_blocked_guardian(self):
        self.block(self.second)
        self.student.refresh_from_db()
        self.student.secondary_guardian = self.second
        with self.assertRaises(ValidationError):
            self.student.save()

    def test_a_guardian_cannot_be_given_a_blocked_number(self):
        self.block(self.second)
        self.main.alt_phone_number = "0200000302"
        with self.assertRaises(ValidationError):
            self.main.full_clean()

    def test_a_number_shared_with_a_remaining_guardian_stops_the_block(self):
        self.main.alt_phone_number = self.second.phone_number
        self.main.save()
        with self.assertRaises(ValidationError):
            self.block(self.second)
        self.student.refresh_from_db()
        self.assertEqual(self.student.secondary_guardian, self.second)

    def test_someone_not_listed_can_be_blocked(self):
        block_new_person(
            self.student,
            actor=self.admin,
            name="Unknown Uncle",
            phone="0200000366",
            reason=REASON,
        )
        self.assertIsNotNone(blocked_match(self.student.pk, name="Unknown Uncle"))

    def test_a_reason_is_always_needed(self):
        with self.assertRaises(ValidationError):
            block_contact(
                self.student, self.second.pk, actor=self.admin, reason="   "
            )
        with self.assertRaises(IntegrityError), transaction.atomic():
            StudentContact.objects.create(
                student=self.student,
                guardian=self.second,
                is_blocked=True,
                can_collect=NO,
            )

    def test_unblocking_does_not_restore_permission_or_position(self):
        self.block(self.second)
        unblock_contact(self.student, self.second.pk, actor=self.admin)
        self.student.refresh_from_db()
        entry = self.entry(self.second)
        self.assertIsNone(self.student.secondary_guardian)
        self.assertFalse(entry.is_blocked)
        self.assertEqual(entry.can_collect, UNCONFIRMED)
        self.assertEqual(
            contact_history(self.student).first().before["blocked_reason"], REASON
        )


class BlockedMessageTests(ContactsTestCase):
    def setUp(self):
        now = timezone.now()
        self.exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.WEEKEND,
            destination="Kumasi",
            reason="Family visit",
            expected_departure=now + timedelta(days=1),
            expected_return=now + timedelta(days=2),
            created_by=self.admin,
        )

    def queue(self, event=SMSDelivery.EventType.REQUESTED):
        with (
            patch.object(SMSConfiguration, "is_enabled", return_value=True),
            patch("core.services.sms.enqueue_sms_delivery_task"),
        ):
            return enqueue_exeat_event_sms(self.exeat, event)

    def test_no_new_message_about_the_child_goes_to_a_blocked_person(self):
        self.block(self.main, replacement_id=self.second.pk)
        self.exeat.refresh_from_db()
        phones = {
            delivery.phone_number
            for delivery in self.queue(SMSDelivery.EventType.APPROVED)
        }
        self.assertIn(self.second.phone_number, phones)
        self.assertNotIn(self.main.phone_number, phones)

    def test_waiting_messages_are_cancelled(self):
        self.queue()
        waiting = SMSDelivery.objects.filter(phone_number=self.main.phone_number)
        self.assertEqual(waiting.get().status, SMSDelivery.Status.QUEUED)
        self.block(self.main, replacement_id=self.second.pk)
        self.assertEqual(waiting.get().status, SMSDelivery.Status.FAILED)

    def test_an_open_exeat_link_is_cancelled(self):
        with patch.object(SMSConfiguration, "is_enabled", return_value=True):
            link = issue_decision_link(self.exeat, origin="https://school.example.com")
        self.assertEqual(decision_link_status(link.token), LINK_LIVE)
        result = self.block(self.main, replacement_id=self.second.pk)
        self.assertEqual(result["links_cancelled"], 1)
        self.assertEqual(decision_link_status(link.token), LINK_UNKNOWN)

    def test_a_link_sent_to_someone_else_stays_open(self):
        with patch.object(SMSConfiguration, "is_enabled", return_value=True):
            link = issue_decision_link(self.exeat, origin="https://school.example.com")
        self.block(self.second)
        self.assertEqual(decision_link_status(link.token), LINK_LIVE)


class StudentFormTests(ContactsTestCase):
    def form(self, **changes):
        from core.forms import StudentRegistrationForm

        self.student.refresh_from_db()
        data = {
            **StudentRegistrationForm(instance=self.student).initial,
            **changes,
        }
        return StudentRegistrationForm(
            data={k: v for k, v in data.items() if v is not None},
            instance=self.student,
            actor=self.admin,
        )

    def test_a_blocked_person_is_refused_on_the_student_form(self):
        self.block(self.second)
        for changes in (
            {"secondary_guardian_name": "Kojo Mensah", "secondary_guardian_phone": "0200000302"},
            {"secondary_guardian_name": "Kojo Mensah", "secondary_guardian_phone": "0200000377"},
            {
                "secondary_guardian_name": "Kojo Mensah",
                "secondary_guardian_phone": "0200000302",
                "existing_secondary_guardian_id": str(self.second.pk),
            },
        ):
            with self.subTest(changes):
                form = self.form(**changes)
                self.assertFalse(form.is_valid())
                self.assertIn("secondary_guardian_phone", form.errors)

    def test_other_changes_still_save_after_a_block(self):
        self.block(self.second)
        form = self.form(full_name="Yaw Kwame Mensah")
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().full_name, "Yaw Kwame Mensah")

    def test_a_blocked_number_is_refused_as_an_alternative(self):
        self.block(self.second)
        form = self.form(guardian_alt_phone="0200000302")
        self.assertFalse(form.is_valid())
        self.assertIn("guardian_phone", form.errors)

    def test_details_follow_a_guardian_to_a_new_number(self):
        update_contact(
            self.student,
            self.main.pk,
            actor=self.admin,
            relationship="parent",
            can_collect=YES,
        )
        confirm_phone(self.student, self.main.pk, actor=self.admin)
        form = self.form(guardian_phone="0200000355")
        self.assertTrue(form.is_valid(), form.errors)
        self.student = form.save()
        entries = contact_list(self.student)
        self.assertEqual(len(entries), 2)
        entry = self.entry(self.student.guardian)
        self.assertEqual(entry.guardian.phone_number, "+233200000355")
        self.assertEqual(entry.can_collect, YES)
        self.assertFalse(entry.phone_is_checked)

    def test_a_replaced_guardian_must_be_confirmed_again(self):
        update_contact(
            self.student,
            self.main.pk,
            actor=self.admin,
            relationship="parent",
            can_collect=YES,
        )
        form = self.form(guardian_name="Adwoa Owusu", guardian_phone="0200000356")
        self.assertTrue(form.is_valid(), form.errors)
        self.student = form.save()
        entry = self.entry(self.main)
        self.assertTrue(entry.is_extra)
        self.assertEqual(entry.can_collect, UNCONFIRMED)


class ContactPageTests(ContactsTestCase):
    def setUp(self):
        self.url = reverse("core:student_contacts", args=[self.student.pk])
        self.client.force_login(self.admin)

    def post(self, action, guardian=None, **data):
        return self.client.post(
            self.url,
            {
                "action": action,
                "guardian": str(guardian.pk) if guardian else "",
                **data,
            },
            follow=True,
        )

    def test_the_whole_cycle_on_the_page(self):
        self.assertContains(self.client.get(self.url), "Nobody is confirmed")
        response = self.post(
            "add",
            full_name="Grace Boateng",
            phone_number="0200000303",
            relationship="relative",
            can_collect="yes",
            emergency_order="1",
        )
        self.assertContains(response, "Grace Boateng was added.")
        self.assertNotContains(response, "Nobody is confirmed")
        grace = Guardian.objects.get(full_name="Grace Boateng")
        self.assertContains(self.post("confirm_phone", grace), "by Ama Admin")
        response = self.post("block", grace, reason=REASON)
        self.assertContains(response, "Grace Boateng is blocked for this child.")
        self.assertContains(response, REASON)
        self.assertContains(self.post("unblock", grace), "no longer blocked")
        self.assertContains(self.post("remove", grace), "Contact removed.")

    def test_mistakes_stay_beside_the_form(self):
        response = self.post(
            "add",
            full_name="Grace Boateng",
            phone_number="12",
            relationship="relative",
            can_collect="yes",
        )
        self.assertContains(response, "Enter a valid phone number")
        self.assertContains(response, 'value="Grace Boateng"')
        response = self.post("block", self.main, reason=REASON)
        self.assertContains(response, "This field is required.")
        self.assertFalse(StudentContact.objects.exists())

    def test_other_editors_cannot_block_or_read_the_reason(self):
        self.block(self.second)
        self.client.force_login(self.head)
        response = self.client.get(self.url)
        self.assertContains(response, BLOCKED_NOTICE)
        self.assertNotContains(response, REASON)
        self.assertNotContains(response, "Block this person")
        for action, guardian in (("block", self.main), ("unblock", self.second)):
            with self.subTest(action):
                response = self.client.post(
                    self.url,
                    {"action": action, "guardian": str(guardian.pk), "reason": "x"},
                )
                self.assertEqual(response.status_code, 403)
        self.assertTrue(self.entry(self.second).is_blocked)

    def test_only_student_record_editors_open_the_page(self):
        for role in (StaffRole.TEACHER, StaffRole.GATE_OFFICER, StaffRole.HOUSEMASTER):
            with self.subTest(role):
                self.client.force_login(create_staff(f"no-{role}"[:30], role=role))
                self.assertIn(self.client.get(self.url).status_code, (302, 403))

    def test_the_student_record_shows_who_may_collect(self):
        self.add()
        self.block(self.second)
        record = reverse("core:student_record", args=[self.student.pk])
        response = self.client.get(record)
        self.assertContains(response, "May collect")
        self.assertContains(response, BLOCKED_NOTICE)
        self.assertNotContains(response, REASON)

    def test_the_admin_site_hides_the_reason(self):
        self.block(self.second)
        root = get_user_model().objects.create_superuser("contacts-root", password="x")
        self.client.force_login(root)
        row = StudentContact.objects.get(is_blocked=True)
        response = self.client.get(
            reverse("admin:core_studentcontact_change", args=[row.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, REASON)


class ClassTeacherTests(ContactsTestCase):
    def setUp(self):
        self.teacher = create_staff("contacts-teacher", role=StaffRole.FORM_MASTER)
        self.class_group = ClassGroup.objects.create(
            name="1A1", school_level="SHS", grade_number=1,
            programme=self.student.programme,
        )
        FormMasterAssignment.objects.create(
            academic_year=AcademicYear.objects.get(is_current=True),
            class_group=self.class_group,
            teacher=self.teacher.profile,
        )
        Student.objects.filter(pk=self.student.pk).update(
            class_group=self.class_group
        )
        self.other = create_student(
            "SC-9", house=self.house, guardian=self.main, full_name="Other Class"
        )
        self.client.force_login(self.teacher)

    def test_a_class_teacher_sees_their_class_without_numbers_or_reasons(self):
        self.block(self.second)
        response = self.client.get(reverse("core:form_master_dashboard"))
        self.assertContains(response, "Efua Mensah")
        self.assertContains(response, BLOCKED_NOTICE)
        self.assertContains(response, "1 student has nobody confirmed")
        self.assertNotContains(response, self.main.phone_number)
        self.assertNotContains(response, REASON)
        self.assertNotContains(response, "Other Class")

        self.add()
        response = self.client.get(reverse("core:form_master_dashboard"))
        self.assertContains(response, "(Relative)")
        self.assertNotContains(response, "nobody confirmed")


class GateContactTests(ContactsTestCase):
    def setUp(self):
        self.gate = create_staff("contacts-gate", role=StaffRole.GATE_OFFICER)
        self.client.force_login(self.gate)
        self.url = reverse("core:gate_visitors")

    def visit(self, **changes):
        return self.client.post(
            self.url,
            {
                "visitor_name": "Kojo Mensah",
                "visitor_phone": "0200000302",
                "purpose": "Visit",
                "relationship": "Parent/Guardian",
                "student_id": str(self.student.pk),
                **changes,
            },
        )

    def test_the_gate_search_shows_collection_without_extra_numbers(self):
        self.add()
        self.block(self.second)
        for headers in ({}, {"HX-Request": "true"}):
            with self.subTest(headers):
                response = self.client.get(
                    reverse("core:gate_find_student"), {"q": "Yaw"}, headers=headers
                )
                self.assertContains(response, "Grace Boateng")
                self.assertContains(response, "May collect")
                self.assertContains(response, BLOCKED_NOTICE)
                self.assertNotContains(response, "+233200000303")
                self.assertNotContains(response, REASON)
                page = response.content.decode()
                self.assertLess(
                    page.index(BLOCKED_NOTICE), page.index("Housemaster / Mistress")
                )

    def test_a_blocked_visitor_is_stopped_until_the_office_approves(self):
        self.block(self.second)
        response = self.visit()
        self.assertContains(response, BLOCKED_VISITOR_MESSAGE)
        self.assertNotContains(response, REASON)
        self.assertFalse(GateVisitorLog.objects.exists())

        self.visit(office_approved="yes")
        self.assertEqual(GateVisitorLog.objects.get().visitor_name, "Kojo Mensah")
        event = AuditEvent.objects.get(
            metadata__event="student_contact_visit_approved"
        )
        self.assertEqual(event.actor, self.gate)

    def test_the_mobile_app_stops_a_blocked_visitor(self):
        self.block(self.second)
        response = self.client.post(
            "/api/v1/gate/visitors/",
            data=json.dumps(
                {
                    "visitor_name": "Kojo Mensah",
                    "visitor_phone": "0200000302",
                    "purpose": "Visit",
                    "student_id": str(self.student.pk),
                }
            ),
            content_type="application/json",
            **auth(token_from(login(self.client, "contacts-gate"))),
            HTTP_IDEMPOTENCY_KEY="blocked-visit-1",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn(BLOCKED_VISITOR_MESSAGE, response.content.decode())
        self.assertFalse(GateVisitorLog.objects.exists())

    def test_other_visitors_are_not_affected(self):
        self.block(self.second)
        self.visit(visitor_name="Efua Mensah", visitor_phone="0200000301")
        self.visit(student_id="")
        self.assertEqual(GateVisitorLog.objects.count(), 2)

    def test_the_visitor_record_itself_refuses_a_blocked_person(self):
        self.block(self.second)
        with self.assertRaises(ValidationError):
            GateVisitorLog.objects.create(
                student=self.student,
                visitor_name="Someone",
                visitor_phone="0200000302",
                purpose="Visit",
            )

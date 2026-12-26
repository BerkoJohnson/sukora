"""Forms keep what staff typed, and pages say what is really happening."""

from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Campus,
    DisputeCase,
    DormitoryRoom,
    Exeat,
    GateScanLog,
    House,
    RollCallAbsenceFollowUp,
    RollCallEntry,
    RollCallSession,
    StaffRole,
    Student,
    UserProfile,
    get_user_profile,
)
from core.services.disputes import open_dispute
from core.services.roll_call import (
    complete_roll_call_session,
    create_roll_call_session,
    resolve_absence_follow_up,
    update_entry_status,
)
from core.services.roll_call_corrections import request_roll_call_correction
from core.test_audit_batch1 import _create_school_fixtures

User = get_user_model()
DIALOG = {"HTTP_X_DIALOG_FORM": "1"}


def make_admin():
    admin = User.objects.create_superuser("small-faults-admin", password="password123")
    UserProfile.objects.filter(user=admin).update(role=StaffRole.ADMIN)
    return admin


def make_staff(username, role):
    user = User.objects.create_user(username, password="password123", is_staff=True)
    UserProfile.objects.filter(user=user).update(role=role)
    return user


class SettingsPopUpTests(TestCase):
    def setUp(self):
        self.f = _create_school_fixtures()
        self.client.force_login(make_admin())

    def save(self, name, data, *args, dialog=True):
        return self.client.post(
            reverse(f"core:{name}", args=args), data, **(DIALOG if dialog else {})
        )

    def check_refused(self, response, reason):
        self.assertEqual(response.status_code, 422)
        self.assertIn(reason, " ".join(response.json()["errors"]))
        # Shown in the pop-up, so it must not appear again on the next page.
        self.assertEqual(list(get_messages(response.wsgi_request)), [])

    def test_a_mistake_is_answered_without_leaving_the_pop_up(self):
        response = self.save("configuration_entity_create", {"name": ""}, "house")
        self.check_refused(response, "Name: ")

    def test_every_settings_pop_up_answers_the_same_way(self):
        for name, args, data in (
            ("configuration_entity_create", ["staff"], {"role": "TEACHER"}),
            ("configuration_entity_create", ["gate_assignment"], {}),
            (
                "configuration_rooms_bulk_create",
                [],
                {"dormitory": self.f.dormitory.pk, "capacity": "x"},
            ),
            ("operational_settings", [], {"sent": "1"}),
            ("school_identity_settings", [], {"sent": "1"}),
            ("dormitory_capacity_exceptions", [], {"sent": "1"}),
        ):
            with self.subTest(name=name, args=args):
                response = self.save(name, data, *args)
                self.assertEqual(response.status_code, 422)
                errors = response.json()["errors"]
                self.assertTrue(errors)
                self.assertEqual(len(errors), len(set(errors)))
                self.assertNotIn("  All  ", " ".join(errors))

    def test_a_new_account_without_a_password_keeps_the_pop_up_open(self):
        response = self.save(
            "configuration_entity_create",
            self.new_teacher(password=""),
            "staff",
        )
        self.assertEqual(response.status_code, 422)
        self.assertFalse(User.objects.filter(username="new-teacher").exists())

    def new_teacher(self, **changes):
        return {
            "username": "new-teacher",
            "first_name": "Ama",
            "last_name": "Boateng",
            "password": "made-up-pass-83x",
            "role": "TEACHER",
            "is_active": "on",
            **changes,
        }

    def test_a_login_name_already_in_use_is_explained(self):
        data = self.new_teacher(username=self.f.hm_user.username)
        response = self.save("configuration_entity_create", data, "staff")
        self.check_refused(response, "login name already exists")

        response = self.save(
            "configuration_entity_update", data, "staff", self.f.gate_user.pk
        )
        self.check_refused(response, "login name already exists")

    def test_a_refused_account_can_be_corrected_and_sent_again(self):
        with patch(
            "core.services.staff_account.sync_staff_account_lifecycle",
            side_effect=ValidationError("Choose another house."),
        ):
            response = self.save(
                "configuration_entity_create", self.new_teacher(), "staff"
            )
        self.check_refused(response, "Choose another house.")
        self.assertFalse(User.objects.filter(username="new-teacher").exists())

        response = self.save("configuration_entity_create", self.new_teacher(), "staff")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(User.objects.filter(username="new-teacher").exists())

    def test_a_good_save_says_where_to_go_and_keeps_its_message(self):
        response = self.save(
            "configuration_entity_create",
            {
                "name": "North Campus",
                "code": "NC",
                "is_active": "on",
                "configuration_tab": "structure",
            },
            "campus",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(Campus.objects.filter(name="North Campus").exists())
        target = response.json()["redirect"]
        self.assertIn("configuration_tab=structure", target)
        self.assertContains(self.client.get(target), "Campus saved.")

    def test_without_javascript_the_page_still_redirects(self):
        response = self.save(
            "configuration_entity_create", {"name": ""}, "house", dialog=False
        )
        self.assertRedirects(response, reverse("core:configuration"))
        self.assertFalse(House.objects.filter(name="").exists())

    def test_each_settings_form_opts_in_but_removing_does_not(self):
        page = self.client.get(reverse("core:configuration")).content.decode()
        forms = [part.split(">", 1)[0] for part in page.split("<form ")[1:]]
        for path in (
            "/configuration/save/staff/",
            "/configuration/save/house/",
            reverse("core:configuration_rooms_bulk_create"),
            reverse("core:operational_settings"),
            reverse("core:dormitory_capacity_exceptions"),
            reverse("core:school_identity_settings"),
        ):
            with self.subTest(path=path):
                form = next(tag for tag in forms if f'action="{path}"' in tag)
                self.assertIn("data-dialog-form", form)
        remove = next(tag for tag in forms if 'id="config-delete-form"' in tag)
        self.assertNotIn("data-dialog-form", remove)
        self.assertIn("js/config_dialog_forms.js", page)


class StaffListTests(TestCase):
    def setUp(self):
        self.f = _create_school_fixtures()
        self.client.force_login(make_admin())

    def test_only_staff_who_need_a_dormitory_are_told_they_have_none(self):
        make_staff("needs-one", StaffRole.HOUSE_TUTOR)
        make_staff("bursar", StaffRole.BURSAR)
        make_staff("teacher", StaffRole.TEACHER)
        gate = get_user_profile(make_staff("gate-with-dorm", StaffRole.GATE_OFFICER))
        gate.roll_call_dormitories.add(self.f.dormitory)
        get_user_profile(self.f.hm_user).roll_call_dormitories.add(self.f.dormitory)

        page = self.client.get(reverse("core:configuration")).content.decode()

        self.assertEqual(page.count("No dormitory assigned"), 1)
        people = page[page.index('id="configuration-panel-people"'):]
        rows = {
            name: people[people.index(f"@{name}<"):].split("send-password-reset")[0]
            for name in ("needs-one", "bursar", "teacher", "gate-with-dorm")
        }
        self.assertIn("No dormitory assigned", rows["needs-one"])
        self.assertIn("Batch One Block", rows["gate-with-dorm"])


class RegistrationRoomTests(TestCase):
    def setUp(self):
        self.f = _create_school_fixtures()
        self.client.force_login(make_admin())

    def rooms(self):
        return self.client.get(
            reverse("core:student_registration_options"),
            {
                "type": "rooms",
                "house_id": self.f.house.pk,
                "dormitory_id": self.f.dormitory.pk,
                "gender": Student.Gender.MALE,
            },
        ).json()

    def test_a_dormitory_with_no_rooms_does_not_need_one(self):
        self.assertEqual(self.rooms(), {"results": [], "needs_room": False})

    def test_a_dormitory_whose_rooms_are_full_still_needs_one(self):
        room = DormitoryRoom.objects.create(
            dormitory=self.f.dormitory, name="Room 1", capacity=1
        )
        self.assertEqual(len(self.rooms()["results"]), 1)
        self.f.boarder_one.room = room
        self.f.boarder_one.save()
        self.assertEqual(self.rooms(), {"results": [], "needs_room": True})


class WordingTests(TestCase):
    def setUp(self):
        self.f = _create_school_fixtures()
        self.admin = make_admin()

    def make_request(self, student, minutes):
        now = timezone.now()
        return Exeat.objects.create(
            student=student,
            academic_term=self.f.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timezone.timedelta(minutes=minutes),
            expected_return=now + timezone.timedelta(minutes=minutes + 600),
            destination="Town",
            reason="Family visit",
            status=Exeat.Status.PENDING,
        )

    def test_approvals_say_how_close_the_departure_is(self):
        self.client.force_login(self.admin)
        exeat = self.make_request(self.f.boarder_one, 60)
        url = reverse("core:exeat_approvals")

        page = self.client.get(url)
        self.assertContains(page, "Leaving soon")
        self.assertNotContains(page, "High Risk")

        now = timezone.now()
        Exeat.objects.filter(pk=exeat.pk).update(
            expected_departure=now - timezone.timedelta(minutes=5)
        )
        page = self.client.get(url)
        self.assertContains(page, "Departure time passed")
        self.assertNotContains(page, "Leaving soon")

        Exeat.objects.filter(pk=exeat.pk).update(
            expected_departure=now + timezone.timedelta(hours=5)
        )
        page = self.client.get(url)
        self.assertNotContains(page, "Departure time passed")
        self.assertNotContains(page, "Leaving soon")

    def test_gate_list_shows_where_the_student_was_when_scanned(self):
        for result, words in (
            (GateScanLog.ScanResult.APPROVED_AWAITING_EXIT, "Cleared to leave"),
            (GateScanLog.ScanResult.CURRENTLY_OUT, "Was out"),
            (GateScanLog.ScanResult.RETURNED, "Already returned"),
        ):
            GateScanLog.objects.create(
                officer=self.f.gate_user,
                student=self.f.boarder_one,
                raw_query="BATCH1-001",
                scan_result=result,
            )
            self.client.force_login(self.f.gate_user)
            page = self.client.get(reverse("core:gate_security"))
            with self.subTest(result=result):
                self.assertContains(page, words)
        self.assertContains(page, "when scanned")
        for old in ("Departed / Ready", "Returned / Out"):
            self.assertNotContains(page, old)

    def test_conduct_page_highlights_the_period_it_is_showing(self):
        self.client.force_login(self.admin)
        page = self.client.get("/conduct/")
        self.assertContains(page, "activePeriod: 'all'")
        self.assertContains(page, '<option value="all" selected>')
        self.assertNotContains(page, '<option value="current" selected>')

        page = self.client.get("/conduct/?period=current")
        self.assertContains(page, "activePeriod: 'current'")
        self.assertContains(page, '<option value="current" selected>')

    def finished_roll_call_with_an_absence(self):
        session = create_roll_call_session(
            house=self.f.house,
            conducted_by=self.f.housemaster,
            created_by=self.f.hm_user,
            dormitory=self.f.dormitory,
        )
        entry = session.entries.get(student=self.f.boarder_one)
        other = session.entries.get(student=self.f.boarder_two)
        update_entry_status(
            entry, RollCallEntry.Status.ABSENT, updated_by=self.f.hm_user
        )
        update_entry_status(
            other, RollCallEntry.Status.PRESENT, updated_by=self.f.hm_user
        )
        complete_roll_call_session(session)
        self.client.force_login(self.admin)
        return session, entry

    def test_absent_asks_for_review_only_until_it_is_reviewed(self):
        session, entry = self.finished_roll_call_with_an_absence()
        dispute = self.dispute(entry)
        pages = [
            f"{reverse('core:roll_call_sessions')}?session_id={session.pk}",
            reverse("core:student_record", args=[self.f.boarder_one.pk]),
            reverse("core:roll_call_correction_request", args=[entry.pk]),
            reverse("core:dispute_detail", args=[dispute.pk]),
            f"{reverse('core:dispute_roll_call_entries')}?student={entry.student_id}",
        ]
        for url in pages:
            with self.subTest(url=url, reviewed=False):
                self.assertContains(self.client.get(url), "Absent - review required")

        record = resolve_absence_follow_up(
            entry.absence_follow_ups.get(),
            RollCallAbsenceFollowUp.Status.CONFIRMED,
            self.f.hm_user,
            "Nobody has seen the student.",
        )
        drawer = self.client.get(
            reverse("core:incident_detail", args=[record.pk]), HTTP_HX_REQUEST="true"
        )
        self.assertContains(drawer, "Entry status")
        self.assertNotContains(drawer, "review required")
        for url in pages:
            with self.subTest(url=url, reviewed=True):
                page = self.client.get(url)
                self.assertContains(page, "Absent")
                self.assertNotContains(page, "review required")

    def dispute(self, entry):
        return open_dispute(
            student=entry.student,
            category=DisputeCase.Category.ATTENDANCE,
            details="The student says they were present.",
            actor=self.admin,
            roll_call_entry=entry,
        )

    def test_disputes_and_corrections_show_the_roll_call_date(self):
        session, entry = self.finished_roll_call_with_an_absence()
        RollCallSession.objects.filter(pk=session.pk).update(date=date(2026, 3, 9))
        correction = request_roll_call_correction(
            entry,
            requested_status=RollCallEntry.Status.PRESENT,
            reason="Marked by mistake.",
            evidence="Seen in the dining hall.",
            actor=self.f.hm_user,
        )
        for url in (
            reverse("core:dispute_detail", args=[self.dispute(entry).pk]),
            reverse("core:roll_call_corrections"),
            reverse("core:roll_call_correction_request", args=[entry.pk]),
            reverse("core:roll_call_correction_review", args=[correction.pk]),
        ):
            with self.subTest(url=url):
                self.assertContains(self.client.get(url), "09 Mar 2026")

    def test_listing_roll_calls_for_a_dispute_stays_quick(self):
        _session, entry = self.finished_roll_call_with_an_absence()
        url = f"{reverse('core:dispute_roll_call_entries')}?student={entry.student_id}"

        def lookups():
            with CaptureQueriesContext(connection) as queries:
                self.assertEqual(self.client.get(url).status_code, 200)
            return len(queries)

        lookups()
        before = lookups()
        for day in range(1, 6):
            earlier = RollCallSession.objects.create(
                house=self.f.house,
                dormitory=self.f.dormitory,
                conducted_by=self.f.housemaster,
                date=date(2026, 3, day),
            )
            RollCallEntry.objects.create(
                session=earlier,
                student=entry.student,
                status=RollCallEntry.Status.ABSENT,
            )
        self.assertEqual(lookups(), before)

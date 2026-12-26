"""Each portal offers only what the person can do there, and stays quick."""

import re
from datetime import timedelta

from django.contrib.messages import get_messages
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import (
    SCHOOL_LEVELS_CACHE_KEY,
    Dormitory,
    DormitoryRoom,
    Exeat,
    ExeatCategory,
    FormMasterAssignment,
    StaffRole,
    Student,
    TeacherClassification,
)
from core.services.staff_account import sync_staff_account_lifecycle
from core.test_role_flows import RoleFlowFixture


class ExtraPlacesTests(RoleFlowFixture):
    BUTTON = 'data-modal-open="config-capacity-modal"'

    def page(self, client):
        return client.get(reverse("core:configuration"))

    def test_only_people_who_can_approve_extra_places_see_the_button(self):
        admin = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        self.assertContains(self.page(admin), self.BUTTON)
        head = self.signed_in(self.staff("head", StaffRole.HEADMASTER))
        self.assertContains(self.page(head), self.BUTTON)
        self.assertNotContains(self.page(admin), self.BUTTON)


class BulkRoomTests(RoleFlowFixture):
    def test_a_missing_dormitory_is_explained(self):
        client = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        for value in ("", "abc", None):
            with self.subTest(value=value):
                data = {"room_names": "Room 1", "capacity": 4}
                if value is not None:
                    data["dormitory"] = value
                response = client.post(
                    reverse("core:configuration_rooms_bulk_create"), data
                )
                self.assertEqual(response.status_code, 302)
                self.assertIn(
                    "Choose a dormitory for the new rooms.",
                    [str(message) for message in get_messages(response.wsgi_request)],
                )
        self.assertFalse(DormitoryRoom.objects.filter(name="Room 1").exists())

    def test_rooms_are_still_created(self):
        client = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        client.post(
            reverse("core:configuration_rooms_bulk_create"),
            {"dormitory": self.dormitory.pk, "room_names": "A\nB", "capacity": 4},
        )
        self.assertEqual(self.dormitory.rooms.count(), 2)


class TeacherWhoStoppedTeachingTests(RoleFlowFixture):
    def setUp(self):
        super().setUp()
        self.teacher = self.staff(
            "leaver", StaffRole.TEACHER, teaches=True, first_name="Esi", last_name="Moved"
        )
        self.admin = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        self.address = reverse(
            "core:teacher_timetable", args=[self.teacher.profile.pk]
        )

    def page(self):
        return self.admin.get(reverse("core:timetable_dashboard"))

    def assertNeedsTeacher(self):
        response = self.page()
        self.assertContains(response, "Needs a new teacher (1)")
        self.assertContains(response, "(Esi Moved)")
        self.assertNotContains(response, self.address)

    def test_a_current_teacher_has_a_working_timetable_link(self):
        response = self.page()
        self.assertContains(response, self.address)
        self.assertNotContains(response, "Needs a new teacher")
        self.assertEqual(self.admin.get(self.address).status_code, 200)

    def test_subjects_of_a_teacher_with_a_new_job_need_a_teacher(self):
        sync_staff_account_lifecycle(
            self.teacher, self.teacher.profile, role=StaffRole.GATE_OFFICER
        )
        self.assertNeedsTeacher()

    def test_subjects_of_a_teacher_who_left_need_a_teacher(self):
        self.teacher.is_active = False
        self.teacher.save(update_fields=["is_active"])
        self.assertNeedsTeacher()

    def test_the_notice_goes_once_someone_else_has_the_subject(self):
        sync_staff_account_lifecycle(
            self.teacher, self.teacher.profile, role=StaffRole.GATE_OFFICER
        )
        TeacherClassification.objects.update(
            teacher=self.staff("new", StaffRole.TEACHER).profile
        )
        self.assertNotContains(self.page(), "Needs a new teacher")


class ExeatButtonTests(RoleFlowFixture):
    """A person with two jobs is offered only the buttons that open where they are."""

    ROUTES = {
        "reschedule": "core:exeat_reschedule",
        "override": "core:exeat_override",
        "guardian": "core:exeat_record_guardian_decision",
    }

    def offered(self, client, exeat):
        response = client.get(reverse("core:exeat_detail", args=[exeat.pk]))
        self.assertEqual(response.status_code, 200)
        page = response.content.decode()
        found = {
            name
            for name, route in self.ROUTES.items()
            if reverse(route, args=[exeat.pk]) in page
        }
        if reverse("core:exeat_action", args=[exeat.pk, "approve"]) in page:
            found.add("approve")
        for name in found & {"reschedule", "override"}:
            address = reverse(self.ROUTES[name], args=[exeat.pk])
            self.assertEqual(client.get(address).status_code, 200, name)
        return found

    def exeat(self, exeat_type=Exeat.ExeatType.TOWN):
        # A pass this teacher signs off, so it also shows in the teaching view.
        exeat = self.make_exeat(self.staff("requester", StaffRole.TEACHER))
        Exeat.objects.filter(pk=exeat.pk).update(exeat_type=exeat_type)
        exeat.refresh_from_db()
        return exeat

    def test_housemaster_who_teaches(self):
        user = self.staff(
            "both", StaffRole.HOUSEMASTER, house=self.house, teaches=True
        )
        exeat = self.exeat()
        self.assertEqual(self.offered(self.signed_in(user, "teaching"), exeat), {"approve"})
        self.assertEqual(
            self.offered(self.signed_in(user, "boarding"), exeat),
            {"approve", "reschedule", "guardian"},
        )

    def test_housemaster_who_is_also_a_form_master(self):
        user = self.staff(
            "both", StaffRole.HOUSEMASTER, house=self.house, teaches=True
        )
        FormMasterAssignment.objects.create(
            academic_year=self.year,
            class_group=self.class_group,
            teacher=user.profile,
        )
        exeat = self.exeat()
        self.assertEqual(self.offered(self.signed_in(user, "form_master"), exeat), set())
        self.assertIn("approve", self.offered(self.signed_in(user, "boarding"), exeat))

    def test_senior_housemaster_who_teaches_and_an_emergency(self):
        user = self.staff(
            "senior", StaffRole.SENIOR_HOUSEMASTER, senior=True, teaches=True
        )
        exeat = self.exeat(Exeat.ExeatType.EMERGENCY)
        self.assertNotIn(
            "override", self.offered(self.signed_in(user, "teaching"), exeat)
        )
        self.assertIn(
            "override", self.offered(self.signed_in(user, "boarding"), exeat)
        )

    def test_people_with_one_job_keep_their_buttons(self):
        exeat = self.exeat()
        for user in (
            self.staff("admin", StaffRole.ADMIN),
            self.staff("domestic", StaffRole.DOMESTIC_HEAD),
            self.staff("house", StaffRole.HOUSEMASTER, house=self.house),
        ):
            with self.subTest(user.username):
                self.assertLessEqual(
                    {"approve", "reschedule", "guardian"},
                    self.offered(self.signed_in(user), exeat),
                )


class CurriculumFormTests(RoleFlowFixture):
    def test_every_box_has_its_own_id(self):
        client = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        page = client.get(reverse("core:timetable_curriculum")).content.decode()
        ids = re.findall(r'\sid="([^"]+)"', page)
        self.assertEqual({name for name in ids if ids.count(name) > 1}, set())
        labels = set(re.findall(r'<label for="(id_[^"]+)"', page))
        self.assertTrue(labels)
        self.assertLessEqual(labels, set(ids))


class PageCostTests(RoleFlowFixture):
    """More records on a page must not mean many more database lookups."""

    def setUp(self):
        super().setUp()
        Dormitory.objects.update(capacity=100)
        self.dormitory.refresh_from_db()
        self.teacher = self.staff("teacher", StaffRole.TEACHER, teaches=True)
        self.category = ExeatCategory.objects.filter(code="town").first()

    def add_students(self, numbers):
        for number in numbers:
            student = self.student(
                f"Q{number}", f"Student {number}", Student.ResidencyStatus.BOARDING
            )
            exeat = self.make_exeat(self.teacher, student)
            Exeat.objects.filter(pk=exeat.pk).update(category=self.category)

    def lookups(self, user, address):
        client = self.signed_in(user)
        client.get(address)
        # The cache fills after a commit, which never happens inside a test.
        cache.set(SCHOOL_LEVELS_CACHE_KEY, list(self.levels))
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(client.get(address).status_code, 200)
        return len(queries)

    def growth(self, user, address):
        self.add_students(range(2))
        before = self.lookups(user, address)
        self.add_students(range(2, 22))
        return self.lookups(user, address) - before

    def test_student_list(self):
        user = self.staff("admin", StaffRole.ADMIN)
        self.assertLessEqual(self.growth(user, reverse("core:student_registry")), 3)

    def test_lesson_attendance(self):
        lesson = TeacherClassification.objects.get(teacher=self.teacher.profile)
        address = reverse(
            "core:lesson_attendance", args=[lesson.class_group_id, lesson.subject_id]
        )
        self.assertLessEqual(self.growth(self.teacher, address), 3)

    def test_exeat_approvals(self):
        user = self.staff("house", StaffRole.HOUSEMASTER, house=self.house)
        self.assertLessEqual(self.growth(user, reverse("core:exeat_approvals")), 3)


class ExeatListButtonTests(RoleFlowFixture):
    """The exeat list, dashboard and approvals page offer only what will open."""

    def list_page(self, client):
        response = client.get(reverse("core:exeat_list"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def address(self, name, exeat, *args):
        return reverse(f"core:{name}", args=[exeat.pk, *args])

    def exeat(self, **changes):
        exeat = self.make_exeat(self.staff("requester", StaffRole.TEACHER))
        Exeat.objects.filter(pk=exeat.pk).update(**changes)
        exeat.refresh_from_db()
        return exeat

    def missed_departure(self, exeat_type):
        now = timezone.now()
        return self.exeat(
            exeat_type=exeat_type,
            status=Exeat.Status.APPROVED,
            expected_departure=now - timedelta(hours=1),
            expected_return=now + timedelta(hours=4),
        )

    def test_emergency_override_shows_only_where_it_opens(self):
        user = self.staff(
            "senior", StaffRole.SENIOR_HOUSEMASTER, senior=True, teaches=True
        )
        exeat = self.exeat(exeat_type=Exeat.ExeatType.EMERGENCY)
        override = self.address("exeat_override", exeat)
        self.assertFalse(override in self.list_page(self.signed_in(user, "teaching")))
        boarding = self.signed_in(user, "boarding")
        self.assertTrue(override in self.list_page(boarding))
        self.assertTrue(
            override in boarding.get(reverse("core:dashboard")).content.decode()
        )
        self.assertEqual(boarding.get(override).status_code, 200)

    def test_form_master_view_offers_no_decisions(self):
        user = self.staff("both", StaffRole.HOUSEMASTER, house=self.house, teaches=True)
        FormMasterAssignment.objects.create(
            academic_year=self.year,
            class_group=self.class_group,
            teacher=user.profile,
        )
        exeat = self.exeat()
        approve = self.address("exeat_action", exeat, "approve")
        self.assertFalse(approve in self.list_page(self.signed_in(user, "form_master")))
        self.assertTrue(approve in self.list_page(self.signed_in(user, "boarding")))

    def test_people_with_one_job_can_still_reconcile(self):
        exeat = self.missed_departure(Exeat.ExeatType.MEDICAL)
        link = self.address("exeat_reconcile", exeat)
        for user in (
            self.staff("nurse", StaffRole.MEDICAL),
            self.staff("domestic", StaffRole.DOMESTIC_HEAD),
        ):
            with self.subTest(user.username):
                client = self.signed_in(user)
                self.assertTrue(link in self.list_page(client))
                self.assertEqual(client.get(link).status_code, 200)

    def test_phone_answer_is_offered_only_to_people_who_can_record_it(self):
        exeat = self.exeat(exeat_type=Exeat.ExeatType.MEDICAL)
        link = self.address("exeat_record_guardian_decision", exeat)
        nurse = self.staff("nurse", StaffRole.MEDICAL)
        housemaster = self.staff("house", StaffRole.HOUSEMASTER, house=self.house)
        senior = self.staff("senior", StaffRole.SENIOR_HOUSEMASTER, senior=True)

        def offered(user):
            page = self.signed_in(user).get(reverse("core:exeat_approvals"))
            self.assertContains(page, exeat.exeat_number)
            return link in page.content.decode()

        self.assertEqual(
            [offered(user) for user in (nurse, housemaster, senior)],
            [False, True, True],
        )
        Exeat.objects.filter(pk=exeat.pk).update(
            guardian_decision=Exeat.GuardianDecision.APPROVED,
            guardian_decided_at=timezone.now(),
        )
        self.assertEqual(
            [offered(user) for user in (nurse, housemaster, senior)],
            [False, False, True],
        )

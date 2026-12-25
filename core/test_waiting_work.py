"""The "Waiting for you" list: right work, right scope, and links that open (D33)."""

from datetime import timedelta
from unittest.mock import patch

from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import create_house
from core.models import (
    AdmissionApplication,
    Assessment,
    AssessmentReminder,
    Campus,
    ClassGroup,
    Department,
    DisputeCase,
    Dormitory,
    Exeat,
    ExeatReview,
    LateReturnIncident,
    MovementConcernReport,
    ParentConversation,
    RollCallCorrection,
    RollCallEntry,
    RollCallSession,
    SickBayVisit,
    StaffRole,
    Student,
    StudentStatusRequest,
    Subject,
    TeacherIncidentReport,
    WhatsAppConversation,
)
from core.services.waiting_work import count_each, waiting_work
from core.test_role_flows import RoleFlowFixture as _RoleFlowFixture
from finance.models import FeeRequest

HOME = reverse("core:dashboard")


def listed(name, *, paged=False):
    return lambda context: context[name].paginator.count if paged else len(context[name])


# Where each page keeps the rows a count promises.
ROWS = {
    reverse("core:exeat_approvals"): lambda context: context["total_count"],
    reverse("core:exeat_review_queue"): listed("pending_reviews"),
    reverse("core:student_status_requests"): listed("requests_page", paged=True),
    reverse("core:admissions"): listed("applications", paged=True),
    reverse("finance:fees_requests"): listed("requests_page", paged=True),
    reverse("core:academic_head_dashboard"): listed("marks_to_approve"),
    reverse("core:hod_dashboard"): listed("marks_to_approve"),
    reverse("core:teacher_incident_list"): listed("reports_page", paged=True),
    reverse("core:late_return_incidents"): listed("incidents"),
    reverse("core:dispute_cases"): listed("disputes"),
    reverse("core:movement_concerns"): listed("concerns_page", paged=True),
    reverse("core:parent_follow_ups"): listed("follow_ups_page", paged=True),
    reverse("core:roll_call_corrections"): listed("pending_corrections"),
    reverse("core:whatsapp_inbox"): listed("conversations", paged=True),
    reverse("core:student_registry"): listed("students_page", paged=True),
    reverse("core:house_student_roster"): listed("students_page", paged=True),
    reverse("core:roll_call_sessions"): listed("recent_sessions"),
    reverse("core:sick_bay_visits"): listed("open_visits"),
}


class WaitingWorkFixture(_RoleFlowFixture):
    """One of everything for a student of Alpha house, and again for Beta house."""

    def setUp(self):
        super().setUp()
        self.author = self.staff("author", StaffRole.TEACHER)
        self.add_work(self.boarder, self.dormitory)
        other_dormitory = Dormitory.objects.create(
            house=self.other_house,
            name="Dorm B",
            gender=Dormitory.GenderBlock.choices[0][0],
            capacity=10,
        )
        self.other_boarder = self.student(
            "B2", "Yaw Other", Student.ResidencyStatus.BOARDING
        )
        Student.objects.filter(pk=self.other_boarder.pk).update(
            house=self.other_house, dormitory=other_dormitory
        )
        self.other_boarder.refresh_from_db()
        self.add_work(self.other_boarder, other_dormitory)
        self.add_school_work()

    @staticmethod
    def add(model, **fields):
        # The rules for opening each record are tested with that record.
        return model.objects.bulk_create([model(**fields)])[0]

    def add_work(self, student, dormitory):
        now = timezone.now()
        pending = self.make_exeat(self.author, student)
        self.add(ExeatReview, exeat=pending, reason="Emergency", due_at=now)
        late = self.make_exeat(self.author, student)
        Exeat.objects.filter(pk=late.pk).update(status=Exeat.Status.REJECTED)
        self.add(
            LateReturnIncident,
            exeat=late,
            student=student,
            expected_return=now,
            status=LateReturnIncident.Status.INVESTIGATING,
        )
        for number, status in enumerate(("open", "under_review", "resolved")):
            self.add(
                DisputeCase,
                student=student,
                details="Not me",
                status=status,
                reference=f"D-{student.admission_no}-{number}",
            )
        for status in MovementConcernReport.Status.values:
            self.add(
                MovementConcernReport, student=student, details="Seen", status=status
            )
        for days, done in ((0, False), (-1, True), (1, False), (None, False)):
            self.add(
                ParentConversation,
                student=student,
                academic_term=pending.academic_term,
                summary="Fees",
                follow_up_date=(
                    None
                    if days is None
                    else timezone.localdate() + timedelta(days=days)
                ),
                follow_up_completed=done,
            )
        self.add(StudentStatusRequest, student=student, effective_on=now.date())
        self.add(
            TeacherIncidentReport,
            student=student,
            academic_term=pending.academic_term,
            reported_by=self.author,
        )
        self.add(
            FeeRequest, student=student, amount=10, kind=FeeRequest.Kind.values[0]
        )
        self.add(SickBayVisit, student=student, checked_in_at=now)
        session = self.add(
            RollCallSession,
            house=dormitory.house,
            dormitory=dormitory,
            date=now.date(),
            academic_term=pending.academic_term,
        )
        entry = self.add(RollCallEntry, session=session, student=student)
        self.add(
            RollCallCorrection,
            entry=entry,
            previous_status="Absent",
            requested_status="Present",
            status=RollCallCorrection.Status.AWAITING_SECOND_APPROVAL,
        )

    def add_school_work(self):
        for number, status in enumerate(AdmissionApplication.Status.values):
            self.add(
                AdmissionApplication,
                applicant_full_name=f"Applicant {number}",
                academic_year=self.year,
                status=status,
            )
        self.department = Department.objects.create(name="Science", code="SCI")
        for department in (self.department, Department.objects.create(name="Arts", code="ART")):
            self.add(
                Assessment,
                academic_year=self.year,
                class_group=self.class_group,
                subject=Subject.objects.create(
                    name=department.name, code=department.code, department=department
                ),
                submitted_at=timezone.now(),
                submitted_by=self.author,
            )

    def home(self, client):
        return client.get(HOME, follow=True)

    def items(self, client):
        page = self.home(client)
        work = page.context["waiting_work"]
        work = work() if callable(work) else work
        for item in work or ():
            self.assertContains(page, f'href="{item["url"]}"')
        return {item["label"]: item for item in work or ()}

    def counts(self, client):
        return {label: item["count"] for label, item in self.items(client).items()}


class WaitingWorkCountTests(WaitingWorkFixture):
    def test_each_role_sees_its_own_work(self):
        hod = self.staff("hod", StaffRole.HOD)
        Department.objects.filter(pk=self.department.pk).update(head=hod.profile)
        school_wide = {
            "exeat requests to decide": 2,
            "late returns to follow up": 2,
            "disputes to settle": 4,
            "roll-call corrections": 2,
            "teacher reports to review": 2,
            "transfers and withdrawals": 2,
            "public concerns to review": 2,
            "parent follow-ups due": 2,
        }
        expected = {
            self.staff("admin", StaffRole.ADMIN): {
                **school_wide,
                "emergency overrides to review": 2,
                "admissions to finish": 2,
                "fee requests to approve": 2,
                "sets of marks to approve": 2,
            },
            self.staff("domestic", StaffRole.DOMESTIC_HEAD): {
                **school_wide,
                "emergency overrides to review": 2,
                "students without a bed": 2,
            },
            self.staff("senior", StaffRole.SENIOR_HOUSEMASTER): {
                **school_wide,
                "students without a bed": 2,
            },
            self.staff("house", StaffRole.HOUSEMASTER, house=self.house): {
                "exeat request to decide": 1,
                "late return to follow up": 1,
                "disputes to settle": 2,
                "public concern to review": 1,
                "parent follow-up due": 1,
                "teacher report to review": 1,
                "student without a bed": 1,
            },
            self.staff("tutor", StaffRole.HOUSE_TUTOR, house=self.house): {
                "roll call to finish": 1,
            },
            self.staff("academic", StaffRole.ACADEMIC_HEAD): {
                "sets of marks to approve": 2,
                "transfers and withdrawals": 2,
                "teacher reports to review": 2,
                "parent follow-ups due": 2,
            },
            hod: {"set of marks to approve": 1},
            self.staff("nurse", StaffRole.MEDICAL): {"students in the sick bay": 2},
        }
        for user, counts in expected.items():
            with self.subTest(user.username):
                self.assertEqual(self.counts(self.signed_in(user)), counts)

    def test_each_count_matches_the_page_it_opens(self):
        hod = self.staff("hod", StaffRole.HOD)
        Department.objects.filter(pk=self.department.pk).update(head=hod.profile)
        medical = self.make_exeat(self.author, self.boarder)
        Exeat.objects.filter(pk=medical.pk).update(exeat_type=Exeat.ExeatType.MEDICAL)
        self.add(WhatsAppConversation, needs_staff_reply=True, phone_number="+233200000333")
        users = (
            self.staff("admin", StaffRole.ADMIN),
            self.staff("domestic", StaffRole.DOMESTIC_HEAD),
            self.staff("senior", StaffRole.SENIOR_HOUSEMASTER),
            self.staff("house", StaffRole.HOUSEMASTER, house=self.house),
            self.staff("tutor", StaffRole.HOUSE_TUTOR, house=self.house),
            self.staff("academic", StaffRole.ACADEMIC_HEAD),
            hod,
            self.staff("nurse", StaffRole.MEDICAL),
        )
        opened = set()
        for user in users:
            client = self.signed_in(user)
            for label, item in self.items(client).items():
                with self.subTest(user=user.username, label=label):
                    path = item["url"].split("?")[0].split("#")[0]
                    page = client.get(item["url"])
                    self.assertEqual(page.status_code, 200)
                    self.assertEqual(ROWS[path](page.context), item["count"])
                    opened.add(path)
        self.assertEqual(opened, set(ROWS))

    def test_teacher_sees_sign_offs_and_overdue_reminders(self):
        teacher = self.staff("teacher", StaffRole.TEACHER, teaches=True)
        for days, done in ((-1, False), (-1, True), (1, False)):
            self.add(
                AssessmentReminder,
                academic_year=self.year,
                teacher=teacher.profile,
                title="Mark books",
                due_date=timezone.localdate() + timedelta(days=days),
                is_completed=done,
            )
        client = self.signed_in(teacher)
        items = self.items(client)
        self.assertEqual(
            {label: item["count"] for label, item in items.items()},
            {"exeats to sign off": 2, "overdue assessment reminder": 1},
        )
        for item in items.values():
            self.assertEqual(client.get(item["url"]).status_code, 200)

    def test_another_campus_is_not_counted(self):
        north = Campus.objects.create(name="North", code="N", is_main=True)
        south = Campus.objects.create(name="South", code="S")
        for house, student, campus in (
            (self.house, self.boarder, north),
            (self.other_house, self.other_boarder, south),
        ):
            type(house).objects.filter(pk=house.pk).update(campus=campus)
            Student.objects.filter(pk=student.pk).update(campus=campus)
        ClassGroup.objects.update(campus=south)
        for role in (
            StaffRole.DOMESTIC_HEAD,
            StaffRole.SENIOR_HOUSEMASTER,
            StaffRole.ACADEMIC_HEAD,
            StaffRole.MEDICAL,
        ):
            user = self.staff(role.lower(), role)
            user.profile.campus = north
            user.profile.save(update_fields=["campus"])
            with self.subTest(role):
                client = self.signed_in(user)
                items = self.items(client)
                self.assertTrue(items)
                self.assertNotIn("sets of marks to approve", items)
                for label, item in items.items():
                    # Each student has two disputes to settle.
                    self.assertEqual(item["count"], 2 if "dispute" in label else 1, label)


class WaitingWorkPageTests(WaitingWorkFixture):
    def test_the_list_belongs_to_the_persons_own_home(self):
        client = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        self.assertContains(client.get(HOME), "Waiting for you")
        for name in (
            "domestic_head_dashboard",
            "academic_head_dashboard",
            "hod_dashboard",
            "sick_bay_visits",
        ):
            with self.subTest(name):
                page = client.get(reverse(f"core:{name}"))
                self.assertEqual(page.status_code, 200)
                self.assertNotContains(page, "Waiting for you")

    def test_switching_workspace_changes_the_list(self):
        user = self.staff("house", StaffRole.HOUSEMASTER, teaches=True, house=self.house)
        self.assertIn(
            "exeat request to decide", self.counts(self.signed_in(user, "boarding"))
        )
        self.assertEqual(
            self.counts(self.signed_in(user, "teaching")), {"exeats to sign off": 2}
        )

    def test_a_switched_off_feature_is_left_out(self):
        request = RequestFactory().get(HOME)
        request.user = self.staff("admin", StaffRole.ADMIN)
        request.session = {}
        off = {"exeat_gate", "movement_safety", "boarding_management"}
        with patch(
            "core.services.waiting_work.feature_enabled", side_effect=lambda key: key not in off
        ):
            labels = {item["label"] for item in waiting_work(request)}
        self.assertEqual(
            labels,
            {
                "transfers and withdrawals",
                "admissions to finish",
                "fee requests to approve",
                "sets of marks to approve",
                "teacher reports to review",
                "parent follow-ups due",
            },
        )


class NothingWaitingTests(_RoleFlowFixture):
    def test_counts_share_one_query(self):
        students = Student.objects.order_by("full_name")
        querysets = {
            "all": students,
            "none": students.none(),
            "nobody": students.filter(full_name="Nobody"),
            "boarders": students.filter(residency="Boarding").distinct(),
            "classes": ClassGroup.objects.all(),
        }
        expected = {name: queryset.count() for name, queryset in querysets.items()}
        self.assertGreater(expected["all"], expected["boarders"])
        self.assertGreater(expected["boarders"], 0)
        with self.assertNumQueries(1):
            self.assertEqual(count_each(querysets), expected)
        with self.assertNumQueries(0):
            self.assertEqual(count_each({"none": students.none()}), {"none": 0})
            self.assertEqual(count_each({}), {})

    def test_an_empty_list_says_so(self):
        client = self.signed_in(self.staff("academic", StaffRole.ACADEMIC_HEAD))
        self.assertContains(
            client.get(HOME, follow=True), "Nothing is waiting for you."
        )

    def test_housemaster_without_a_house_still_gets_a_page(self):
        client = self.signed_in(self.staff("house", StaffRole.HOUSEMASTER))
        self.assertEqual(client.get(HOME, follow=True).status_code, 200)


class BasicSchoolWaitingTests(_RoleFlowFixture):
    levels = ("PRIMARY", "JHS")

    def test_only_work_a_basic_school_has(self):
        WaitingWorkFixture.add(
            StudentStatusRequest, student=self.boarder, effective_on=timezone.localdate()
        )
        create_house("Unused")
        for role in (StaffRole.ADMIN, StaffRole.ACADEMIC_HEAD):
            with self.subTest(role):
                client = self.signed_in(self.staff(role.lower(), role))
                page = client.get(HOME, follow=True)
                (item,) = page.context["waiting_work"]
                self.assertEqual(item["label"], "transfer or withdrawal")
                self.assertEqual(client.get(item["url"]).status_code, 200)

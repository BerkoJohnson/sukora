"""Activity history: administrators only, summaries only (D34)."""

from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from core.models import AuditEvent, GuidanceReferral, StaffRole
from core.services import guidance
from core.test_role_flows import RoleFlowFixture

URL = reverse("core:activity_history")


class ActivityHistoryTests(RoleFlowFixture):
    def setUp(self):
        super().setUp()
        self.admin = self.staff("admin", StaffRole.ADMIN)
        self.client = self.signed_in(self.admin)

    def event(self, summary, action="conduct", actor=None, **fields):
        return AuditEvent.record(
            actor=actor or self.admin, action=action, summary=summary, **fields
        )

    def shown(self, **filters):
        page = self.client.get(URL, filters)
        self.assertEqual(page.status_code, 200)
        return [event.summary for event in page.context["events_page"]]

    def test_only_administrators_may_open_it(self):
        self.event("Something happened")
        for role in StaffRole.values:
            with self.subTest(role):
                client = self.signed_in(self.staff(f"x-{role.lower()}", role))
                page = client.get(URL)
                if role in (StaffRole.HEADMASTER, StaffRole.ADMIN):
                    self.assertContains(page, "Something happened")
                else:
                    self.assertNotEqual(page.status_code, 200)

    def test_recorded_details_are_never_shown(self):
        self.event(
            "Blocked a contact",
            before={"reason": "SECRET-BEFORE"},
            after={"reason": "SECRET-AFTER"},
            metadata={"reason": "SECRET-META"},
        )
        teacher = self.staff("teacher", StaffRole.TEACHER, teaches=True)
        guidance.refer_student(
            self.boarder,
            actor=teacher,
            topic=GuidanceReferral.Topic.FAMILY,
            details="SECRET-REFERRAL",
        )
        page = self.client.get(URL)
        self.assertContains(page, "Blocked a contact")
        self.assertContains(page, "Referred a student to the Counsellor")
        self.assertNotContains(page, "SECRET")
        self.assertNotContains(page, self.boarder.full_name)

    def test_filters(self):
        teacher = self.staff("teacher", StaffRole.TEACHER)
        midday = timezone.localtime().replace(hour=12)
        for event, moment in (
            (self.event("Admin conduct"), midday),
            (
                self.event("Teacher export", action="export", actor=teacher),
                midday + timedelta(minutes=1),
            ),
            (self.event("Old conduct"), midday - timedelta(days=10)),
        ):
            AuditEvent.objects.filter(pk=event.pk).update(created_at=moment)
        today = timezone.localdate()
        self.assertEqual(
            self.shown(), ["Teacher export", "Admin conduct", "Old conduct"]
        )
        self.assertEqual(self.shown(action="export"), ["Teacher export"])
        self.assertEqual(self.shown(person=teacher.pk), ["Teacher export"])
        self.assertEqual(
            self.shown(date_to=today - timedelta(days=5)), ["Old conduct"]
        )
        self.assertEqual(self.shown(date_from=today, action="conduct"), ["Admin conduct"])

    def test_a_wrong_filter_shows_nothing(self):
        self.event("Something happened")
        for filters in (
            {"action": "nonsense"},
            {"person": "x"},
            {"date_from": "never"},
            {"date_from": "2026-02-02", "date_to": "2026-02-01"},
        ):
            with self.subTest(filters):
                self.assertEqual(self.shown(**filters), [])
                self.assertContains(self.client.get(URL, filters), "Correct the filters")

    def test_choices_come_from_what_happened(self):
        self.event("Something happened")
        form = self.client.get(URL).context["form"]
        self.assertEqual(
            [value for value, _ in form.fields["action"].choices], ["", "conduct"]
        )
        self.assertEqual(list(form.fields["person"].queryset), [self.admin])

    def test_a_removed_account_is_named_as_such(self):
        AuditEvent.objects.create(action="conduct", summary="By nobody")
        self.assertContains(self.client.get(URL), "The system or a removed account")

    def test_reports_and_home_link_to_it(self):
        for name in ("reports", "config_audit", "dashboard"):
            with self.subTest(name):
                self.assertContains(
                    self.client.get(reverse(f"core:{name}")), f'href="{URL}"'
                )
        domestic = self.signed_in(self.staff("domestic", StaffRole.DOMESTIC_HEAD))
        self.assertNotContains(domestic.get(reverse("core:reports")), URL)

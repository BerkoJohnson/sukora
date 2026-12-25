"""Public concerns: who reads them, and what is kept when one is reviewed (D34)."""

from django.contrib import admin
from django.urls import reverse

from core.models import AuditEvent, Campus, MovementConcernReport, StaffRole, Student
from core.test_role_flows import RoleFlowFixture

URL = reverse("core:movement_concerns")
DETAILS = "Seen at the lorry park"


class MovementConcernTests(RoleFlowFixture):
    def setUp(self):
        super().setUp()
        self.concern = self.report(self.boarder, DETAILS)
        outsider = self.student("B2", "Yaw Other", Student.ResidencyStatus.DAY)
        Student.objects.filter(pk=outsider.pk).update(house=self.other_house)
        outsider.refresh_from_db()
        self.other = self.report(outsider, "Other house")

    def report(self, student, details):
        return MovementConcernReport.objects.create(student=student, details=details)

    def review(self, client, concern, note="Called the family."):
        return client.post(
            reverse("core:movement_concern_review", args=[concern.pk]),
            {"note": note},
            follow=True,
        )

    def test_only_boarding_leaders_and_housemasters_may_open_it(self):
        allowed = {
            StaffRole.HEADMASTER: 2,
            StaffRole.ADMIN: 2,
            StaffRole.DOMESTIC_HEAD: 2,
            StaffRole.SENIOR_HOUSEMASTER: 2,
            StaffRole.HOUSEMASTER: 1,
        }
        for role in StaffRole.values:
            with self.subTest(role):
                house = self.house if role in ("HOUSEMASTER", "HOUSE_TUTOR") else None
                client = self.signed_in(self.staff(role.lower(), role, house=house))
                page = client.get(URL)
                if role in allowed:
                    self.assertEqual(page.context["concerns_page"].paginator.count, allowed[role])
                    self.assertIn(f'href="{URL}"', self.sidebar(page))
                    continue
                self.assertNotEqual(page.status_code, 200)
                self.review(client, self.concern)
                self.concern.refresh_from_db()
                self.assertEqual(self.concern.status, "open")

    def test_a_review_keeps_the_name_time_and_note(self):
        user = self.staff("house", StaffRole.HOUSEMASTER, house=self.house)
        client = self.signed_in(user)
        self.assertContains(client.get(URL), DETAILS)
        self.assertContains(self.review(client, self.concern), "marked as reviewed")
        self.concern.refresh_from_db()
        self.assertEqual(self.concern.status, "reviewed")
        self.assertEqual(self.concern.reviewed_by, user)
        self.assertEqual(self.concern.review_note, "Called the family.")
        self.assertIsNotNone(self.concern.reviewed_at)
        event = AuditEvent.objects.get(action="movement_concern")
        self.assertEqual(event.actor, user)
        self.assertNotIn("Called", event.summary)
        page = client.get(URL, {"show": "reviewed"})
        self.assertContains(page, "Called the family.")
        self.assertContains(page, self.concern.reviewed_by_name)
        self.assertNotContains(client.get(URL), DETAILS)

    def test_a_note_is_needed_and_a_review_is_final(self):
        client = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        self.assertContains(self.review(client, self.concern, "  "), "required")
        self.assertFalse(AuditEvent.objects.filter(action="movement_concern").exists())
        self.review(client, self.concern, "First")
        self.assertContains(
            self.review(client, self.concern, "Second"), "already reviewed"
        )
        self.concern.refresh_from_db()
        self.assertEqual(self.concern.review_note, "First")

    def test_another_house_or_campus_is_not_reachable(self):
        house = self.signed_in(
            self.staff("house", StaffRole.HOUSEMASTER, house=self.house)
        )
        self.assertEqual(self.review(house, self.other).status_code, 404)
        campus = Campus.objects.create(name="South", code="S")
        type(self.other_house).objects.filter(pk=self.other_house.pk).update(campus=campus)
        Student.objects.filter(pk=self.other.student_id).update(campus=campus)
        user = self.staff("domestic", StaffRole.DOMESTIC_HEAD)
        user.profile.campus = campus
        user.profile.save(update_fields=["campus"])
        domestic = self.signed_in(user)
        self.assertNotContains(domestic.get(URL), DETAILS)
        self.assertContains(domestic.get(URL), "Other house")
        self.assertEqual(self.review(domestic, self.concern).status_code, 404)

    def test_reports_reviewed_before_this_page_still_show(self):
        MovementConcernReport.objects.filter(pk=self.concern.pk).update(status="reviewed")
        client = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        self.assertContains(
            client.get(URL, {"show": "reviewed"}), "Reviewed before names were kept"
        )

    def test_django_admin_cannot_change_a_report(self):
        model_admin = admin.site._registry[MovementConcernReport]
        self.assertFalse(model_admin.has_change_permission(None))
        self.assertFalse(model_admin.has_delete_permission(None))

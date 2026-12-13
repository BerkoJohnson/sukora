"""Activating an academic year from inside the app.

The pilot school had no academic year at all, and the configuration hub only
offered a control for terms, so the Operational Lock could only be lifted from
Django admin or the CLI. These tests pin the in-app year control, its audit
trail, and its admin-only permission.
"""

from datetime import date

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from core.models import (
    AcademicTerm,
    AcademicYear,
    ConfigurationAuditLog,
    StaffRole,
    UserProfile,
)

User = get_user_model()


class AcademicYearActivationTests(TestCase):
    def setUp(self):
        self.previous_year = AcademicYear.objects.create(
            start_date=date(2025, 9, 1),
            end_date=date(2026, 8, 31),
            is_current=True,
        )
        self.next_year = AcademicYear.objects.create(
            start_date=date(2026, 9, 1),
            end_date=date(2027, 8, 31),
        )

    def make_admin(self, username):
        user = User.objects.create_user(username=username, password="secure-test-password")
        UserProfile.objects.filter(user=user).update(role=StaffRole.ADMIN)
        self.client.force_login(user)
        return user

    def test_activating_a_year_deactivates_the_previous_one(self):
        self.make_admin("year-activation-admin")

        response = self.client.post(
            reverse("core:set_active_year", args=[self.next_year.pk])
        )

        self.assertEqual(response.status_code, 204)
        self.previous_year.refresh_from_db()
        self.next_year.refresh_from_db()
        self.assertTrue(self.next_year.is_current)
        self.assertFalse(self.previous_year.is_current)

    def test_database_rejects_a_second_current_academic_year(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AcademicYear.objects.bulk_create(
                    [
                        AcademicYear(
                            start_date=date(2027, 9, 1),
                            end_date=date(2028, 8, 31),
                            name="2027/2028 Academic Year",
                            is_current=True,
                        )
                    ]
                )

    def test_activating_a_year_records_actor_and_previous_year(self):
        admin_user = self.make_admin("year-audit-admin")

        self.client.post(reverse("core:set_active_year", args=[self.next_year.pk]))

        audit_event = ConfigurationAuditLog.objects.get(
            event=ConfigurationAuditLog.Event.ACTIVE_YEAR_CHANGED,
        )
        self.assertEqual(audit_event.actor, admin_user)
        self.assertEqual(
            audit_event.details["previous_years"][0]["id"],
            str(self.previous_year.pk),
        )
        self.assertEqual(
            audit_event.details["new_year"]["id"], str(self.next_year.pk)
        )

    def test_activating_a_missing_year_does_not_change_the_calendar(self):
        self.make_admin("year-missing-admin")

        response = self.client.post(
            reverse("core:set_active_year", args=["6b0e2d3a-0000-4000-8000-000000000000"])
        )

        self.assertEqual(response.status_code, 204)
        self.next_year.refresh_from_db()
        self.assertFalse(self.next_year.is_current)
        self.assertTrue(AcademicYear.objects.filter(is_current=True).exists())

    def test_housemaster_cannot_activate_an_academic_year(self):
        user = User.objects.create_user(
            username="year-activation-housemaster",
            password="secure-test-password",
        )
        UserProfile.objects.filter(user=user).update(role=StaffRole.HOUSEMASTER)
        self.client.force_login(user)

        response = self.client.post(
            reverse("core:set_active_year", args=[self.next_year.pk]),
            follow=True,
        )

        self.assertRedirects(response, reverse("core:dashboard"))
        self.next_year.refresh_from_db()
        self.assertFalse(self.next_year.is_current)

    def test_year_activation_rejects_get_requests(self):
        self.make_admin("year-activation-getter")

        response = self.client.get(reverse("core:set_active_year", args=[self.next_year.pk]))

        self.assertEqual(response.status_code, 405)


class ConfigurationHubYearControlTests(TestCase):
    def setUp(self):
        self.year = AcademicYear.objects.create(
            start_date=date(2026, 9, 1),
            end_date=date(2027, 8, 31),
        )
        self.term = AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=date(2026, 9, 1),
            end_date=date(2026, 12, 15),
        )

    def test_hub_lists_an_activation_control_for_each_academic_year(self):
        user = User.objects.create_user(
            username="hub-year-control-admin",
            password="secure-test-password",
        )
        UserProfile.objects.filter(user=user).update(role=StaffRole.ADMIN)
        self.client.force_login(user)

        response = self.client.get(reverse("core:configuration"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.year.name)
        self.assertContains(
            response, reverse("core:set_active_year", args=[self.year.pk])
        )

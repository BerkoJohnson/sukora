"""Pages offer only what the signed-in person can use, and never print "None"."""

from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import ClassGroup, House, HouseMaster, Programme, StaffRole, get_user_profile
from core.testing import create_active_calendar

DORMITORY_HINT = "Search student, admission no, house, dormitory..."
PLAIN_HINT = "Search student or admission number..."


class SmallInterfaceFaultTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_active_calendar(
            start_date=timezone.localdate() - timezone.timedelta(days=30)
        )
        ClassGroup.objects.create(
            name="2 Arts", programme=Programme.objects.create(name="Visual Arts")
        )
        cls.house = House.objects.create(name="Volta House")

    def sign_in(self, role, *, is_teacher=False):
        user = get_user_model().objects.create_user(role.lower(), password="test-password")
        profile = get_user_profile(user)
        profile.role = role
        profile.is_teacher = is_teacher
        profile.save(update_fields=["role", "is_teacher"])
        if role == StaffRole.HOUSEMASTER:
            HouseMaster.objects.create(
                user=user,
                full_name="Volta Housemaster",
                staff_id="HM-1",
                phone_number="0244000001",
                house=self.house,
            )
        self.client.force_login(user)

    def page(self, name, **kwargs):
        response = self.client.get(reverse(name), follow=True, **kwargs)
        self.assertEqual(response.status_code, 200)
        return response

    def test_teacher_allocations_are_linked_only_for_people_who_can_open_them(self):
        allocations = reverse("core:hod_dashboard")
        self.sign_in(StaffRole.ACADEMIC_HEAD)
        page = self.page("core:timetable_dashboard")
        self.assertContains(page, "No teachers assigned yet.")
        self.assertNotContains(page, allocations)

        self.sign_in(StaffRole.ADMIN)
        self.assertContains(self.page("core:timetable_dashboard"), allocations)
        self.assertEqual(self.client.get(allocations).status_code, 200)

    def test_a_programme_without_a_code_never_shows_none(self):
        self.sign_in(StaffRole.ADMIN)
        for name in ("core:timetable_dashboard", "core:timetable_curriculum"):
            with self.subTest(page=name):
                page = self.page(name)
                self.assertContains(page, "Visual Arts")
                self.assertNotContains(page, ">None<")
                self.assertNotContains(page, "(None)")

        self.sign_in(StaffRole.ACADEMIC_HEAD)
        page = self.page("core:academic_head_dashboard")
        self.assertContains(page, "2 Arts (Visual Arts)")
        self.assertNotContains(page, "(None)")

    def test_help_and_support_shows_only_on_the_hosted_service(self):
        support = f'href="{reverse("core:tenant_support")}"'
        self.sign_in(StaffRole.ADMIN)
        for hosted, check in ((False, self.assertNotContains), (True, self.assertContains)):
            with self.subTest(hosted=hosted), patch(
                "core.context_processors.settings",
                SimpleNamespace(TENANCY_ENABLED=hosted),
            ):
                check(self.page("core:exeat_list"), support)

    def test_the_search_bar_names_dormitories_only_when_they_can_be_searched(self):
        for role, hint in (
            (StaffRole.ADMIN, DORMITORY_HINT),
            (StaffRole.DOMESTIC_HEAD, DORMITORY_HINT),
            (StaffRole.TEACHER, PLAIN_HINT),
            (StaffRole.HOUSEMASTER, PLAIN_HINT),
        ):
            with self.subTest(role=role):
                self.sign_in(role, is_teacher=role == StaffRole.TEACHER)
                self.assertContains(self.page("core:exeat_list"), hint)
                results = self.client.get(
                    reverse("core:global_search"), {"q": "Volta House"}
                )
                self.assertEqual(
                    list(results.context["houses"]),
                    [self.house] if hint == DORMITORY_HINT else [],
                )

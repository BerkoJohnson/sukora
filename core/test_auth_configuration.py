import io
import tempfile
from datetime import date

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from core.models import (
    AcademicYear,
    ConfigurationAuditLog,
    Department,
    Dormitory,
    DormitoryRoom,
    House,
    SchoolConfiguration,
    SMSConfiguration,
    StaffRole,
    UserProfile,
)


User = get_user_model()


class StaffLoginTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username="remember-me-user",
            password="secure-test-password",
        )

    def test_login_session_expires_when_browser_closes(self):
        response = self.client.post(
            reverse("core:login"),
            {
                "username": "remember-me-user",
                "password": "secure-test-password",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.client.session.get_expire_at_browser_close())
        self.assertEqual(self.client.session.get_expiry_age(), 1800)

    def test_login_page_directs_password_recovery_to_administrator(self):
        response = self.client.get(reverse("core:login"))

        self.assertContains(response, "Contact your system administrator")
        self.assertNotContains(response, "Keep me signed in")
        self.assertNotContains(response, 'href="#"')


class LogoutMethodTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="logout-user",
            password="secure-test-password",
        )
        self.client.force_login(self.user)

    def test_logout_rejects_get_without_ending_the_session(self):
        response = self.client.get(reverse("core:logout"))

        self.assertEqual(response.status_code, 405)
        self.assertEqual(
            self.client.session.get("_auth_user_id"),
            str(self.user.pk),
        )

    def test_logout_post_ends_the_session_and_redirects_to_login(self):
        response = self.client.post(reverse("core:logout"))

        self.assertRedirects(response, reverse("core:login"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_logout_flash_message_is_rendered_as_login_toast(self):
        response = self.client.post(reverse("core:logout"), follow=True)

        self.assertEqual(response.redirect_chain, [(reverse("core:login"), 302)])
        self.assertContains(response, 'id="toast-container"')
        self.assertContains(
            response,
            "You have been signed out successfully. Goodbye, logout-user!",
        )


class SchoolConfigurationTests(TestCase):
    def test_admin_can_update_school_identity_from_configuration(self):
        admin_user = User.objects.create_superuser(
            username="school-identity-admin",
            email="identity@example.com",
            password="test-password-123",
        )
        UserProfile.objects.filter(user=admin_user).update(role=StaffRole.ADMIN)
        self.client.force_login(admin_user)

        response = self.client.post(
            reverse("core:school_identity_settings"),
            {
                "name": "Updated Academy",
                "short_name": "UA",
                "address": "12 School Road",
                "contact_number": "+233 00 000 0000",
            },
        )

        self.assertRedirects(response, reverse("core:configuration"))
        identity = SchoolConfiguration.get_solo()
        self.assertEqual(identity.name, "Updated Academy")
        self.assertEqual(identity.short_name, "UA")
        self.assertEqual(identity.exeat_allowed_start_hour, 0)
        self.assertEqual(identity.exeat_allowed_end_hour, 24)
        self.assertEqual(identity.gate_departure_grace_minutes, 30)
        self.assertTrue(
            ConfigurationAuditLog.objects.filter(
                event=ConfigurationAuditLog.Event.SCHOOL_IDENTITY_CHANGED,
                actor=admin_user,
            ).exists()
        )

    def test_admin_can_update_exeat_hours_and_gate_departure_grace(self):
        admin_user = User.objects.create_superuser(
            username="school-schedule-admin",
            email="schedule@example.com",
            password="test-password-123",
        )
        UserProfile.objects.filter(user=admin_user).update(role=StaffRole.ADMIN)
        self.client.force_login(admin_user)

        response = self.client.post(
            reverse("core:school_identity_settings"),
            {
                "name": "Updated Academy",
                "short_name": "UA",
                "exeat_allowed_start_hour": "6",
                "exeat_allowed_end_hour": "21",
                "gate_departure_grace_minutes": "45",
            },
        )

        self.assertRedirects(response, reverse("core:configuration"))
        identity = SchoolConfiguration.get_solo()
        self.assertEqual(identity.exeat_allowed_start_hour, 6)
        self.assertEqual(identity.exeat_allowed_end_hour, 21)
        self.assertEqual(identity.gate_departure_grace_minutes, 45)
        audit_event = ConfigurationAuditLog.objects.get(
            event=ConfigurationAuditLog.Event.SCHOOL_IDENTITY_CHANGED,
            actor=admin_user,
        )
        self.assertEqual(audit_event.details["current"]["exeat_allowed_end_hour"], 21)
        self.assertEqual(
            audit_event.details["current"]["gate_departure_grace_minutes"],
            45,
        )

    def test_admin_can_hide_class_position_on_jhs_report_cards(self):
        admin_user = User.objects.create_superuser(
            username="school-position-admin", password="test-password-123"
        )
        UserProfile.objects.filter(user=admin_user).update(role=StaffRole.ADMIN)
        self.client.force_login(admin_user)
        url = reverse("core:school_identity_settings")
        self.assertTrue(SchoolConfiguration.get_solo().show_jhs_class_position)

        # A form that leaves the setting out must not change it.
        for sent, shown in (("False", False), (None, False), ("True", True)):
            with self.subTest(sent=sent):
                data = {"name": "Updated Academy"}
                if sent is not None:
                    data["show_jhs_class_position"] = sent
                self.client.post(url, data)
                # The second read comes from the cache.
                for _read in range(2):
                    self.assertIs(
                        SchoolConfiguration.get_solo().show_jhs_class_position, shown
                    )
                audit_event = ConfigurationAuditLog.objects.filter(
                    event=ConfigurationAuditLog.Event.SCHOOL_IDENTITY_CHANGED
                ).latest("created_at")
                self.assertIs(
                    audit_event.details["current"]["show_jhs_class_position"], shown
                )

    def test_school_identity_form_rejects_inverted_exeat_hours(self):
        admin_user = User.objects.create_superuser(
            username="school-invalid-hours-admin",
            email="invalid-hours@example.com",
            password="test-password-123",
        )
        UserProfile.objects.filter(user=admin_user).update(role=StaffRole.ADMIN)
        self.client.force_login(admin_user)

        response = self.client.post(
            reverse("core:school_identity_settings"),
            {
                "name": "Updated Academy",
                "short_name": "UA",
                "exeat_allowed_start_hour": "18",
                "exeat_allowed_end_hour": "6",
                "gate_departure_grace_minutes": "30",
            },
            follow=True,
        )

        self.assertContains(response, "must be later than the start hour")
        self.assertFalse(SchoolConfiguration.objects.filter(pk=1).exists())

    def test_school_configuration_cleans_hours_and_grace_validation(self):
        from django.core.exceptions import ValidationError

        invalid = SchoolConfiguration(
            exeat_allowed_start_hour=20,
            exeat_allowed_end_hour=20,
            gate_departure_grace_minutes=1441,
        )
        with self.assertRaises(ValidationError) as error:
            invalid.full_clean()
        self.assertIn("exeat_allowed_end_hour", error.exception.message_dict)
        self.assertIn("gate_departure_grace_minutes", error.exception.message_dict)

    def test_configuration_can_create_academic_year_and_audit_it(self):
        admin_user = User.objects.create_superuser(
            username="configuration-year-admin",
            password="secure-test-password",
        )
        UserProfile.objects.filter(user=admin_user).update(role=StaffRole.ADMIN)
        self.client.force_login(admin_user)

        response = self.client.post(
            reverse("core:configuration_entity_create", args=["year"]),
            {
                "start_date": "2026-09-01",
                "end_date": "2027-08-31",
                "is_current": "on",
            },
        )

        self.assertRedirects(response, reverse("core:configuration"))
        year = AcademicYear.objects.get(start_date=date(2026, 9, 1))
        self.assertTrue(year.is_current)
        audit_event = ConfigurationAuditLog.objects.get(
            event=ConfigurationAuditLog.Event.CONFIGURATION_ENTITY_CHANGED,
        )
        self.assertEqual(audit_event.actor, admin_user)
        self.assertEqual(audit_event.details["entity"], "year")

    def test_configuration_can_create_staff_account_and_assign_role(self):
        admin_user = User.objects.create_superuser(
            username="configuration-staff-admin",
            password="secure-test-password",
        )
        UserProfile.objects.filter(user=admin_user).update(role=StaffRole.ADMIN)
        house = House.objects.create(name="Staff Assignment House")
        dormitory = Dormitory.objects.create(
            house=house,
            name="Girls Block",
            gender=Dormitory.GenderBlock.FEMALE,
            capacity=50,
        )
        self.client.force_login(admin_user)

        response = self.client.post(
            reverse("core:configuration_entity_create", args=["staff"]),
            {
                "username": "new-housemaster",
                "first_name": "Ama",
                "last_name": "Mensah",
                "email": "ama@example.com",
                "phone_number": "+233201234567",
                "role": StaffRole.HOUSEMASTER,
                "roll_call_dormitories": [str(dormitory.pk)],
                "password": "temporary-test-password",
                "is_active": "on",
            },
        )

        self.assertRedirects(response, reverse("core:configuration"))
        staff = User.objects.get(username="new-housemaster")
        staff_profile = UserProfile.objects.get(user=staff)
        self.assertTrue(staff.is_staff)
        self.assertEqual(staff_profile.role, StaffRole.HOUSEMASTER)
        self.assertEqual(staff_profile.phone_number, "+233201234567")
        self.assertEqual(
            set(staff_profile.roll_call_dormitories.values_list("pk", flat=True)),
            {dormitory.pk},
        )
        audit_event = ConfigurationAuditLog.objects.get(
            event=ConfigurationAuditLog.Event.STAFF_ROLE_CHANGED,
        )
        self.assertEqual(audit_event.actor, admin_user)

    def test_development_media_route_does_not_serve_roster_files(self):
        response = self.client.get("/media/admissions_roster.xlsx")

        self.assertEqual(response.status_code, 404)

    def test_login_page_uses_configured_school_identity_and_contact(self):
        SchoolConfiguration.objects.update_or_create(
            pk=1,
            defaults={
                "name": "North Campus School",
                "address": "12 School Road",
                "contact_number": "+233 20 000 0000",
            },
        )

        response = self.client.get(reverse("core:login"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "North Campus School")
        self.assertContains(response, "12 School Road")
        self.assertContains(response, "+233 20 000 0000")
        self.assertContains(response, "SUKORA")
        self.assertContains(response, "sukora-mark.svg")
        self.assertContains(response, "Powered by")
        self.assertContains(response, "Eden Creative Systems")
        self.assertContains(response, "eden-creative-systems-mark.png")
        self.assertContains(response, "favicon.ico")

    def test_login_page_displays_uploaded_school_logo(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image_bytes = io.BytesIO()
                Image.new("RGB", (1, 1), color="white").save(image_bytes, format="PNG")
                configuration = SchoolConfiguration.objects.create(
                    name="Logo Test School",
                    logo=SimpleUploadedFile(
                        "crest.png",
                        image_bytes.getvalue(),
                        content_type="image/png",
                    ),
                )

                response = self.client.get(reverse("core:login"))

                self.assertContains(response, configuration.logo.url)
                logo_response = self.client.get(configuration.logo.url)
                logo_content = b"".join(logo_response.streaming_content)

                self.assertEqual(logo_response.status_code, 200)
                self.assertEqual(logo_response["Content-Type"], "image/png")
                self.assertEqual(
                    logo_content,
                    image_bytes.getvalue(),
                )

    def test_school_configuration_can_be_added_in_django_admin(self):
        admin_user = User.objects.create_superuser(
            username="school-config-admin",
            password="secure-test-password",
        )
        self.client.force_login(admin_user)

        response = self.client.post(
            reverse("admin:core_schoolconfiguration_add"),
            {
                "name": "Admin Configured School",
                "address": "34 Campus Lane",
                "contact_number": "+233 30 000 0000",
                "enabled_levels": '["SHS"]',
                "residency_mode": "mixed",
                "timezone": "Africa/Accra",
                "currency": "GHS",
                "language_code": "en",
                "locale": "en_GH",
                "exeat_allowed_start_hour": "6",
                "exeat_allowed_end_hour": "21",
                "gate_departure_grace_minutes": "45",
            },
        )

        form_errors = (
            response.context["adminform"].form.errors
            if response.context and "adminform" in response.context
            else None
        )
        self.assertEqual(response.status_code, 302, form_errors)
        configuration = SchoolConfiguration.objects.get(pk=1)
        self.assertEqual(configuration.name, "Admin Configured School")
        self.assertEqual(configuration.address, "34 Campus Lane")
        self.assertEqual(configuration.contact_number, "+233 30 000 0000")
        self.assertEqual(configuration.exeat_allowed_start_hour, 6)
        self.assertEqual(configuration.exeat_allowed_end_hour, 21)
        self.assertEqual(configuration.gate_departure_grace_minutes, 45)
        audit_event = ConfigurationAuditLog.objects.get(
            event=ConfigurationAuditLog.Event.SCHOOL_IDENTITY_CHANGED,
        )
        self.assertEqual(audit_event.actor, admin_user)
        self.assertEqual(
            audit_event.details["name"],
            {"from": None, "to": "Admin Configured School"},
        )

    def test_configuration_hub_replaces_school_settings_admin_links(self):
        admin_user = User.objects.create_superuser(
            username="school-config-link-admin",
            password="secure-test-password",
        )
        house = House.objects.create(name="Room validation house")
        dormitory = Dormitory.objects.create(
            house=house,
            name="Main Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=50,
        )
        DormitoryRoom.objects.create(dormitory=dormitory, name="Room A", capacity=4)
        self.client.force_login(admin_user)

        response = self.client.get(reverse("core:configuration"))

        self.assertContains(response, "Add academic year")
        self.assertNotContains(response, "Quick Admin Links")
        self.assertEqual(
            response.context["room_names_by_dormitory"],
            {str(dormitory.pk): ["Room A"]},
        )

    def test_house_list_is_paginated_at_ten_rows(self):
        admin_user = User.objects.create_superuser(
            username="house-pagination-admin",
            password="secure-test-password",
        )
        for index in range(12):
            House.objects.create(name=f"House {index:02d}", display_order=index)
        self.client.force_login(admin_user)

        first_page = self.client.get(reverse("core:configuration"))
        second_page = self.client.get(
            reverse("core:configuration"),
            {"houses_page": 2},
        )

        self.assertContains(first_page, "Page 1 of 2")
        self.assertContains(second_page, "House 11")

    def test_house_cannot_be_removed_while_dormitory_is_assigned(self):
        admin_user = User.objects.create_superuser(
            username="house-delete-admin",
            password="secure-test-password",
        )
        house = House.objects.create(name="Protected House", display_order=1)
        Dormitory.objects.create(
            house=house,
            name="Main Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=50,
        )
        self.client.force_login(admin_user)

        response = self.client.post(
            reverse(
                "core:configuration_entity_delete",
                args=["house", str(house.pk)],
            ),
        )

        self.assertRedirects(response, reverse("core:configuration"))
        self.assertTrue(House.objects.filter(pk=house.pk).exists())

    def test_all_houses_filter_keeps_dormitories_tab_and_shows_all_blocks(self):
        admin_user = User.objects.create_superuser(
            username="configuration-all-dormitories-admin",
            password="secure-test-password",
        )
        for house_name, dormitory_name in (
            ("North House", "North Block"),
            ("South House", "South Block"),
        ):
            house = House.objects.create(name=house_name)
            Dormitory.objects.create(
                house=house,
                name=dormitory_name,
                gender=Dormitory.GenderBlock.MALE,
                capacity=50,
            )
        self.client.force_login(admin_user)

        response = self.client.get(
            reverse("core:configuration"),
            {
                "configuration_tab": "structure",
                "structure_section": "dormitories",
            },
        )

        self.assertContains(
            response,
            'href="?configuration_tab=structure&structure_section=dormitories"',
        )
        self.assertContains(response, "North Block")
        self.assertContains(response, "South Block")
        self.assertEqual(response.context["dormitories"].paginator.count, 2)

    def test_department_crud_returns_to_department_structure_tab(self):
        admin_user = User.objects.create_superuser(
            username="configuration-department-admin",
            password="secure-test-password",
        )
        UserProfile.objects.filter(user=admin_user).update(role=StaffRole.ADMIN)
        self.client.force_login(admin_user)

        hub = self.client.get(
            reverse("core:configuration"),
            {"configuration_tab": "structure", "structure_section": "departments"},
        )
        self.assertContains(hub, 'data-structure-section="departments"')
        self.assertContains(hub, 'id="structure-panel-departments"')

        return_url = (
            f"{reverse('core:configuration')}?configuration_tab=structure"
            "&structure_section=departments"
        )
        create_response = self.client.post(
            reverse("core:configuration_entity_create", args=["department"]),
            {
                "name": "Science Department",
                "code": "SCI",
                "configuration_tab": "structure",
                "structure_section": "departments",
            },
        )
        self.assertRedirects(create_response, return_url)
        department = Department.objects.get(name="Science Department")

        update_response = self.client.post(
            reverse(
                "core:configuration_entity_update",
                args=["department", str(department.pk)],
            ),
            {
                "name": "Science and Technology",
                "code": "SAT",
                "configuration_tab": "structure",
                "structure_section": "departments",
            },
        )
        self.assertRedirects(update_response, return_url)
        department.refresh_from_db()
        self.assertEqual(department.name, "Science and Technology")

        delete_response = self.client.post(
            reverse(
                "core:configuration_entity_delete",
                args=["department", str(department.pk)],
            ),
            {
                "configuration_tab": "structure",
                "structure_section": "departments",
            },
        )
        self.assertRedirects(delete_response, return_url)
        self.assertFalse(Department.objects.filter(pk=department.pk).exists())

    def test_bulk_room_creation_is_atomic_and_returns_to_rooms_tab(self):
        admin_user = User.objects.create_superuser(
            username="configuration-bulk-room-admin",
            password="secure-test-password",
        )
        UserProfile.objects.filter(user=admin_user).update(role=StaffRole.ADMIN)
        house = House.objects.create(name="Bulk Room House")
        dormitory = Dormitory.objects.create(
            house=house,
            name="North Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=80,
        )
        self.client.force_login(admin_user)

        return_url = (
            f"{reverse('core:configuration')}?configuration_tab=structure"
            "&structure_section=rooms"
        )
        response = self.client.post(
            reverse("core:configuration_rooms_bulk_create"),
            {
                "dormitory": str(dormitory.pk),
                "room_names": "Room 1\nRoom 2\nRoom 3",
                "capacity": "4",
                "configuration_tab": "structure",
                "structure_section": "rooms",
            },
        )

        self.assertRedirects(response, return_url)
        self.assertEqual(
            DormitoryRoom.objects.filter(dormitory=dormitory).count(),
            3,
        )
        self.assertTrue(
            ConfigurationAuditLog.objects.filter(
                actor=admin_user,
                details__action="bulk_create",
                details__entity="room",
            ).exists()
        )

    def test_bulk_room_creation_rejects_duplicate_names_without_partial_saves(self):
        admin_user = User.objects.create_superuser(
            username="configuration-bulk-room-invalid-admin",
            password="secure-test-password",
        )
        UserProfile.objects.filter(user=admin_user).update(role=StaffRole.ADMIN)
        house = House.objects.create(name="Invalid Bulk Room House")
        dormitory = Dormitory.objects.create(
            house=house,
            name="South Block",
            gender=Dormitory.GenderBlock.FEMALE,
            capacity=80,
        )
        self.client.force_login(admin_user)

        response = self.client.post(
            reverse("core:configuration_rooms_bulk_create"),
            {
                "dormitory": str(dormitory.pk),
                "room_names": "Room A\nRoom A",
                "capacity": "4",
                "configuration_tab": "structure",
                "structure_section": "rooms",
            },
            follow=True,
        )

        self.assertContains(response, "Each room name in the batch must be unique.")
        self.assertFalse(DormitoryRoom.objects.filter(dormitory=dormitory).exists())

    def test_sms_admin_page_does_not_bypass_audited_configuration_action(self):
        admin_user = User.objects.create_superuser(
            username="sms-admin-readonly",
            password="secure-test-password",
        )
        configuration, _created = SMSConfiguration.objects.update_or_create(
            pk=1,
            defaults={"enabled": True},
        )
        self.client.force_login(admin_user)

        self.client.post(
            reverse("admin:core_smsconfiguration_change", args=[configuration.pk]),
            {"enabled": "false", "_save": "Save"},
        )

        configuration.refresh_from_db()
        self.assertTrue(configuration.enabled)

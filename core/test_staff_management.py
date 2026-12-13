from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.contrib.messages import get_messages
from django.core import mail
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from core.models import (
    ConfigurationAuditLog,
    Dormitory,
    House,
    HouseMaster,
    SchoolConfiguration,
    StaffRole,
    UserProfile,
)
from core.permissions import get_house_scope
from core.services.staff_account import (
    generate_staff_password_reset_url,
    send_staff_password_reset_email,
)
from core.views import _save_staff_account

User = get_user_model()


class StaffManagementTests(TestCase):
    """Test suite for decoupled staff management, house/dorm sync, and password resets."""

    @classmethod
    def setUpTestData(cls):
        cls.house = House.objects.create(name="House Two (Blue)", display_order=2)
        cls.dorm1 = Dormitory.objects.create(
            house=cls.house, name="BOYS DORMITORY", gender="M", capacity=50
        )
        cls.dorm2 = Dormitory.objects.create(
            house=cls.house, name="GIRLS DORMITORY", gender="F", capacity=50
        )
        cls.school_config = SchoolConfiguration.get_solo()
        cls.school_config.name = "Eden High School"
        cls.school_config.save()
        cls.factory = RequestFactory()

    def test_save_staff_account_creates_housemaster_link(self):
        """Saving a Housemaster account must automatically create/link a HouseMaster record."""
        admin_user = User.objects.create_superuser("admin_tester", "admin@school.com", "pass12345")
        request = self.factory.post("/configuration/save/staff/")
        request.user = admin_user

        data = {
            "username": "kofiappiah",
            "first_name": "Kofi",
            "last_name": "Appiah",
            "email": "kofi@school.edu.gh",
            "phone_number": "+233201112233",
            "role": StaffRole.HOUSEMASTER,
            "house": self.house,
            "roll_call_dormitories": [self.dorm1, self.dorm2],
            "password": "initial_password_123",
            "is_active": True,
        }

        user = _save_staff_account(request, data)
        user.profile.refresh_from_db()

        self.assertTrue(user.check_password("initial_password_123"))
        self.assertEqual(user.profile.role, StaffRole.HOUSEMASTER)
        self.assertEqual(user.profile.roll_call_dormitories.count(), 2)

        # HouseMaster model record must exist and point to House Two
        hm = HouseMaster.objects.filter(user=user).first()
        self.assertIsNotNone(hm)
        self.assertEqual(hm.house, self.house)
        self.assertEqual(hm.full_name, "Kofi Appiah")
        self.assertEqual(hm.staff_id, "kofiappiah")

    def test_save_staff_account_edit_preserves_password(self):
        """Editing an existing staff account without password must not alter or wipe password."""
        user = User.objects.create_user(
            username="existing_staff",
            email="existing@school.com",
            password="my_original_password",
        )
        user.profile.role = StaffRole.TEACHER
        user.profile.save()

        admin_user = User.objects.create_superuser("admin_edit", "admin2@school.com", "pass12345")
        request = self.factory.post(f"/configuration/save/staff/{user.pk}/")
        request.user = admin_user

        data = {
            "username": "existing_staff",
            "first_name": "UpdatedFirst",
            "last_name": "UpdatedLast",
            "email": "updated@school.com",
            "phone_number": "+233509998877",
            "role": StaffRole.TEACHER,
            "house": None,
            "roll_call_dormitories": [],
            "password": "",  # Empty in edit mode
            "is_active": True,
        }

        updated_user = _save_staff_account(request, data, user=user)

        self.assertEqual(updated_user.first_name, "UpdatedFirst")
        self.assertEqual(updated_user.email, "updated@school.com")
        self.assertTrue(updated_user.check_password("my_original_password"))

    def test_staff_quota_validation_is_reported_without_server_error(self):
        with override_settings(TENANCY_ENABLED=False):
            admin_user = User.objects.create_superuser(
                "quota_admin", "quota_admin@school.com", "pass12345"
            )
            for index in range(4):
                User.objects.create_user(
                    f"quota_staff_{index}",
                    email=f"quota_staff_{index}@school.com",
                    password="pass12345",
                    is_staff=True,
                )

        self.client.force_login(admin_user)
        with (
            override_settings(TENANCY_ENABLED=True),
            patch("tenancy.entitlements.quota_limit", return_value=5),
        ):
            response = self.client.post(
                "/configuration/save/staff/",
                {
                    "username": "quota_exceeded",
                    "first_name": "Quota",
                    "last_name": "Exceeded",
                    "role": StaffRole.TEACHER,
                    "password": "initial_password_123",
                    "is_active": "on",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse("core:configuration"))
        self.assertFalse(User.objects.filter(username="quota_exceeded").exists())
        self.assertIn(
            "The tenant staff limit of 5 has been reached.",
            [str(message) for message in get_messages(response.wsgi_request)],
        )

    def test_resilient_house_scope_auto_heals_missing_housemaster(self):
        """Staff with assigned dormitories must not encounter permission denial or access_pending."""
        user = User.objects.create_user(
            username="dorm_only_staff",
            email="dorm@school.com",
            password="secret_password",
        )
        user.profile.role = StaffRole.HOUSEMASTER
        user.profile.save()
        user.profile.roll_call_dormitories.add(self.dorm1)

        # Initially no HouseMaster record exists for this user
        self.assertIsNone(getattr(user, "housemaster", None))

        # get_house_scope must resolve the house and auto-heal the HouseMaster record
        resolved_house = get_house_scope(user)
        self.assertEqual(resolved_house, self.house)

        user.refresh_from_db()
        self.assertIsNotNone(user.housemaster)
        self.assertEqual(user.housemaster.house, self.house)

    def test_password_reset_email_dispatch_and_token_invalidation(self):
        """Password reset email must contain valid token, and token must invalidate once password is changed."""
        staff = User.objects.create_user(
            username="reset_target",
            email="target@school.com",
            password="original_pass_456",
        )
        staff.profile.role = StaffRole.HOUSEMASTER
        staff.profile.save()

        admin_user = User.objects.create_superuser("admin_reset", "admin3@school.com", "pass12345")
        request = self.factory.post("/")
        request.user = admin_user

        reset_url = send_staff_password_reset_email(request, staff, actor=admin_user)

        self.assertEqual(len(mail.outbox), 1)
        sent_email = mail.outbox[0]
        self.assertIn("target@school.com", sent_email.to)
        self.assertIn("Password Reset", sent_email.subject)
        self.assertIn(reset_url, sent_email.body)

        audit_entry = ConfigurationAuditLog.objects.filter(actor=admin_user).first()
        self.assertIsNotNone(audit_entry)
        self.assertIn("Password reset link emailed", audit_entry.description)

        # Extract uid and token
        uidb64 = urlsafe_base64_encode(force_bytes(staff.pk))
        token = default_token_generator.make_token(staff)

        # Token must be initially valid
        self.assertTrue(default_token_generator.check_token(staff, token))

        # Once password is changed, the same token must be invalid
        staff.set_password("new_super_password_789")
        staff.save()
        self.assertFalse(default_token_generator.check_token(staff, token))

    def test_password_reset_confirm_view_workflow(self):
        """Test the end-to-end confirm view with valid and invalid tokens."""
        staff = User.objects.create_user(
            username="confirm_staff",
            email="confirm@school.com",
            password="old_pass_111",
        )
        uidb64 = urlsafe_base64_encode(force_bytes(staff.pk))
        token = default_token_generator.make_token(staff)

        url = reverse("core:password_reset_confirm", kwargs={"uidb64": uidb64, "token": token})

        # GET request with valid token
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Set your new password")

        # POST request with mismatched passwords
        response = self.client.post(
            url,
            {"new_password": "NewValidPassword123", "confirm_password": "DifferentPassword"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Passwords do not match")

        # POST request with valid matching passwords
        response = self.client.post(
            url,
            {"new_password": "NewValidPassword123", "confirm_password": "NewValidPassword123"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse("core:login"))

        staff.refresh_from_db()
        self.assertTrue(staff.check_password("NewValidPassword123"))

        # Reusing the link must now be rejected
        response = self.client.get(url)
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Reset Link Invalid or Expired", status_code=400)

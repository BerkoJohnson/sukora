import json
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart

from core.api.tests.factories import (
    auth,
    create_house,
    create_school,
    create_staff,
    login,
    token_from,
)
from core.models import (
    ConfigurationAuditLog,
    AcademicTerm,
    AcademicYear,
    Dormitory,
    OperationalSettings,
    SchoolConfiguration,
    SMSConfiguration,
    StaffRole,
    UserProfile,
)


@override_settings(TENANCY_ENABLED=False)
class ConfigurationApiTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        house = create_house("Configuration House")
        self.dormitory = Dormitory.objects.create(
            house=house,
            name="Configuration Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=50,
        )
        self.admin = create_staff("config-admin", role=StaffRole.ADMIN)
        create_staff(
            "config-senior",
            role=StaffRole.SENIOR_HOUSEMASTER,
            senior=True,
        )
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})

    def _token(self, username="config-admin"):
        return token_from(login(self.client, username))

    def _request(self, method, path, payload=None, *, username="config-admin", **headers):
        return getattr(self.client, method)(
            path,
            data=json.dumps(payload) if payload is not None else None,
            content_type="application/json",
            **auth(self._token(username)),
            **headers,
        )

    def test_operational_settings_get_and_partial_update_preserve_other_values(self):
        settings_row = OperationalSettings.objects.create(
            roll_call_timeout_minutes=75,
            late_return_incident_after_minutes=120,
            senior_housemaster_escalation_after_minutes=180,
            headmaster_escalation_after_minutes=360,
            absence_follow_up_deadline_hours=24,
            gate_duty_enforcement_enabled=False,
        )
        get_response = self._request(
            "get",
            "/api/v1/configuration/operational-settings/",
        )
        self.assertEqual(get_response.status_code, 200, get_response.content)
        self.assertEqual(
            get_response.json()["data"]["roll_call_timeout_minutes"],
            settings_row.roll_call_timeout_minutes,
        )

        patch_response = self._request(
            "patch",
            "/api/v1/configuration/operational-settings/",
            {"gate_duty_enforcement_enabled": True},
        )
        self.assertEqual(patch_response.status_code, 200, patch_response.content)
        settings_row.refresh_from_db()
        self.assertTrue(settings_row.gate_duty_enforcement_enabled)
        self.assertEqual(settings_row.roll_call_timeout_minutes, 75)
        self.assertEqual(settings_row.updated_by, self.admin)
        self.assertEqual(
            ConfigurationAuditLog.objects.filter(
                event=ConfigurationAuditLog.Event.OPERATIONAL_SETTINGS_CHANGED,
                actor=self.admin,
            ).count(),
            1,
        )

    def test_operational_settings_validate_relationships_and_unknown_fields(self):
        invalid = self._request(
            "patch",
            "/api/v1/configuration/operational-settings/",
            {
                "late_return_incident_after_minutes": 180,
                "senior_housemaster_escalation_after_minutes": 120,
            },
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertIn(
            "senior_housemaster_escalation_after_minutes",
            invalid.json()["error"]["fields"],
        )

        unknown = self._request(
            "patch",
            "/api/v1/configuration/operational-settings/",
            {"unreviewed_setting": True},
        )
        self.assertEqual(unknown.status_code, 400)
        self.assertIn("unreviewed_setting", unknown.json()["error"]["fields"])

    def test_operational_settings_are_admin_only(self):
        response = self._request(
            "get",
            "/api/v1/configuration/operational-settings/",
            username="config-senior",
        )
        self.assertEqual(response.status_code, 403)

    def test_staff_account_create_list_and_update(self):
        created = self._request(
            "post",
            "/api/v1/configuration/staff/",
            {
                "username": "new-staff",
                "first_name": "New",
                "last_name": "Staff",
                "email": "new-staff@example.test",
                "phone_number": "+233200000099",
                "whatsapp_opt_in": True,
                "role": StaffRole.HOUSEMASTER,
                "roll_call_dormitory_ids": [str(self.dormitory.pk)],
                "password": "InitialPassword!2026",
            },
            HTTP_IDEMPOTENCY_KEY="staff-create-1",
        )
        self.assertEqual(created.status_code, 201, created.content)
        user_id = created.json()["data"]["id"]
        user = get_user_model().objects.get(pk=user_id)
        self.assertTrue(user.is_staff)
        self.assertTrue(user.check_password("InitialPassword!2026"))
        profile = UserProfile.objects.get(user=user)
        self.assertEqual(profile.role, StaffRole.HOUSEMASTER)
        self.assertEqual(profile.phone_number, "+233200000099")
        self.assertTrue(profile.whatsapp_opt_in)
        self.assertEqual(profile.whatsapp_consent_updated_by, self.admin)
        self.assertEqual(
            set(profile.roll_call_dormitories.values_list("pk", flat=True)),
            {self.dormitory.pk},
        )
        self.assertEqual(
            created.json()["data"]["roll_call_dormitory_ids"],
            [str(self.dormitory.pk)],
        )
        self.assertEqual(
            created.json()["data"]["house_id"],
            str(self.dormitory.house_id),
        )
        self.assertTrue(
            ConfigurationAuditLog.objects.filter(
                actor=self.admin,
                event=ConfigurationAuditLog.Event.STAFF_ROLE_CHANGED,
                details__user_id=str(user.pk),
                details__action="created",
            ).exists()
        )

        listing = self._request("get", "/api/v1/configuration/staff/")
        self.assertEqual(listing.status_code, 200, listing.content)
        self.assertEqual(
            [row["id"] for row in listing.json()["data"]],
            [str(user.pk)],
        )
        self.assertNotIn("password", listing.json()["data"][0])

        updated = self._request(
            "patch",
            f"/api/v1/configuration/staff/{user.pk}/",
            {
                "first_name": "Updated",
                "role": StaffRole.MEDICAL,
                "roll_call_dormitory_ids": [],
                "is_active": False,
            },
        )
        self.assertEqual(updated.status_code, 200, updated.content)
        user.refresh_from_db()
        profile.refresh_from_db()
        self.assertEqual(user.first_name, "Updated")
        self.assertFalse(user.is_active)
        self.assertTrue(user.check_password("InitialPassword!2026"))
        self.assertEqual(profile.role, StaffRole.MEDICAL)
        self.assertEqual(profile.phone_number, "+233200000099")
        self.assertTrue(profile.whatsapp_opt_in)
        self.assertEqual(
            list(profile.roll_call_dormitories.values_list("pk", flat=True)),
            [],
        )
        changed_phone = self._request(
            "patch",
            f"/api/v1/configuration/staff/{user.pk}/",
            {
                "phone_number": "+233200000100",
                "whatsapp_opt_in": True,
            },
        )
        self.assertEqual(changed_phone.status_code, 200, changed_phone.content)
        profile.refresh_from_db()
        self.assertFalse(profile.whatsapp_opt_in)
        self.assertEqual(profile.phone_number, "+233200000100")
        reconsented = self._request(
            "patch",
            f"/api/v1/configuration/staff/{user.pk}/",
            {"whatsapp_opt_in": True},
        )
        self.assertEqual(reconsented.status_code, 200, reconsented.content)
        profile.refresh_from_db()
        self.assertTrue(profile.whatsapp_opt_in)
        self.assertEqual(
            updated.json()["data"]["roll_call_dormitory_ids"],
            [],
        )

    def test_staff_account_creation_requires_password_and_admin_role(self):
        missing_password = self._request(
            "post",
            "/api/v1/configuration/staff/",
            {
                "username": "no-password",
                "first_name": "No",
                "last_name": "Password",
                "role": StaffRole.HOUSEMASTER,
                "roll_call_dormitory_ids": [str(self.dormitory.pk)],
            },
        )
        self.assertEqual(missing_password.status_code, 400)
        self.assertIn("password", missing_password.json()["error"]["fields"])

        denied = self._request(
            "post",
            "/api/v1/configuration/staff/",
            {
                "username": "not-admin",
                "first_name": "Not",
                "last_name": "Admin",
                "role": StaffRole.HOUSEMASTER,
                "password": "InitialPassword!2026",
            },
            username="config-senior",
        )
        self.assertEqual(denied.status_code, 403)

    def test_staff_account_delete_protects_self_and_superuser(self):
        User = get_user_model()
        self.admin.is_staff = True
        self.admin.save(update_fields=["is_staff"])
        self_delete = self._request(
            "delete",
            f"/api/v1/configuration/staff/{self.admin.pk}/",
        )
        self.assertEqual(self_delete.status_code, 409)

        superuser = User.objects.create_superuser(
            username="config-root",
            email="root@example.test",
            password="RootPassword!2026",
        )
        superuser_profile, _created = UserProfile.objects.get_or_create(
            user=superuser
        )
        superuser_profile.role = StaffRole.ADMIN
        superuser_profile.save(update_fields=["role", "updated_at"])
        root_delete = self._request(
            "delete",
            f"/api/v1/configuration/staff/{superuser.pk}/",
        )
        self.assertEqual(root_delete.status_code, 409)
        self.assertTrue(User.objects.filter(pk=superuser.pk).exists())

        created = self._request(
            "post",
            "/api/v1/configuration/staff/",
            {
                "username": "remove-staff",
                "first_name": "Remove",
                "last_name": "Staff",
                "role": StaffRole.HOUSEMASTER,
                "roll_call_dormitory_ids": [str(self.dormitory.pk)],
                "password": "InitialPassword!2026",
            },
        )
        user_id = created.json()["data"]["id"]
        deleted = self._request(
            "delete",
            f"/api/v1/configuration/staff/{user_id}/",
        )
        self.assertEqual(deleted.status_code, 200, deleted.content)
        self.assertFalse(User.objects.filter(pk=user_id).exists())
        self.assertTrue(
            ConfigurationAuditLog.objects.filter(
                actor=self.admin,
                event=ConfigurationAuditLog.Event.STAFF_ROLE_CHANGED,
                details__user_id=str(user_id),
                details__action="remove",
            ).exists()
        )

    def test_sms_configuration_update_is_audited_and_idempotent(self):
        SMSConfiguration.objects.update(enabled=True)
        response = self._request(
            "put",
            "/api/v1/configuration/sms/",
            {"enabled": False},
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.json()["data"]["enabled"])
        self.assertEqual(
            ConfigurationAuditLog.objects.filter(
                event=ConfigurationAuditLog.Event.SMS_STATE_CHANGED,
                actor=self.admin,
            ).count(),
            1,
        )
        repeated = self._request(
            "put",
            "/api/v1/configuration/sms/",
            {"enabled": False},
        )
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(
            ConfigurationAuditLog.objects.filter(
                event=ConfigurationAuditLog.Event.SMS_STATE_CHANGED,
            ).count(),
            1,
        )

    def test_sms_configuration_rejects_bad_payload_and_missing_background_jobs(self):
        invalid = self._request(
            "put",
            "/api/v1/configuration/sms/",
            {"enabled": "true"},
        )
        self.assertEqual(invalid.status_code, 400)

        with override_settings(
            BACKGROUND_JOBS_ENABLED=False,
            CELERY_TASK_ALWAYS_EAGER=False,
        ):
            unavailable = self._request(
                "put",
                "/api/v1/configuration/sms/",
                {"enabled": True},
            )
        self.assertEqual(unavailable.status_code, 409)
        self.assertFalse(SMSConfiguration.objects.get(pk=1).enabled)

        with override_settings(
            BACKGROUND_JOBS_ENABLED=False,
            CELERY_TASK_ALWAYS_EAGER=True,
        ):
            eager_ok = self._request(
                "put",
                "/api/v1/configuration/sms/",
                {"enabled": True},
            )
        self.assertEqual(eager_ok.status_code, 200, eager_ok.content)
        self.assertTrue(eager_ok.json()["data"]["enabled"])
        self.assertTrue(eager_ok.json()["data"]["background_jobs_enabled"])
        self.assertTrue(SMSConfiguration.objects.get(pk=1).enabled)

    @patch("tenancy.entitlements.feature_enabled", return_value=False)
    def test_sms_configuration_cannot_enable_without_entitlement(self, feature_enabled):
        response = self._request(
            "put",
            "/api/v1/configuration/sms/",
            {"enabled": True},
        )

        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json()["error"]["code"], "feature_unavailable")
        self.assertFalse(SMSConfiguration.objects.get(pk=1).enabled)
        feature_enabled.assert_any_call("sms_dispatch")

    def test_school_identity_supports_partial_updates_and_audit(self):
        response = self._request(
            "patch",
            "/api/v1/configuration/school-identity/",
            {"name": "North Senior High", "short_name": "NSH"},
        )

        self.assertEqual(response.status_code, 200, response.content)
        identity = SchoolConfiguration.objects.get(pk=1)
        self.assertEqual(identity.name, "North Senior High")
        self.assertEqual(identity.short_name, "NSH")
        self.assertEqual(
            ConfigurationAuditLog.objects.filter(
                event=ConfigurationAuditLog.Event.SCHOOL_IDENTITY_CHANGED,
                actor=self.admin,
            ).count(),
            1,
        )

    def test_school_identity_hides_jhs_class_position(self):
        url = "/api/v1/configuration/school-identity/"
        self.assertIs(
            self._request("get", url).json()["data"]["show_jhs_class_position"], True
        )
        response = self._request("patch", url, {"show_jhs_class_position": False})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIs(response.json()["data"]["show_jhs_class_position"], False)
        # Changing something else keeps it hidden.
        self._request("patch", url, {"short_name": "NSH"})
        self.assertIs(
            SchoolConfiguration.objects.get(pk=1).show_jhs_class_position, False
        )

    def test_school_identity_updates_exeat_hours_and_gate_grace_with_audit(self):
        response = self._request(
            "patch",
            "/api/v1/configuration/school-identity/",
            {
                "exeat_allowed_start_hour": 6,
                "exeat_allowed_end_hour": 21,
                "gate_departure_grace_minutes": 45,
            },
        )

        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()["data"]
        self.assertEqual(payload["exeat_allowed_start_hour"], 6)
        self.assertEqual(payload["exeat_allowed_end_hour"], 21)
        self.assertEqual(payload["gate_departure_grace_minutes"], 45)
        identity = SchoolConfiguration.objects.get(pk=1)
        self.assertEqual(identity.exeat_allowed_start_hour, 6)
        self.assertEqual(identity.exeat_allowed_end_hour, 21)
        self.assertEqual(identity.gate_departure_grace_minutes, 45)
        audit_event = ConfigurationAuditLog.objects.get(
            event=ConfigurationAuditLog.Event.SCHOOL_IDENTITY_CHANGED,
            actor=self.admin,
        )
        self.assertEqual(audit_event.details["previous"]["exeat_allowed_start_hour"], 0)
        self.assertEqual(audit_event.details["current"]["exeat_allowed_end_hour"], 21)

    def test_school_identity_rejects_inverted_exeat_hours(self):
        response = self._request(
            "patch",
            "/api/v1/configuration/school-identity/",
            {
                "exeat_allowed_start_hour": 18,
                "exeat_allowed_end_hour": 6,
            },
        )

        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn(
            "exeat_allowed_end_hour",
            response.json()["error"]["fields"],
        )

    def test_school_identity_accepts_multipart_logo_clear_flag(self):
        identity = SchoolConfiguration.get_solo()
        identity.logo = "school/crest.png"
        identity.save(update_fields=["logo"])

        response = self.client.generic(
            "PATCH",
            "/api/v1/configuration/school-identity/",
            encode_multipart(BOUNDARY, {"clear_logo": "true"}),
            content_type=MULTIPART_CONTENT,
            **auth(self._token()),
        )

        self.assertEqual(response.status_code, 200, response.content)
        identity.refresh_from_db()
        self.assertFalse(identity.logo, response.content)

    def test_year_activation_uses_shared_service_and_audits_actor(self):
        previous = AcademicYear.objects.get(is_current=True)
        target = AcademicYear.objects.create(
            start_date=date(2027, 9, 1),
            end_date=date(2028, 8, 31),
            is_current=False,
        )

        response = self._request(
            "post",
            f"/api/v1/configuration/years/{target.pk}/activate/",
            {},
        )

        self.assertEqual(response.status_code, 200, response.content)
        previous.refresh_from_db()
        target.refresh_from_db()
        self.assertFalse(previous.is_current)
        self.assertTrue(target.is_current)
        self.assertTrue(
            ConfigurationAuditLog.objects.filter(
                event=ConfigurationAuditLog.Event.ACTIVE_YEAR_CHANGED,
                actor=self.admin,
            ).exists()
        )

    def test_term_activation_uses_shared_service_and_audits_actor(self):
        year = AcademicYear.objects.get(is_current=True)
        previous = AcademicTerm.objects.filter(is_current=True).first()
        target = AcademicTerm.objects.create(
            academic_year=year,
            term=AcademicTerm.TermChoice.TERM_2,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=date(2026, 12, 1),
            end_date=date(2027, 3, 1),
            is_current=False,
        )

        response = self._request(
            "post",
            f"/api/v1/configuration/terms/{target.pk}/activate/",
            {},
        )

        self.assertEqual(response.status_code, 200, response.content)
        target.refresh_from_db()
        self.assertTrue(target.is_current)
        if previous is not None:
            previous.refresh_from_db()
            self.assertFalse(previous.is_current)
        self.assertTrue(
            ConfigurationAuditLog.objects.filter(
                event=ConfigurationAuditLog.Event.ACTIVE_TERM_CHANGED,
                actor=self.admin,
            ).exists()
        )

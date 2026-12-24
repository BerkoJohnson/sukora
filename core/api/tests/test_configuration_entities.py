import json

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from core.api.tests.factories import (
    auth,
    create_house,
    create_school,
    create_staff,
    login,
    token_from,
)
from core.models import (
    AcademicTerm,
    Campus,
    ConfigurationAuditLog,
    Dormitory,
    House,
    StaffRole,
)
from finance.models import CashClosing, FeeItem, FeePrice


@override_settings(TENANCY_ENABLED=False)
class ConfigurationEntityApiTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.admin = create_staff("entity-config-admin", role=StaffRole.ADMIN)
        create_staff(
            "entity-config-senior",
            role=StaffRole.SENIOR_HOUSEMASTER,
            senior=True,
        )

    def _token(self, username="entity-config-admin"):
        return token_from(login(self.client, username))

    def _request(self, method, path, payload=None, *, username="entity-config-admin", **headers):
        return getattr(self.client, method)(
            path,
            data=json.dumps(payload) if payload is not None else None,
            content_type="application/json",
            **auth(self._token(username)),
            **headers,
        )

    def test_house_create_list_update_and_delete_use_web_validation_and_audit(self):
        created = self._request(
            "post",
            "/api/v1/configuration/entities/house/",
            {"name": "North House", "display_order": 2, "motto": "Steadfast"},
            HTTP_IDEMPOTENCY_KEY="north-house",
        )
        self.assertEqual(created.status_code, 201, created.content)
        house_id = created.json()["data"]["id"]
        house = House.objects.get(pk=house_id)
        self.assertEqual(house.name, "North House")
        self.assertTrue(
            ConfigurationAuditLog.objects.filter(
                actor=self.admin,
                event=ConfigurationAuditLog.Event.CONFIGURATION_ENTITY_CHANGED,
                details__entity="house",
                details__action="create",
            ).exists()
        )

        listing = self._request(
            "get",
            "/api/v1/configuration/entities/house/",
        )
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json()["data"][0]["id"], house_id)

        updated = self._request(
            "patch",
            f"/api/v1/configuration/entities/house/{house_id}/",
            {"motto": "Courage"},
        )
        self.assertEqual(updated.status_code, 200, updated.content)
        house.refresh_from_db()
        self.assertEqual(house.motto, "Courage")
        self.assertEqual(house.display_order, 2)

        deleted = self._request(
            "delete",
            f"/api/v1/configuration/entities/house/{house_id}/delete/",
        )
        self.assertEqual(deleted.status_code, 200, deleted.content)
        self.assertFalse(House.objects.filter(pk=house_id).exists())
        self.assertTrue(
            ConfigurationAuditLog.objects.filter(
                actor=self.admin,
                details__entity="house",
                details__action="remove",
            ).exists()
        )

    def test_delete_is_blocked_when_configuration_is_in_use(self):
        house = create_house("Occupied House")
        Dormitory.objects.create(
            house=house,
            name="Block A",
            gender=Dormitory.GenderBlock.MALE,
            capacity=20,
        )

        response = self._request(
            "delete",
            f"/api/v1/configuration/entities/house/{house.pk}/delete/",
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["error"]["code"],
            "configuration_entity_in_use",
        )
        self.assertTrue(House.objects.filter(pk=house.pk).exists())

    def test_a_term_or_campus_with_fee_records_cannot_be_deleted(self):
        term = AcademicTerm.objects.filter(is_current=True).first()
        AcademicTerm.objects.update(is_current=False)
        FeePrice.objects.create(
            term=term, item=FeeItem.objects.create(name="Tuition"), amount=100
        )
        campus = Campus.objects.create(name="North Campus", code="NC")
        CashClosing.objects.create(
            day=timezone.localdate(),
            campus=campus,
            expected=0,
            counted=0,
            closed_by=self.admin,
            closed_by_name="Admin",
        )
        for entity, record in (("term", term), ("campus", campus)):
            with self.subTest(entity=entity):
                response = self._request(
                    "delete",
                    f"/api/v1/configuration/entities/{entity}/{record.pk}/delete/",
                )
                self.assertEqual(response.status_code, 409, response.content)
                self.assertTrue(type(record).objects.filter(pk=record.pk).exists())

    def test_model_form_validation_and_unknown_fields_are_reported(self):
        invalid = self._request(
            "post",
            "/api/v1/configuration/entities/house/",
            {"name": ""},
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("name", invalid.json()["error"]["fields"])

        unknown = self._request(
            "post",
            "/api/v1/configuration/entities/house/",
            {"name": "Valid House", "is_current": True},
        )
        self.assertEqual(unknown.status_code, 400)
        self.assertIn("is_current", unknown.json()["error"]["fields"])
        self.assertFalse(House.objects.filter(name="Valid House").exists())

    def test_configuration_entity_endpoints_are_admin_only(self):
        response = self._request(
            "get",
            "/api/v1/configuration/entities/house/",
            username="entity-config-senior",
        )
        self.assertEqual(response.status_code, 403)

    def test_unknown_entities_and_missing_records_return_json_not_found(self):
        unknown = self._request(
            "get",
            "/api/v1/configuration/entities/unknown/",
        )
        missing = self._request(
            "patch",
            "/api/v1/configuration/entities/house/00000000-0000-0000-0000-000000000001/",
            {"name": "Absent"},
        )
        self.assertEqual(unknown.status_code, 404)
        self.assertEqual(missing.status_code, 404)

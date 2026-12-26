import json

from django.core.cache import cache
from django.test import TestCase, override_settings

from core.api.tests.factories import (
    auth,
    create_house,
    create_school,
    create_staff,
    create_student,
    login,
    token_from,
)
from core.models import (
    AuditEvent,
    DisciplinaryRecord,
    DisputeCase,
    StaffNotification,
    StaffRole,
)


@override_settings(TENANCY_ENABLED=False)
class ConductAndDisputeApiTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.house_a = create_house("House A")
        self.house_b = create_house("House B")
        self.student_a = create_student("API-A-001", house=self.house_a)
        self.student_b = create_student("API-B-001", house=self.house_b)
        self.admin = create_staff("admin", role=StaffRole.ADMIN)
        create_staff("second-admin", role=StaffRole.ADMIN)
        self.hm_a = create_staff(
            "hm-a", role=StaffRole.HOUSEMASTER, house=self.house_a
        )
        create_staff("hm-b", role=StaffRole.HOUSEMASTER, house=self.house_b)
        self.tutor_a = create_staff(
            "tutor-a", role=StaffRole.HOUSE_TUTOR, house=self.house_a
        )

    def _token(self, username):
        return token_from(login(self.client, username))

    def _get(self, username, path):
        return self.client.get(path, **auth(self._token(username)))

    def _post(self, username, path, payload, **headers):
        return self.client.post(
            path,
            data=json.dumps(payload),
            content_type="application/json",
            **auth(self._token(username)),
            **headers,
        )

    def _post_with_token(self, token, path, payload, **headers):
        return self.client.post(
            path,
            data=json.dumps(payload),
            content_type="application/json",
            **auth(token),
            **headers,
        )

    def test_conduct_list_is_paginated_and_house_scoped(self):
        DisciplinaryRecord.objects.create(
            student=self.student_a,
            offense="Late to muster",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Warning",
        )
        DisciplinaryRecord.objects.create(
            student=self.student_b,
            offense="Unauthorized absence",
            severity=DisciplinaryRecord.Severity.MAJOR,
            action_taken="Review",
        )

        response = self._get("hm-a", "/api/v1/conduct/?page_size=1")

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["pagination"]["total"], 1)
        self.assertEqual(
            response.json()["data"][0]["student"]["id"], str(self.student_a.pk)
        )

    def test_conduct_create_records_actor_audit_and_is_idempotent(self):
        token = self._token("tutor-a")
        response = self._post_with_token(
            token,
            "/api/v1/conduct/",
            {
                "student_id": str(self.student_a.pk),
                "offense": "Late to muster",
                "severity": DisciplinaryRecord.Severity.MAJOR,
                "action_taken": "Written warning",
                "description": "Arrived after attendance was completed.",
            },
            HTTP_IDEMPOTENCY_KEY="conduct-create-once",
        )

        self.assertEqual(response.status_code, 201, response.content)
        record = DisciplinaryRecord.objects.get()
        self.assertEqual(record.logged_by.user, self.tutor_a)
        self.assertEqual(record.student, self.student_a)
        event = AuditEvent.objects.get(action=AuditEvent.Action.CONDUCT)
        self.assertEqual(event.actor.get_username(), "tutor-a")
        self.assertEqual(event.target_id, str(record.pk))

        replay = self._post_with_token(
            token,
            "/api/v1/conduct/",
            {
                "student_id": str(self.student_a.pk),
                "offense": "Late to muster",
                "severity": DisciplinaryRecord.Severity.MAJOR,
                "action_taken": "Written warning",
                "description": "Arrived after attendance was completed.",
            },
            HTTP_IDEMPOTENCY_KEY="conduct-create-once",
        )
        self.assertEqual(replay.status_code, 201)
        self.assertEqual(replay["Idempotent-Replayed"], "true")
        self.assertEqual(DisciplinaryRecord.objects.count(), 1)
        self.assertEqual(
            AuditEvent.objects.filter(action=AuditEvent.Action.CONDUCT).count(), 1
        )

    def test_conduct_create_names_staff_who_are_not_house_staff(self):
        self.admin.first_name, self.admin.last_name = "Yaw", "Darko"
        self.admin.save()
        self.assertFalse(hasattr(self.admin, "housemaster"))

        response = self._post(
            "admin",
            "/api/v1/conduct/",
            {
                "student_id": str(self.student_a.pk),
                "offense": "Noise after lights out",
                "severity": DisciplinaryRecord.Severity.MINOR,
                "action_taken": "Warning",
            },
        )

        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["data"]["logged_by"], "Yaw Darko")
        record = DisciplinaryRecord.objects.get()
        self.assertEqual(record.logged_by_user, self.admin)
        self.assertEqual(record.logged_by_role_snapshot, StaffRole.ADMIN)

    def test_conduct_create_rejects_student_outside_house(self):
        response = self._post(
            "hm-a",
            "/api/v1/conduct/",
            {
                "student_id": str(self.student_b.pk),
                "offense": "Attempted cross-house record",
                "severity": DisciplinaryRecord.Severity.MINOR,
                "action_taken": "None",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("student", response.json()["error"]["fields"])
        self.assertEqual(DisciplinaryRecord.objects.count(), 0)

    def test_conduct_create_validates_required_fields(self):
        response = self._post(
            "admin",
            "/api/v1/conduct/",
            {"student_id": str(self.student_a.pk)},
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("offense", response.json()["error"]["fields"])
        self.assertEqual(DisciplinaryRecord.objects.count(), 0)

    def test_dispute_create_uses_shared_workflow_and_notifies_decision_makers(self):
        response = self._post(
            "hm-a",
            "/api/v1/disputes/",
            {
                "student": str(self.student_a.pk),
                "category": DisputeCase.Category.OTHER,
                "details": "The family disputes a boarding record.",
            },
        )

        self.assertEqual(response.status_code, 201, response.content)
        dispute = DisputeCase.objects.get()
        self.assertEqual(dispute.raised_by, self.hm_a)
        self.assertTrue(dispute.reference.startswith("DSP-"))
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.DISPUTE,
                target_id=str(dispute.pk),
            ).exists()
        )
        self.assertTrue(
            StaffNotification.objects.filter(
                user=self.admin,
                kind=StaffNotification.Kind.DISPUTE,
            ).exists()
        )

    def test_dispute_list_is_house_scoped_and_details_are_hidden_cross_house(self):
        own = DisputeCase.objects.create(
            student=self.student_a,
            category=DisputeCase.Category.OTHER,
            details="Own house dispute.",
            raised_by=self.admin,
        )
        foreign = DisputeCase.objects.create(
            student=self.student_b,
            category=DisputeCase.Category.OTHER,
            details="Other house dispute.",
            raised_by=self.admin,
        )

        listing = self._get("hm-a", "/api/v1/disputes/")
        detail = self._get("hm-a", f"/api/v1/disputes/{foreign.pk}/")
        own_detail = self._get("hm-a", f"/api/v1/disputes/{own.pk}/")

        self.assertEqual(listing.status_code, 200, listing.content)
        self.assertEqual(listing.json()["pagination"]["total"], 1)
        self.assertEqual(detail.status_code, 404)
        self.assertEqual(own_detail.status_code, 200)

    def test_dispute_decision_requires_separate_senior_reviewer(self):
        dispute = DisputeCase.objects.create(
            student=self.student_a,
            category=DisputeCase.Category.OTHER,
            details="Review an operational record.",
            raised_by=self.admin,
        )
        decision = {
            "status": DisputeCase.Status.RESOLVED,
            "outcome": DisputeCase.Outcome.UPHELD,
            "decision_notes": "The source record was verified.",
        }

        self_review = self._post(
            "admin",
            f"/api/v1/disputes/{dispute.pk}/decision/",
            decision,
        )
        decision["decision_notes"] = "Reviewed independently."
        resolved = self._post(
            "second-admin",
            f"/api/v1/disputes/{dispute.pk}/decision/",
            decision,
        )

        self.assertEqual(self_review.status_code, 403)
        self.assertEqual(
            self_review.json()["error"]["code"], "approval_forbidden"
        )
        self.assertEqual(resolved.status_code, 200, resolved.content)
        dispute.refresh_from_db()
        self.assertEqual(dispute.status, DisputeCase.Status.RESOLVED)
        self.assertEqual(dispute.resolved_by.get_username(), "second-admin")

    def test_housemaster_cannot_decide_dispute_and_invalid_decision_is_rejected(self):
        dispute = DisputeCase.objects.create(
            student=self.student_a,
            category=DisputeCase.Category.OTHER,
            details="Review an operational record.",
            raised_by=self.admin,
        )
        forbidden = self._post(
            "hm-a",
            f"/api/v1/disputes/{dispute.pk}/decision/",
            {"status": DisputeCase.Status.UNDER_REVIEW},
        )
        invalid = self._post(
            "second-admin",
            f"/api/v1/disputes/{dispute.pk}/decision/",
            {
                "status": DisputeCase.Status.RESOLVED,
                "outcome": DisputeCase.Outcome.UPHELD,
            },
        )

        self.assertEqual(forbidden.status_code, 403)
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("decision_notes", invalid.json()["error"]["fields"])
        dispute.refresh_from_db()
        self.assertEqual(dispute.status, DisputeCase.Status.OPEN)

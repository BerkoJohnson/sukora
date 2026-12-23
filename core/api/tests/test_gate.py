import json
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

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
    Exeat,
    ExeatMovement,
    ExeatReconciliation,
    GateDutyAssignment,
    StaffRole,
)


class GateVerifyTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.house = create_house("Gate House")
        self.student = create_student(
            "GATE-001", full_name="Kojo Antwi", house=self.house
        )
        self.admin = create_staff("admin", role=StaffRole.ADMIN)
        self.gate = create_staff("gate", role=StaffRole.GATE_OFFICER)
        self.housemaster = create_staff(
            "hm", role=StaffRole.HOUSEMASTER, house=self.house
        )

        now = timezone.now()
        self.exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timedelta(hours=1),
            expected_return=now + timedelta(hours=3),
            destination="Town centre",
            reason="Dental appointment",
        )
        self.exeat.status = Exeat.Status.APPROVED
        self.exeat.approved_by_user = self.admin
        self.exeat.save()

    def _post(self, username, code):
        token = token_from(login(self.client, username))
        return self.client.post(
            "/api/v1/gate/verify/",
            data=json.dumps({"code": code}),
            content_type="application/json",
            **auth(token),
        )

    def test_qr_scan_returns_student_and_active_pass(self):
        response = self._post("gate", str(self.student.public_token))
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertEqual(data["match"], "student")
        self.assertEqual(data["student"]["admission_no"], "GATE-001")
        self.assertEqual(data["exeat"]["exeat_number"], self.exeat.exeat_number)
        self.assertEqual(data["movement_state"], "awaiting_departure")
        self.assertTrue(data["can_depart"])
        self.assertFalse(data["can_return"])
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.STUDENT_SCAN,
                target_id=str(self.student.pk),
            ).exists()
        )

    def test_gate_overview_reports_presence_queue_and_movement(self):
        token = token_from(login(self.client, "gate"))
        url = "/api/v1/gate/overview/"

        before_departure = self.client.get(url, **auth(token))

        self.assertEqual(before_departure.status_code, 200, before_departure.content)
        before_data = before_departure.json()["data"]
        self.assertEqual(before_data["summary"]["total_boarders"], 1)
        self.assertEqual(before_data["summary"]["awaiting_departure"], 1)
        self.assertEqual(before_data["summary"]["currently_out"], 0)
        self.assertIsNone(before_data["current_duty"])

        ExeatMovement.objects.create(
            exeat=self.exeat,
            actual_departure=timezone.now(),
            departure_recorded_by_user=self.gate,
        )
        after_departure = self.client.get(url, **auth(token))
        after_data = after_departure.json()["data"]

        self.assertEqual(after_data["summary"]["currently_out"], 1)
        self.assertEqual(after_data["summary"]["in_campus"], 0)
        self.assertEqual(after_data["summary"]["awaiting_departure"], 0)
        self.assertEqual(after_data["active_out"]["pagination"]["total"], 1)
        self.assertEqual(
            after_data["active_out"]["items"][0]["exeat_number"],
            self.exeat.exeat_number,
        )
        self.assertEqual(after_data["recent_movements"]["pagination"]["total"], 1)

    def test_gate_overview_includes_the_officers_current_shift(self):
        now = timezone.now()
        assignment = GateDutyAssignment.objects.create(
            user=self.gate,
            approved_by=self.admin,
            gate_name="Main Gate",
            starts_at=now - timedelta(minutes=10),
            ends_at=now + timedelta(hours=2),
        )
        token = token_from(login(self.client, "gate"))

        response = self.client.get("/api/v1/gate/overview/", **auth(token))

        self.assertEqual(response.status_code, 200, response.content)
        current_duty = response.json()["data"]["current_duty"]
        self.assertEqual(current_duty["id"], str(assignment.pk))
        self.assertEqual(current_duty["gate_name"], "Main Gate")
        self.assertTrue(current_duty["is_active"])

    @patch(
        "core.services.operational.gate_duty_enforcement_enabled",
        return_value=True,
    )
    def test_gate_officer_can_verify_without_active_duty(self, _enforcement_enabled):
        response = self._post("gate", str(self.student.public_token))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["data"]["match"], "student")

    @patch(
        "core.services.operational.gate_duty_enforcement_enabled",
        return_value=True,
    )
    def test_admin_can_depart_without_active_duty(self, _enforcement_enabled):
        token = token_from(login(self.client, "admin"))
        response = self.client.post(
            "/api/v1/gate/depart/",
            data=json.dumps({"exeat_id": str(self.exeat.pk)}),
            content_type="application/json",
            **auth(token),
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()["data"]["recorded"])

    def test_scanned_public_url_is_resolved_locally(self):
        code = (
            f"https://school.example/verify/student/{self.student.public_token}/"
        )
        response = self._post("gate", code)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["student"]["id"], str(self.student.pk))

    def test_exeat_number_scan(self):
        response = self._post("gate", self.exeat.exeat_number)
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(data["match"], "exeat_number")
        self.assertEqual(data["exeat"]["id"], str(self.exeat.pk))
        self.assertTrue(data["can_depart"])

    def test_admission_number_scan(self):
        response = self._post("gate", "GATE-001")
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(data["match"], "student")
        self.assertEqual(data["student"]["full_name"], "Kojo Antwi")

    def test_index_number_scan(self):
        response = self._post("gate", self.student.index_number)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["student"]["id"], str(self.student.pk))

    def test_student_out_can_return(self):
        ExeatMovement.objects.create(
            exeat=self.exeat,
            actual_departure=timezone.now() - timedelta(minutes=20),
            departure_recorded_by="Gate Officer",
        )
        response = self._post("gate", str(self.student.public_token))
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(data["movement_state"], "out")
        self.assertFalse(data["can_depart"])
        self.assertTrue(data["can_return"])

    def test_reconciled_student_out_can_return(self):
        ExeatReconciliation.objects.create(
            exeat=self.exeat,
            outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
            actual_departure=timezone.now() - timedelta(minutes=20),
            reason="Gate departure scan was missed",
            reconciled_by=self.admin,
        )

        response = self._post("gate", str(self.student.public_token))

        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(data["movement_state"], "out")
        self.assertFalse(data["can_depart"])
        self.assertTrue(data["can_return"])

    def test_unknown_code_returns_no_match(self):
        response = self._post("gate", "ZZZ-000")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["match"], "none")
        self.assertIsNone(response.json()["data"]["student"])

    def test_housemaster_cannot_use_gate_endpoint(self):
        response = self._post("hm", "GATE-001")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "role_forbidden")

    def test_expired_qr_code_is_rejected(self):
        self.student.public_token_expires_at = timezone.now() - timedelta(days=1)
        self.student.save(update_fields=["public_token_expires_at"])
        response = self._post("gate", str(self.student.public_token))
        self.assertEqual(response.status_code, 410)
        self.assertEqual(response.json()["error"]["code"], "qr_expired")

    def test_pending_pass_is_shown_but_cannot_depart(self):
        pending = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.WEEKEND,
            expected_departure=timezone.now() + timedelta(hours=2),
            expected_return=timezone.now() + timedelta(hours=8),
            destination="Home",
            reason="Family weekend",
        )
        response = self._post("gate", pending.exeat_number)
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertFalse(data["can_depart"])
        self.assertTrue(any("pending" in w.lower() for w in data["warnings"]))

    def test_expired_unused_pass_cannot_depart(self):
        now = timezone.now()
        Exeat.objects.filter(pk=self.exeat.pk).update(
            expected_departure=now - timedelta(days=2),
            expected_return=now - timedelta(days=1),
        )

        response = self._post("gate", self.exeat.exeat_number)
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertFalse(data["can_depart"])
        self.assertIn(
            "Pass expired. Ask the housemaster to reschedule it.", data["warnings"]
        )
        self.assertNotIn("This pass is overdue.", data["warnings"])

        token = token_from(login(self.client, "gate"))
        depart_response = self.client.post(
            "/api/v1/gate/depart/",
            data=json.dumps({"exeat_id": str(self.exeat.pk)}),
            content_type="application/json",
            **auth(token),
        )
        self.assertEqual(depart_response.status_code, 409, depart_response.content)
        error = depart_response.json()["error"]
        self.assertEqual(error["code"], "gate_state_error")
        self.assertIn("Pass expired", error["message"])
        self.assertFalse(
            ExeatMovement.objects.filter(
                exeat=self.exeat, actual_departure__isnull=False
            ).exists()
        )

    def test_overdue_student_can_still_return(self):
        now = timezone.now()
        ExeatMovement.objects.update_or_create(
            exeat=self.exeat, defaults={"actual_departure": now - timedelta(days=2)}
        )
        Exeat.objects.filter(pk=self.exeat.pk).update(
            expected_departure=now - timedelta(days=2),
            expected_return=now - timedelta(days=1),
        )

        data = self._post("gate", self.exeat.exeat_number).json()["data"]
        self.assertFalse(data["can_depart"])
        self.assertTrue(data["can_return"])
        self.assertIn("This pass is overdue.", data["warnings"])

    def test_pass_within_gate_departure_grace_is_active_and_can_depart(self):
        now = timezone.now()
        student = create_student(
            "GATE-GRACE-001", full_name="Grace Mensah", house=self.house
        )
        exeat = Exeat.objects.create(
            student=student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timedelta(minutes=10),
            expected_return=now + timedelta(hours=3),
            destination="Town",
            reason="Grace window visit",
        )
        exeat.status = Exeat.Status.APPROVED
        exeat.approved_by_user = self.admin
        exeat.save()

        qr_response = self._post("gate", str(student.public_token))
        self.assertEqual(qr_response.status_code, 200, qr_response.content)
        qr_data = qr_response.json()["data"]
        self.assertEqual(qr_data["match"], "student")
        self.assertIsNotNone(qr_data["exeat"])
        self.assertEqual(qr_data["exeat"]["exeat_number"], exeat.exeat_number)
        self.assertTrue(qr_data["can_depart"])
        self.assertFalse(
            any("Departure opens at" in w for w in qr_data["warnings"])
        )

        exact_response = self._post("gate", exeat.exeat_number)
        self.assertEqual(exact_response.status_code, 200)
        self.assertTrue(exact_response.json()["data"]["can_depart"])

        token = token_from(login(self.client, "gate"))
        depart_response = self.client.post(
            "/api/v1/gate/depart/",
            data=json.dumps({"exeat_id": str(exeat.pk)}),
            content_type="application/json",
            **auth(token),
        )
        self.assertEqual(depart_response.status_code, 200, depart_response.content)
        self.assertTrue(depart_response.json()["data"]["recorded"])

    def test_pass_outside_gate_departure_grace_cannot_depart(self):
        now = timezone.now()
        student = create_student(
            "GATE-GRACE-002", full_name="Scheduled Mensah", house=self.house
        )
        exeat = Exeat.objects.create(
            student=student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timedelta(minutes=45),
            expected_return=now + timedelta(hours=3),
            destination="Town",
            reason="Scheduled later",
        )
        exeat.status = Exeat.Status.APPROVED
        exeat.approved_by_user = self.admin
        exeat.save()

        exact_response = self._post("gate", exeat.exeat_number)
        self.assertEqual(exact_response.status_code, 200)
        exact_data = exact_response.json()["data"]
        self.assertFalse(exact_data["can_depart"])
        self.assertTrue(
            any("Departure opens at" in w for w in exact_data["warnings"])
        )

        qr_response = self._post("gate", str(student.public_token))
        self.assertEqual(qr_response.status_code, 200)
        qr_data = qr_response.json()["data"]
        self.assertIsNone(qr_data["exeat"])
        self.assertFalse(qr_data["can_depart"])

        token = token_from(login(self.client, "gate"))
        depart_response = self.client.post(
            "/api/v1/gate/depart/",
            data=json.dumps({"exeat_id": str(exeat.pk)}),
            content_type="application/json",
            **auth(token),
        )
        self.assertEqual(depart_response.status_code, 409)
        self.assertEqual(
            depart_response.json()["error"]["code"], "gate_state_error"
        )

    def test_missing_code_returns_validation_error(self):
        token = token_from(login(self.client, "gate"))
        response = self.client.post(
            "/api/v1/gate/verify/",
            data=json.dumps({}),
            content_type="application/json",
            **auth(token),
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("code", response.json()["error"]["fields"])

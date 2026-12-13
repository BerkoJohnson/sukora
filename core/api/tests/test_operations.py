import json
from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase, override_settings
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
    DormitoryCapacityException,
    Exeat,
    GateDutyAssignment,
    LateReturnIncident,
    StaffRole,
)


@override_settings(TENANCY_ENABLED=False)
class GateDutyAndLateReturnApiTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.house_a = create_house("House A")
        self.house_b = create_house("House B")
        self.student_a = create_student("OPS-A-001", house=self.house_a)
        self.student_b = create_student("OPS-B-001", house=self.house_b)
        self.admin = create_staff("admin", role=StaffRole.ADMIN)
        self.domestic = create_staff(
            "domestic", role=StaffRole.DOMESTIC_HEAD
        )
        self.senior = create_staff(
            "senior", role=StaffRole.SENIOR_HOUSEMASTER
        )
        self.gate_officer = create_staff("gate-officer", role=StaffRole.GATE_OFFICER)
        self.gate_officer.is_staff = True
        self.gate_officer.save(update_fields=["is_staff"])
        self.housemaster = create_staff(
            "hm-a", role=StaffRole.HOUSEMASTER, house=self.house_a
        )
        create_staff("hm-b", role=StaffRole.HOUSEMASTER, house=self.house_b)

        self.exeat_a = self._create_exeat(self.student_a)
        self.exeat_b = self._create_exeat(self.student_b)
        self.incident_a = LateReturnIncident.objects.create(
            exeat=self.exeat_a,
            student=self.student_a,
            expected_return=self.exeat_a.expected_return,
            actual_return=self.exeat_a.expected_return + timedelta(minutes=45),
            summary="Returned after the scheduled time.",
        )
        self.incident_b = LateReturnIncident.objects.create(
            exeat=self.exeat_b,
            student=self.student_b,
            expected_return=self.exeat_b.expected_return,
            actual_return=self.exeat_b.expected_return + timedelta(minutes=30),
            summary="Returned after the scheduled time.",
        )

    def _create_exeat(self, student):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timedelta(hours=4),
            expected_return=now - timedelta(hours=1),
            destination="Town centre",
            reason="Appointment",
        )
        exeat.status = Exeat.Status.APPROVED
        exeat.approved_by_user = self.admin
        exeat.save()
        return exeat

    def _token(self, username):
        return token_from(login(self.client, username))

    def _post(self, username, path, payload, **headers):
        return self.client.post(
            path,
            data=json.dumps(payload),
            content_type="application/json",
            **auth(self._token(username)),
            **headers,
        )

    def test_admin_can_create_gate_duty_and_audit_approver(self):
        starts_at = timezone.now() + timedelta(minutes=5)
        ends_at = starts_at + timedelta(hours=4)
        token = self._token("admin")
        payload = {
            "user": str(self.gate_officer.pk),
            "gate_name": "North Gate",
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
            "is_temporary": True,
            "reason": "Covering the evening shift.",
        }
        response = self.client.post(
            "/api/v1/gate/duty-assignments/",
            data=json.dumps(payload),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="north-gate-shift",
        )

        self.assertEqual(response.status_code, 201, response.content)
        assignment = GateDutyAssignment.objects.get()
        self.assertEqual(assignment.approved_by, self.admin)
        self.assertEqual(assignment.user, self.gate_officer)
        self.assertEqual(response.json()["data"]["gate_name"], "North Gate")
        event = AuditEvent.objects.get(
            action=AuditEvent.Action.GATE_DUTY_CHANGED,
            target_id=str(assignment.pk),
        )
        self.assertEqual(event.actor, self.admin)

        replay = self.client.post(
            "/api/v1/gate/duty-assignments/",
            data=json.dumps(payload),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="north-gate-shift",
        )
        self.assertEqual(replay.status_code, 201)
        self.assertEqual(replay["Idempotent-Replayed"], "true")
        self.assertEqual(GateDutyAssignment.objects.count(), 1)

    def test_gate_duty_assignment_rejects_an_overlapping_shift(self):
        starts_at = timezone.now() + timedelta(hours=1)
        GateDutyAssignment.objects.create(
            user=self.gate_officer,
            gate_name="Main Gate",
            starts_at=starts_at,
            ends_at=starts_at + timedelta(hours=3),
            approved_by=self.admin,
        )
        response = self._post(
            "admin",
            "/api/v1/gate/duty-assignments/",
            {
                "user": str(self.gate_officer.pk),
                "gate_name": "North Gate",
                "starts_at": (starts_at + timedelta(minutes=30)).isoformat(),
                "ends_at": (starts_at + timedelta(hours=4)).isoformat(),
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("starts_at", response.json()["error"]["fields"])
        self.assertEqual(GateDutyAssignment.objects.count(), 1)

    def test_only_admin_and_senior_can_manage_gate_duty(self):
        for role_username in ("gate-officer", "senior"):
            response = self._post(
                role_username,
                "/api/v1/gate/duty-assignments/",
                {},
            )
            self.assertEqual(response.status_code, 403)
            listing = self.client.get(
                "/api/v1/gate/duty-assignments/",
                **auth(self._token(role_username)),
            )
            self.assertEqual(listing.status_code, 403)

    def test_gate_duty_cancel_is_audited_and_idempotent(self):
        assignment = GateDutyAssignment.objects.create(
            user=self.gate_officer,
            gate_name="Main Gate",
            starts_at=timezone.now() - timedelta(minutes=5),
            ends_at=timezone.now() + timedelta(hours=3),
            approved_by=self.admin,
        )
        token = self._token("admin")
        response = self.client.post(
            f"/api/v1/gate/duty-assignments/{assignment.pk}/cancel/",
            data=json.dumps({}),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="cancel-gate-duty",
        )
        self.assertEqual(response.status_code, 200, response.content)
        assignment.refresh_from_db()
        self.assertIsNotNone(assignment.cancelled_at)
        self.assertEqual(assignment.cancelled_by, self.admin)

        replay = self.client.post(
            f"/api/v1/gate/duty-assignments/{assignment.pk}/cancel/",
            data=json.dumps({}),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="cancel-gate-duty",
        )
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay["Idempotent-Replayed"], "true")
        self.assertEqual(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.GATE_DUTY_CHANGED,
                target_id=str(assignment.pk),
            ).count(),
            1,
        )

    def test_capacity_exception_create_is_audited_and_idempotent(self):
        starts_at = timezone.now() - timedelta(minutes=5)
        ends_at = starts_at + timedelta(days=1)
        payload = {
            "dormitory": str(self.student_a.dormitory_id),
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
            "additional_capacity": 2,
            "reason": "Temporary overflow while a room is repaired.",
        }
        token = self._token("domestic")
        response = self.client.post(
            "/api/v1/operations/capacity-exceptions/",
            data=json.dumps(payload),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="capacity-exception-a1",
        )

        self.assertEqual(response.status_code, 201, response.content)
        exception = DormitoryCapacityException.objects.get()
        self.assertEqual(exception.approved_by, self.domestic)
        self.assertEqual(exception.dormitory_id, self.student_a.dormitory_id)
        self.assertTrue(response.json()["data"]["is_active"])
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.DORMITORY_CAPACITY_EXCEPTION,
                target_id=str(exception.pk),
            ).exists()
        )

        replay = self.client.post(
            "/api/v1/operations/capacity-exceptions/",
            data=json.dumps(payload),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="capacity-exception-a1",
        )
        self.assertEqual(replay.status_code, 201)
        self.assertEqual(replay["Idempotent-Replayed"], "true")
        self.assertEqual(DormitoryCapacityException.objects.count(), 1)

    def test_capacity_exception_list_filters_active_and_upcoming(self):
        now = timezone.now()
        active = DormitoryCapacityException.objects.create(
            dormitory=self.student_a.dormitory,
            approved_by=self.domestic,
            reason="Active temporary capacity.",
            starts_at=now - timedelta(minutes=5),
            ends_at=now + timedelta(hours=2),
            additional_capacity=1,
        )
        upcoming = DormitoryCapacityException.objects.create(
            dormitory=self.student_b.dormitory,
            approved_by=self.domestic,
            reason="Upcoming temporary capacity.",
            starts_at=now + timedelta(days=1),
            ends_at=now + timedelta(days=2),
            additional_capacity=1,
        )
        active_response = self.client.get(
            "/api/v1/operations/capacity-exceptions/?status=active",
            **auth(self._token("admin")),
        )
        self.assertEqual(active_response.status_code, 200)
        self.assertEqual(active_response.json()["pagination"]["total"], 1)
        self.assertEqual(
            active_response.json()["data"][0]["id"], str(active.pk)
        )

        upcoming_response = self.client.get(
            "/api/v1/operations/capacity-exceptions/?status=upcoming",
            **auth(self._token("admin")),
        )
        self.assertEqual(upcoming_response.status_code, 200)
        self.assertEqual(upcoming_response.json()["pagination"]["total"], 1)
        self.assertEqual(
            upcoming_response.json()["data"][0]["id"], str(upcoming.pk)
        )

    def test_capacity_exception_rejects_long_or_overlapping_periods(self):
        starts_at = timezone.now() + timedelta(days=1)
        first = DormitoryCapacityException.objects.create(
            dormitory=self.student_a.dormitory,
            approved_by=self.domestic,
            reason="Scheduled repair.",
            starts_at=starts_at,
            ends_at=starts_at + timedelta(days=2),
            additional_capacity=1,
        )
        long_response = self._post(
            "admin",
            "/api/v1/operations/capacity-exceptions/",
            {
                "dormitory": str(self.student_a.dormitory_id),
                "starts_at": (starts_at + timedelta(days=4)).isoformat(),
                "ends_at": (starts_at + timedelta(days=12)).isoformat(),
                "additional_capacity": 1,
                "reason": "Long exception.",
            },
        )
        self.assertEqual(long_response.status_code, 400)
        self.assertIn("ends_at", long_response.json()["error"]["fields"])

        overlap_response = self._post(
            "admin",
            "/api/v1/operations/capacity-exceptions/",
            {
                "dormitory": str(self.student_a.dormitory_id),
                "starts_at": (starts_at + timedelta(minutes=30)).isoformat(),
                "ends_at": (starts_at + timedelta(days=1)).isoformat(),
                "additional_capacity": 1,
                "reason": "Overlapping exception.",
            },
        )
        self.assertEqual(overlap_response.status_code, 400)
        self.assertIn("starts_at", overlap_response.json()["error"]["fields"])
        self.assertEqual(
            DormitoryCapacityException.objects.filter(
                dormitory=first.dormitory
            ).count(),
            1,
        )

    def test_capacity_exceptions_are_admin_and_senior_only(self):
        for role_username in ("hm-a", "senior"):
            response = self._post(
                role_username,
                "/api/v1/operations/capacity-exceptions/",
                {},
            )
            self.assertEqual(response.status_code, 403)
            listing = self.client.get(
                "/api/v1/operations/capacity-exceptions/",
                **auth(self._token(role_username)),
            )
            self.assertEqual(listing.status_code, 403)
        domestic_listing = self.client.get(
            "/api/v1/operations/capacity-exceptions/",
            **auth(self._token("domestic")),
        )
        self.assertEqual(domestic_listing.status_code, 200)

    def test_late_return_list_is_house_scoped_and_status_filterable(self):
        response = self.client.get(
            "/api/v1/late-returns/",
            **auth(self._token("hm-a")),
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["pagination"]["total"], 1)
        self.assertEqual(
            response.json()["data"][0]["student"]["id"], str(self.student_a.pk)
        )

        all_incidents = self.client.get(
            "/api/v1/late-returns/?status=all",
            **auth(self._token("admin")),
        )
        self.assertEqual(all_incidents.json()["pagination"]["total"], 2)

        invalid_filter = self.client.get(
            "/api/v1/late-returns/?status=unknown",
            **auth(self._token("admin")),
        )
        self.assertEqual(invalid_filter.status_code, 400)

    def test_housemaster_cannot_read_or_resolve_another_houses_incident(self):
        detail = self.client.get(
            f"/api/v1/late-returns/{self.incident_b.pk}/",
            **auth(self._token("hm-a")),
        )
        self.assertEqual(detail.status_code, 404)

        resolution = self._post(
            "hm-a",
            f"/api/v1/late-returns/{self.incident_b.pk}/resolve/",
            {
                "status": LateReturnIncident.Status.RESOLVED,
                "resolution": "Reviewed the return details.",
            },
        )
        self.assertEqual(resolution.status_code, 404)
        self.incident_b.refresh_from_db()
        self.assertEqual(self.incident_b.status, LateReturnIncident.Status.OPEN)

    def test_late_return_resolution_uses_service_and_is_idempotent(self):
        payload = {
            "status": LateReturnIncident.Status.RESOLVED,
            "resolution": "Confirmed the return time with the duty officer.",
        }
        token = self._token("hm-a")
        response = self.client.post(
            f"/api/v1/late-returns/{self.incident_a.pk}/resolve/",
            data=json.dumps(payload),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="resolve-late-return",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.incident_a.refresh_from_db()
        self.assertEqual(self.incident_a.status, LateReturnIncident.Status.RESOLVED)
        self.assertEqual(self.incident_a.resolved_by, self.housemaster)
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.LATE_RETURN_UPDATED,
                target_id=str(self.incident_a.pk),
            ).exists()
        )

        replay = self.client.post(
            f"/api/v1/late-returns/{self.incident_a.pk}/resolve/",
            data=json.dumps(payload),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="resolve-late-return",
        )
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay["Idempotent-Replayed"], "true")

    def test_late_return_resolution_requires_an_outcome(self):
        response = self._post(
            "hm-a",
            f"/api/v1/late-returns/{self.incident_a.pk}/resolve/",
            {"status": LateReturnIncident.Status.CLOSED, "resolution": " "},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("resolution", response.json()["error"]["fields"])
        self.incident_a.refresh_from_db()
        self.assertEqual(self.incident_a.status, LateReturnIncident.Status.OPEN)

"""The app follows the website's rules for students who leave and return (D22)."""

import json
import uuid
from datetime import timedelta

from core.api.tests.factories import auth, create_staff, login, token_from
from core.models import Campus, StaffRole, Student, StudentStatusRequest
from core.test_student_status import (
    Enrollment,
    Kind,
    Reason,
    Status,
    StudentStatusTestCase,
)

REQUESTS = "/api/v1/students/status-requests/"


class StudentStatusApiTests(StudentStatusTestCase):
    def setUp(self):
        super().setUp()
        self.tokens = {}
        self.student_path = f"/api/v1/students/{self.student.pk}/status-requests/"

    def headers(self, user):
        if user.pk not in self.tokens:
            self.tokens[user.pk] = token_from(login(self.client, user.username))
        return auth(self.tokens[user.pk])

    def fetch(self, user, path, expected=200):
        response = self.client.get(path, **self.headers(user))
        self.assertEqual(response.status_code, expected, response.content)
        return response.json().get("data")

    def send(self, user, path, payload, expected=200, **extra):
        response = self.client.post(
            path,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers(user),
            **extra,
        )
        self.assertEqual(response.status_code, expected, response.content)
        body = response.json()
        return body["data"] if expected < 400 else body["error"]

    def transfer(self, **changes):
        return {
            "kind": Kind.TRANSFER_OUT,
            "reason": Reason.RELOCATION,
            "effective_on": self.today.isoformat(),
            "destination_school": "Aburi Girls SHS",
            **changes,
        }

    def decide(self, user, status_request, action, expected=200, **payload):
        return self.send(
            user,
            f"{REQUESTS}{status_request.pk}/decision/",
            {"action": action, **payload},
            expected,
        )

    def test_a_transfer_from_request_to_outcome(self):
        options = self.fetch(self.senior, self.student_path)
        self.assertEqual(
            [kind["value"] for kind in options["kinds"]],
            [Kind.TRANSFER_OUT, Kind.WITHDRAWAL],
        )
        self.assertNotIn(
            Reason.RETURNING, [reason["value"] for reason in options["reasons"]]
        )

        made = self.send(self.senior, self.student_path, self.transfer(), 201)
        self.assertEqual(made["status"], Status.PENDING)
        self.assertFalse(made["can_finalise"])
        self.assertTrue(made["can_cancel"])
        self.assertEqual(
            [row["id"] for row in self.fetch(self.admin, REQUESTS)], [made["id"]]
        )

        done = self.send(
            self.admin, f"{REQUESTS}{made['id']}/decision/", {"action": "finalise"}
        )
        self.assertEqual(done["status"], Status.COMPLETED)
        self.assertEqual(done["student"]["status"], Enrollment.TRANSFERRED)
        self.assertEqual(self.fetch(self.admin, REQUESTS), [])
        self.assertEqual(len(self.fetch(self.admin, f"{REQUESTS}?status=all")), 1)
        self.fetch(self.admin, f"{REQUESTS}?status=nonsense", 400)

    def test_a_student_returns(self):
        self.assertEqual(self.fetch(self.senior, "/api/v1/students/former/"), [])
        self.leave()
        found = self.fetch(self.senior, "/api/v1/students/former/?q=stat-001")
        self.assertEqual([row["id"] for row in found], [str(self.student.pk)])
        made = self.send(
            self.admin,
            self.student_path,
            {
                "kind": Kind.READMISSION,
                "reason": Reason.RETURNING,
                "effective_on": self.today.isoformat(),
            },
            201,
        )
        options = made["placement_options"]
        self.assertIn(str(self.room.pk), [room["id"] for room in options["rooms"]])
        path = f"{REQUESTS}{made['id']}/decision/"
        place = {
            "action": "finalise",
            "class_group_id": str(self.class_group.pk),
            "residency": Student.ResidencyStatus.BOARDING,
            "room_id": str(self.room.pk),
            "bed_number": 1,
        }
        error = self.send(self.admin, path, {**place, "class_group_id": None}, 400)
        self.assertIn("class_group_id", error["fields"])
        self.make_student("STAT-003", bed_number=1)
        self.assertTrue(self.send(self.admin, path, place, 400)["fields"])
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, Enrollment.TRANSFERRED)

        self.send(self.admin, path, {**place, "bed_number": 2})
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, Enrollment.ENROLLED)
        self.assertEqual(self.student.dormitory, self.dormitory)
        self.assertEqual(self.student.bed_number, 2)

    def test_mistakes_are_explained(self):
        error = self.send(
            self.senior, self.student_path, self.transfer(destination_school=""), 400
        )
        self.assertIn("destination_school", error["fields"])
        error = self.send(
            self.senior, self.student_path, self.transfer(kind=Kind.READMISSION), 400
        )
        self.assertIn("kind", error["fields"])
        self.assertFalse(StudentStatusRequest.objects.exists())

        status_request = self.open_request()
        error = self.send(self.senior, self.student_path, self.transfer(), 409)
        self.assertEqual(error["code"], "request_pending")
        self.assertIn("action", self.decide(self.admin, status_request, "x", 400)["fields"])
        self.decide(self.admin, status_request, "reject", 400)
        self.decide(self.admin, status_request, "reject", note="Family changed plans.")
        self.decide(self.admin, status_request, "finalise", 409)

    def test_a_student_who_cannot_leave_yet(self):
        self.make_exeat()
        status_request = self.open_request()
        detail = self.fetch(self.admin, f"{REQUESTS}{status_request.pk}/")
        self.assertEqual(len(detail["blockers"]), 1)
        self.decide(self.admin, status_request, "finalise", 400)
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, Enrollment.ENROLLED)

    def test_a_future_date_must_arrive_first(self):
        later = self.open_request(effective_on=self.today + timedelta(days=2))
        self.decide(self.admin, later, "finalise", 400)

    def test_the_headmaster_has_the_final_say(self):
        head = create_staff("status-head", role=StaffRole.HEADMASTER)
        status_request = self.open_request()
        for action in ("finalise", "reject", "cancel"):
            self.decide(self.admin, status_request, action, 403, note="No")
        self.assertEqual(
            self.fetch(self.admin, f"{REQUESTS}{status_request.pk}/")["can_finalise"],
            False,
        )
        self.decide(head, status_request, "finalise")

    def test_the_person_who_asked_can_cancel_but_not_decide(self):
        status_request = self.open_request()
        self.decide(self.senior, status_request, "finalise", 403)
        self.decide(self.senior, status_request, "cancel")
        status_request.refresh_from_db()
        self.assertEqual(status_request.status, Status.CANCELLED)

    def test_other_staff_are_refused(self):
        status_request = self.open_request()
        for role, extra in (
            (StaffRole.HOUSEMASTER, {"house": self.house}),
            (StaffRole.TEACHER, {}),
            (StaffRole.GATE_OFFICER, {}),
            (StaffRole.MEDICAL, {}),
        ):
            with self.subTest(role):
                user = create_staff(f"refused-{role.lower()}", role=role, **extra)
                self.fetch(user, REQUESTS, 403)
                self.fetch(user, "/api/v1/students/former/", 403)
                self.fetch(user, self.student_path, 403)
                self.decide(user, status_request, "cancel", 403)
        self.assertEqual(self.client.get(REQUESTS).status_code, 401)

    def test_staff_reach_only_their_own_campus(self):
        north, south = (Campus.objects.create(name=n, code=n[0]) for n in ("North", "South"))
        Student.objects.filter(pk=self.student.pk).update(campus=north)
        status_request = self.open_request()
        self.senior.profile.campus = south
        self.senior.profile.save()
        self.assertEqual(self.fetch(self.senior, REQUESTS), [])
        self.fetch(self.senior, f"{REQUESTS}{status_request.pk}/", 404)
        self.fetch(self.senior, self.student_path, 404)
        self.decide(self.senior, status_request, "cancel", 404)
        self.fetch(self.admin, f"{REQUESTS}{uuid.uuid4()}/", 404)

    def test_a_repeated_tap_makes_one_request(self):
        key = {"HTTP_IDEMPOTENCY_KEY": "tap-1"}
        first = self.send(self.senior, self.student_path, self.transfer(), 201, **key)
        again = self.send(self.senior, self.student_path, self.transfer(), 201, **key)
        self.assertEqual(first["id"], again["id"])
        self.assertEqual(StudentStatusRequest.objects.count(), 1)

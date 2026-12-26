import json
from datetime import date
from unittest.mock import patch

from django.core.cache import cache
from django.core.exceptions import ValidationError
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
    AcademicTerm,
    AcademicYear,
    AuditEvent,
    Dormitory,
    DisciplinaryRecord,
    Exeat,
    RollCallAbsenceFollowUp,
    RollCallEntry,
    RollCallSession,
    StaffRole,
)


class RollCallApiTests(TestCase):
    def setUp(self):
        cache.clear()
        # Created before create_school(): the factory only supplies a calendar
        # when none is active, so these dates stay the ones the records use.
        year = AcademicYear.objects.create(
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
            is_current=True,
        )
        AcademicTerm.objects.create(
            academic_year=year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
            is_current=True,
        )
        create_school()
        self.house = create_house("Unity House")
        self.other_house = create_house("Other House")
        self.student_one = create_student(
            "RC-001", full_name="Akosua Danso", house=self.house
        )
        self.student_two = create_student(
            "RC-002", full_name="Kwame Asare", house=self.house
        )
        self.other_student = create_student(
            "RC-003", full_name="Yaa Owusu", house=self.other_house, gender="female"
        )
        self.house_dormitory = self.student_one.dormitory
        self.other_dormitory = self.other_student.dormitory
        self.admin = create_staff("admin", role=StaffRole.ADMIN)
        self.senior = create_staff(
            "senior", role=StaffRole.SENIOR_HOUSEMASTER, senior=True
        )
        self.hm = create_staff("hm", role=StaffRole.HOUSEMASTER, house=self.house)
        self.co_hm = create_staff(
            "co-hm", role=StaffRole.HOUSEMASTER, house=self.house
        )
        self.other_hm = create_staff(
            "other-hm", role=StaffRole.HOUSEMASTER, house=self.other_house
        )
        self.tutor = create_staff(
            "tutor", role=StaffRole.HOUSE_TUTOR, house=self.house
        )
        self.hm.profile.roll_call_dormitories.add(self.house_dormitory)
        self.co_hm.profile.roll_call_dormitories.add(self.house_dormitory)
        self.tutor.profile.roll_call_dormitories.add(self.house_dormitory)
        self.other_hm.profile.roll_call_dormitories.add(self.other_dormitory)
        self.gate = create_staff("gate", role=StaffRole.GATE_OFFICER)

    def _post(self, username, path, payload=None):
        token = token_from(login(self.client, username))
        if path == "/api/v1/roll-call/sessions/":
            with patch("core.api.views.roll_call.validate_roll_call_start_time"):
                return self.client.post(
                    path,
                    data=json.dumps(payload or {}),
                    content_type="application/json",
                    **auth(token),
                )
        return self.client.post(
            path,
            data=json.dumps(payload or {}),
            content_type="application/json",
            **auth(token),
        )

    def _get(self, username, path):
        token = token_from(login(self.client, username))
        return self.client.get(path, **auth(token))

    def _start(self, username="hm", **overrides):
        dormitory = (
            self.other_dormitory if username == "other-hm" else self.house_dormitory
        )
        payload = {
            "session_type": RollCallSession.SessionType.EVENING,
            "dormitory_id": str(dormitory.pk),
        }
        payload.update(overrides)
        response = self._post(username, "/api/v1/roll-call/sessions/", payload)
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()["data"]

    def test_cross_interface_same_payload_retry_does_not_apply_mark_twice(self):
        session = self._start()
        entry_payload = session["entries"][0]
        entry = RollCallEntry.objects.get(pk=entry_payload["id"])
        token = token_from(login(self.client, "hm"))

        api_response = self.client.post(
            f"/api/v1/roll-call/sessions/{session['id']}/entries/{entry.pk}/",
            data=json.dumps({"status": RollCallEntry.Status.ABSENT}),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="cross-interface-roll-call-key",
            **auth(token),
        )
        self.assertEqual(api_response.status_code, 200)

        self.client.force_login(self.hm)
        web_response = self.client.post(
            f"/operations/roll-call/entry/{entry.pk}/",
            {"status": RollCallEntry.Status.ABSENT},
            HTTP_IDEMPOTENCY_KEY="cross-interface-roll-call-key",
        )
        entry.refresh_from_db()
        self.assertEqual(entry.status, RollCallEntry.Status.ABSENT)
        self.assertEqual(web_response.headers.get("Idempotent-Replayed"), "true")

    def test_same_operation_key_with_changed_status_is_rejected(self):
        session = self._start()
        entry_payload = session["entries"][0]
        entry = RollCallEntry.objects.get(pk=entry_payload["id"])
        token = token_from(login(self.client, "hm"))

        first = self.client.post(
            f"/api/v1/roll-call/sessions/{session['id']}/entries/{entry.pk}/",
            data=json.dumps({"status": RollCallEntry.Status.ABSENT}),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="changed-roll-call-status",
            **auth(token),
        )
        replay = self.client.post(
            f"/api/v1/roll-call/sessions/{session['id']}/entries/{entry.pk}/",
            data=json.dumps({"status": RollCallEntry.Status.PRESENT}),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="changed-roll-call-status",
            **auth(token),
        )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(replay.status_code, 409)
        entry.refresh_from_db()
        self.assertEqual(entry.status, RollCallEntry.Status.ABSENT)

    def test_same_operation_key_with_changed_remarks_is_rejected(self):
        session = self._start()
        entry_payload = session["entries"][0]
        entry = RollCallEntry.objects.get(pk=entry_payload["id"])
        token = token_from(login(self.client, "hm"))

        first = self.client.post(
            f"/api/v1/roll-call/sessions/{session['id']}/entries/{entry.pk}/",
            data=json.dumps(
                {"status": RollCallEntry.Status.ABSENT, "remarks": "Original"}
            ),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="changed-roll-call-remarks",
            **auth(token),
        )
        replay = self.client.post(
            f"/api/v1/roll-call/sessions/{session['id']}/entries/{entry.pk}/",
            data=json.dumps(
                {"status": RollCallEntry.Status.ABSENT, "remarks": "Edited"}
            ),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="changed-roll-call-remarks",
            **auth(token),
        )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(replay.status_code, 409)

    def test_housemaster_starts_session_with_selected_dormitory_roster(self):
        data = self._start()
        self.assertEqual(data["house"]["id"], str(self.house.pk))
        self.assertEqual(data["gender"], Dormitory.GenderBlock.MALE)
        self.assertEqual(data["dormitory"]["id"], str(self.house_dormitory.pk))
        self.assertEqual(data["status"], RollCallSession.Status.IN_PROGRESS)
        self.assertEqual(len(data["entries"]), 2)
        self.assertEqual(
            {entry["student"]["admission_no"] for entry in data["entries"]},
            {"RC-001", "RC-002"},
        )
        self.assertTrue(
            all(
                entry["status"] == RollCallEntry.Status.UNMARKED
                for entry in data["entries"]
            )
        )
        self.assertEqual(data["counts"]["unmarked"], 2)

    def test_out_of_schedule_start_validation_is_returned_as_api_error(self):
        token = token_from(login(self.client, "hm"))
        with patch(
            "core.api.views.roll_call.validate_roll_call_start_time",
            side_effect=ValidationError("Evening roll call is outside its window."),
        ):
            response = self.client.post(
                "/api/v1/roll-call/sessions/",
                data=json.dumps(
                    {
                        "session_type": RollCallSession.SessionType.EVENING,
                        "dormitory_id": str(self.house_dormitory.pk),
                    }
                ),
                content_type="application/json",
                **auth(token),
            )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "validation_error")
        self.assertIn("session_type", response.json()["error"]["fields"])

    def test_same_house_can_run_separate_sessions_for_each_dormitory(self):
        create_student(
            "RC-004", full_name="Ama Boateng", house=self.house, gender="female"
        )
        second_girls_block = Dormitory.objects.create(
            house=self.house,
            name="Second Girls Block",
            gender=Dormitory.GenderBlock.FEMALE,
            capacity=50,
        )
        create_student(
            "RC-005",
            full_name="Abena Owusu",
            house=self.house,
            gender="female",
            dormitory=second_girls_block,
        )

        boys = self._start()
        self.hm.profile.roll_call_dormitories.add(second_girls_block)
        girls = self._start(dormitory_id=str(second_girls_block.pk))

        self.assertNotEqual(boys["id"], girls["id"])
        self.assertEqual(
            {entry["student"]["gender"] for entry in boys["entries"]},
            {"male"},
        )
        self.assertEqual(
            {entry["student"]["gender"] for entry in girls["entries"]},
            {"female"},
        )
        self.assertEqual(len(girls["entries"]), 1)

    def test_staff_dormitory_scope_hides_and_blocks_unassigned_dormitories(self):
        girl = create_student(
            "RC-004", full_name="Ama Boateng", house=self.house, gender="female"
        )
        girls_dormitory = girl.dormitory
        denied_start = self._post(
            "hm",
            "/api/v1/roll-call/sessions/",
            {
                "session_type": RollCallSession.SessionType.EVENING,
                "dormitory_id": str(girls_dormitory.pk),
            },
        )
        self.assertEqual(denied_start.status_code, 400)
        girls_session = self._start(
            "admin",
            dormitory_id=str(girls_dormitory.pk),
        )

        listed = self._get("hm", "/api/v1/roll-call/sessions/").json()["data"]
        self.assertEqual(listed, [])
        detail = self._get(
            "hm", f"/api/v1/roll-call/sessions/{girls_session['id']}/"
        )
        self.assertEqual(detail.status_code, 404)
        update = self._post(
            "hm",
            f"/api/v1/roll-call/sessions/{girls_session['id']}/entries/"
            f"{girls_session['entries'][0]['id']}/",
            {"status": RollCallEntry.Status.PRESENT},
        )
        self.assertEqual(update.status_code, 404)
        self.assertEqual(girls_session["entries"][0]["student"]["id"], str(girl.pk))

    def test_starting_same_slot_reuses_existing_session(self):
        first = self._start()
        response = self._post(
            "hm",
            "/api/v1/roll-call/sessions/",
            {
                "session_type": "Evening",
                "dormitory_id": str(self.house_dormitory.pk),
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()["meta"]["reused_existing"])
        self.assertEqual(response.json()["data"]["id"], first["id"])

    def test_all_staff_must_specify_a_dormitory(self):
        missing = self._post(
            "admin", "/api/v1/roll-call/sessions/", {"session_type": "Evening"}
        )
        self.assertEqual(missing.status_code, 400)
        self.assertIn("dormitory_id", missing.json()["error"]["fields"])

        response = self._post(
            "admin",
            "/api/v1/roll-call/sessions/",
            {
                "dormitory_id": str(self.other_dormitory.pk),
                "session_type": "Evening",
            },
        )
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()["data"]
        self.assertEqual(data["house"]["id"], str(self.other_house.pk))
        self.assertEqual(len(data["entries"]), 1)

    def test_tutor_can_start_only_for_assigned_dormitories(self):
        response = self._post(
            "tutor",
            "/api/v1/roll-call/sessions/",
            {
                "dormitory_id": str(self.other_dormitory.pk),
                "session_type": "Morning",
            },
        )
        self.assertEqual(response.status_code, 400)

        started = self._post(
            "tutor",
            "/api/v1/roll-call/sessions/",
            {
                "session_type": "Morning",
                "dormitory_id": str(self.house_dormitory.pk),
            },
        )
        self.assertEqual(started.status_code, 201, started.content)

    def test_gate_officer_cannot_use_roll_call(self):
        response = self._post(
            "gate", "/api/v1/roll-call/sessions/", {"session_type": "Evening"}
        )
        self.assertEqual(response.status_code, 403)

    def test_session_list_is_dormitory_scoped(self):
        own = self._start()
        self._post(
            "other-hm",
            "/api/v1/roll-call/sessions/",
            {
                "session_type": "Evening",
                "dormitory_id": str(self.other_dormitory.pk),
            },
        )

        response = self._get("hm", "/api/v1/roll-call/sessions/")
        self.assertEqual(response.status_code, 200)
        rows = response.json()["data"]
        self.assertEqual([row["id"] for row in rows], [own["id"]])

        admin_rows = self._get("admin", "/api/v1/roll-call/sessions/").json()["data"]
        self.assertEqual(len(admin_rows), 2)

    def test_housemaster_cannot_open_another_house_session(self):
        other = self._start("other-hm")
        response = self._get("hm", f"/api/v1/roll-call/sessions/{other['id']}/")
        self.assertEqual(response.status_code, 404)

    def test_update_entry_status_and_remarks(self):
        session = self._start()
        entry = next(
            row for row in session["entries"] if row["student"]["admission_no"] == "RC-001"
        )
        response = self._post(
            "hm",
            f"/api/v1/roll-call/sessions/{session['id']}/entries/{entry['id']}/",
            {"status": RollCallEntry.Status.PRESENT, "remarks": "Seen at muster."},
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertEqual(data["entry"]["status"], RollCallEntry.Status.PRESENT)
        self.assertEqual(data["entry"]["remarks"], "Seen at muster.")
        self.assertEqual(data["session"]["counts"]["present"], 1)
        self.assertEqual(data["session"]["counts"]["unmarked"], 1)

    def test_update_entry_rejects_unknown_status(self):
        session = self._start()
        entry = session["entries"][0]
        response = self._post(
            "hm",
            f"/api/v1/roll-call/sessions/{session['id']}/entries/{entry['id']}/",
            {"status": "Sleeping"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("status", response.json()["error"]["fields"])

    def test_mark_all_present_changes_only_unmarked_entries(self):
        session = self._start()
        first = session["entries"][0]
        self._post(
            "hm",
            f"/api/v1/roll-call/sessions/{session['id']}/entries/{first['id']}/",
            {"status": RollCallEntry.Status.ABSENT},
        )

        response = self._post(
            "hm",
            f"/api/v1/roll-call/sessions/{session['id']}/mark-all-present/",
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertEqual(data["updated"], 1)
        self.assertEqual(data["session"]["counts"]["present"], 1)
        self.assertEqual(data["session"]["counts"]["absent"], 1)
        self.assertEqual(data["session"]["counts"]["unmarked"], 0)

    def test_complete_requires_every_entry_marked(self):
        session = self._start()
        blocked = self._post(
            "hm", f"/api/v1/roll-call/sessions/{session['id']}/complete/"
        )
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(
            blocked.json()["error"]["code"], "roll_call_state_error"
        )

        for entry in session["entries"]:
            self._post(
                "hm",
                f"/api/v1/roll-call/sessions/{session['id']}/entries/{entry['id']}/",
                {"status": RollCallEntry.Status.PRESENT},
            )

        completed = self._post(
            "hm", f"/api/v1/roll-call/sessions/{session['id']}/complete/"
        )
        self.assertEqual(completed.status_code, 200, completed.content)
        data = completed.json()["data"]
        self.assertTrue(data["completed"])
        self.assertEqual(
            data["session"]["status"], RollCallSession.Status.COMPLETED
        )

        locked = self._post(
            "hm",
            f"/api/v1/roll-call/sessions/{session['id']}/entries/{session['entries'][0]['id']}/",
            {"status": RollCallEntry.Status.ABSENT},
        )
        self.assertEqual(locked.status_code, 409)

    def test_housemaster_can_void_owned_session_and_retain_entries(self):
        session = self._start()

        response = self._post(
            "hm",
            f"/api/v1/roll-call/sessions/{session['id']}/void/",
        )

        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertTrue(data["voided"])
        self.assertEqual(data["session"]["status"], RollCallSession.Status.VOIDED)
        self.assertEqual(
            RollCallEntry.objects.filter(session_id=session["id"]).count(),
            2,
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.ROLL_CALL_SESSION_VOIDED,
                target_id=str(session["id"]),
                actor=self.hm,
            ).exists()
        )

    def test_housemaster_cannot_void_another_staff_members_session(self):
        session = self._start("co-hm")

        response = self._post(
            "hm",
            f"/api/v1/roll-call/sessions/{session['id']}/void/",
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            RollCallSession.objects.get(pk=session["id"]).status,
            RollCallSession.Status.IN_PROGRESS,
        )

    def test_absence_follow_up_is_exposed_and_can_be_resolved(self):
        session = self._start()
        entry = session["entries"][0]
        marked = self._post(
            "hm",
            f"/api/v1/roll-call/sessions/{session['id']}/entries/{entry['id']}/",
            {"status": RollCallEntry.Status.ABSENT},
        )
        self.assertEqual(marked.status_code, 200, marked.content)
        follow_up = marked.json()["data"]["entry"]["absence_follow_up"]
        self.assertEqual(follow_up["status"], RollCallAbsenceFollowUp.Status.PENDING)

        now = timezone.now()
        Exeat.objects.create(
            student_id=RollCallEntry.objects.get(pk=entry["id"]).student_id,
            expected_departure=now - timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Town",
            reason="Authorized visit",
            status=Exeat.Status.APPROVED,
            approved_by=self.hm.housemaster,
        )

        response = self._post(
            "hm",
            f"/api/v1/roll-call/absence-follow-ups/{follow_up['id']}/resolve/",
            {
                "resolution": RollCallAbsenceFollowUp.Status.EXCUSED,
                "resulting_status": RollCallEntry.Status.ON_EXEAT,
                "resolution_note": "Verified against the approved pass.",
            },
        )

        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertEqual(
            data["follow_up"]["status"],
            RollCallAbsenceFollowUp.Status.EXCUSED,
        )
        self.assertEqual(data["entry"]["status"], RollCallEntry.Status.ON_EXEAT)
        self.assertEqual(data["follow_up"]["resolved_by"], "hm")

    def test_confirmed_absence_creates_linked_conduct_record(self):
        session = self._start()
        entry = session["entries"][0]
        marked = self._post(
            "hm",
            f"/api/v1/roll-call/sessions/{session['id']}/entries/{entry['id']}/",
            {"status": RollCallEntry.Status.ABSENT},
        )
        follow_up = marked.json()["data"]["entry"]["absence_follow_up"]

        response = self._post(
            "hm",
            f"/api/v1/roll-call/absence-follow-ups/{follow_up['id']}/resolve/",
            {
                "resolution": RollCallAbsenceFollowUp.Status.CONFIRMED,
                "resolution_note": "House staff verified the student was absent.",
            },
        )

        self.assertEqual(response.status_code, 200, response.content)
        record = DisciplinaryRecord.objects.get(roll_call_follow_up_id=follow_up["id"])
        self.assertEqual(
            response.json()["data"]["conduct_record_id"],
            str(record.pk),
        )
        self.assertEqual(record.logged_by.user, self.hm)

    def test_absence_follow_up_resolution_is_house_scoped_and_validated(self):
        session = self._start()
        entry = session["entries"][0]
        self._post(
            "hm",
            f"/api/v1/roll-call/sessions/{session['id']}/entries/{entry['id']}/",
            {"status": RollCallEntry.Status.ABSENT},
        )
        follow_up = RollCallAbsenceFollowUp.objects.get(entry_id=entry["id"])
        path = f"/api/v1/roll-call/absence-follow-ups/{follow_up.pk}/resolve/"

        wrong_house = self._post(
            "other-hm",
            path,
            {
                "resolution": RollCallAbsenceFollowUp.Status.CONFIRMED,
                "resolution_note": "Reviewed.",
            },
        )
        self.assertEqual(wrong_house.status_code, 404)

        invalid = self._post(
            "hm",
            path,
            {
                "resolution": RollCallAbsenceFollowUp.Status.EXCUSED,
                "resulting_status": RollCallEntry.Status.PRESENT,
                "resolution_note": "Authorized absence.",
            },
        )
        self.assertEqual(invalid.status_code, 409)
        follow_up.refresh_from_db()
        self.assertEqual(follow_up.status, RollCallAbsenceFollowUp.Status.PENDING)

    def test_detail_includes_gate_aware_entry_payload(self):
        session = self._start()
        response = self._get(
            "hm", f"/api/v1/roll-call/sessions/{session['id']}/"
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(len(data["entries"]), 2)
        self.assertIn("gate_conflict", data["entries"][0])
        self.assertEqual(data["counts"]["total_students"], 2)

    def test_senior_housemaster_sets_conducted_by_on_api_start(self):
        session = self._start("senior")
        created = RollCallSession.objects.get(pk=session["id"])
        self.assertEqual(created.conducted_by, self.senior.housemaster)

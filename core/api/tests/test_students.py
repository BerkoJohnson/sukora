import json
import tempfile
import uuid
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from core.api.tests.factories import (
    auth,
    create_guardian,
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
    ClassGroup,
    Dormitory,
    DormitoryRoom,
    Exeat,
    Programme,
    StaffRole,
    Student,
    StudentContact,
    StudentProgressionRecord,
)


class StudentAccessTests(TestCase):
    def setUp(self):
        cache.clear()
        # Created before create_school(): the factory only supplies a calendar
        # when none is active, so these dates stay the ones the records use.
        # Students cannot move into a year that has ended, so use this one.
        self.calendar_year = timezone.localdate().year
        year = AcademicYear.objects.create(
            start_date=date(self.calendar_year, 1, 1),
            end_date=date(self.calendar_year, 12, 31),
            is_current=True,
        )
        self.academic_year = year
        AcademicTerm.objects.create(
            academic_year=year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=year.start_date,
            end_date=year.end_date,
            is_current=True,
        )
        create_school()
        self.house_a = create_house("House A")
        self.house_b = create_house("House B")
        self.programme = Programme.objects.create(name="General Science")
        self.class_group = ClassGroup.objects.create(
            name="2A1", programme=self.programme
        )
        self.dormitory = Dormitory.objects.create(
            house=self.house_a,
            name="A Block",
            gender=Dormitory.GenderBlock.MALE,
        )
        self.room = DormitoryRoom.objects.create(
            dormitory=self.dormitory, name="A1", capacity=20
        )
        self.guardian = create_guardian()
        self.student_a1 = create_student(
            "ADM-001",
            full_name="Kofi Mensah",
            house=self.house_a,
            programme=self.programme,
            dormitory=self.dormitory,
            room=self.room,
            class_group=self.class_group,
            guardian=self.guardian,
        )
        self.student_a2 = create_student(
            "ADM-002",
            full_name="Ama Boateng",
            house=self.house_a,
            programme=self.programme,
            gender="female",
        )
        self.student_b1 = create_student(
            "ADM-003",
            full_name="Yaw Owusu",
            house=self.house_b,
            programme=self.programme,
        )

        self.admin = create_staff("admin", role=StaffRole.ADMIN)
        self.hm_a = create_staff(
            "hm-a", role=StaffRole.HOUSEMASTER, house=self.house_a
        )
        self.hm_b = create_staff(
            "hm-b", role=StaffRole.HOUSEMASTER, house=self.house_b
        )
        self.gate = create_staff("gate", role=StaffRole.GATE_OFFICER)

    def _token(self, username):
        return token_from(login(self.client, username))

    def test_admin_sees_every_student(self):
        token = self._token("admin")
        response = self.client.get("/api/v1/students/", **auth(token))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["pagination"]["total"], 3)

    def test_housemaster_only_sees_their_house(self):
        token = self._token("hm-a")
        response = self.client.get("/api/v1/students/", **auth(token))
        self.assertEqual(response.status_code, 200)
        names = [row["full_name"] for row in response.json()["data"]]
        self.assertEqual(sorted(names), ["Ama Boateng", "Kofi Mensah"])

    def test_house_filter_cannot_escape_scope(self):
        token = self._token("hm-a")
        response = self.client.get(
            f"/api/v1/students/?house_id={self.house_b.pk}", **auth(token)
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"], [])

    def test_cross_house_detail_returns_404(self):
        token = self._token("hm-a")
        response = self.client.get(
            f"/api/v1/students/{self.student_b1.pk}/", **auth(token)
        )
        self.assertEqual(response.status_code, 404)

    def test_admin_can_view_detail_with_guardian(self):
        second_guardian = create_guardian(
            "Second Parent",
            "+233200000223",
        )
        self.student_a1.secondary_guardian = second_guardian
        self.student_a1.save(update_fields=["secondary_guardian", "updated_at"])
        token = self._token("admin")
        response = self.client.get(
            f"/api/v1/students/{self.student_a1.pk}/", **auth(token)
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(data["full_name"], "Kofi Mensah")
        self.assertEqual(data["guardian"]["full_name"], "Test Guardian")
        self.assertEqual(
            data["secondary_guardian"]["full_name"],
            "Second Parent",
        )
        self.assertEqual(
            data["secondary_guardian"]["phone_number"],
            "+233200000223",
        )
        self.assertEqual(data["house"]["name"], "House A")
        self.assertIn("recent_exeats", data)
        self.assertTrue(data["photo_url"] is None)

    def test_admin_can_register_student_with_guardian_and_audit(self):
        token = self._token("admin")
        response = self.client.post(
            "/api/v1/students/register/",
            data=json.dumps(
                {
                    "admission_no": "ADM-NEW",
                    "index_number": "IDX-NEW",
                    "full_name": "New Student",
                    "gender": "male",
                    "programme": str(self.programme.pk),
                    "residency": "Boarding",
                    "house": str(self.house_a.pk),
                    "dormitory": str(self.dormitory.pk),
                    "room": str(self.room.pk),
                    "status": "Enrolled",
                    "guardian_name": "New Guardian",
                    "guardian_phone": "+233200000333",
                }
            ),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="register-adm-new",
        )

        self.assertEqual(response.status_code, 201, response.content)
        student = Student.objects.get(admission_no="ADM-NEW")
        self.assertEqual(student.guardian.full_name, "New Guardian")
        event = AuditEvent.objects.get(
            target_type="Student",
            target_id=str(student.pk),
            metadata__source="mobile_student_registration",
        )
        self.assertEqual(event.actor.get_username(), "admin")
        self.assertEqual(response.json()["data"]["id"], str(student.pk))

        replay = self.client.post(
            "/api/v1/students/register/",
            data=json.dumps(
                {
                    "admission_no": "ADM-NEW",
                    "index_number": "IDX-NEW",
                    "full_name": "New Student",
                    "gender": "male",
                    "programme": str(self.programme.pk),
                    "residency": "Boarding",
                    "house": str(self.house_a.pk),
                    "dormitory": str(self.dormitory.pk),
                    "room": str(self.room.pk),
                    "status": "Enrolled",
                    "guardian_name": "New Guardian",
                    "guardian_phone": "+233200000333",
                }
            ),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="register-adm-new",
        )
        self.assertEqual(replay.status_code, 201)
        self.assertEqual(replay["Idempotent-Replayed"], "true")
        self.assertEqual(Student.objects.filter(admission_no="ADM-NEW").count(), 1)

    def test_housemaster_cannot_register_students(self):
        response = self.client.post(
            "/api/v1/students/register/",
            data=json.dumps({}),
            content_type="application/json",
            **auth(self._token("hm-a")),
        )
        self.assertEqual(response.status_code, 403)

    def test_a_blocked_person_cannot_become_a_guardian_from_the_app(self):
        uncle = create_guardian("Blocked Uncle", "+233200000777")
        StudentContact.objects.create(
            student=self.student_a1,
            guardian=uncle,
            is_blocked=True,
            can_collect=StudentContact.Collection.NO,
            blocked_reason="Court order",
        )
        response = self.client.post(
            f"/api/v1/students/{self.student_a1.pk}/edit/",
            data=json.dumps(
                {"guardian_name": "Blocked Uncle", "guardian_phone": "0200000777"}
            ),
            content_type="application/json",
            **auth(self._token("admin")),
            HTTP_IDEMPOTENCY_KEY="edit-blocked-001",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("guardian_phone", response.json()["error"]["fields"])
        self.assertNotIn("Court order", response.content.decode())
        self.student_a1.refresh_from_db()
        self.assertEqual(self.student_a1.guardian_id, self.guardian.pk)

    def test_admin_can_partially_update_student_and_preserve_omitted_fields(self):
        token = self._token("admin")
        response = self.client.post(
            f"/api/v1/students/{self.student_a1.pk}/edit/",
            data=json.dumps({"full_name": "Updated Student Name"}),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="edit-adm-001",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.student_a1.refresh_from_db()
        self.assertEqual(self.student_a1.full_name, "Updated Student Name")
        self.assertEqual(self.student_a1.admission_no, "ADM-001")
        self.assertEqual(self.student_a1.guardian_id, self.guardian.pk)
        self.assertEqual(self.student_a1.class_group_id, self.class_group.pk)

        event = AuditEvent.objects.get(
            target_type="Student",
            target_id=str(self.student_a1.pk),
            metadata__source="mobile_student_edit",
        )
        self.assertEqual(event.before["full_name"], "Kofi Mensah")
        self.assertEqual(event.after["full_name"], "Updated Student Name")

        replay = self.client.post(
            f"/api/v1/students/{self.student_a1.pk}/edit/",
            data=json.dumps({"full_name": "Updated Student Name"}),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="edit-adm-001",
        )
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay["Idempotent-Replayed"], "true")
        self.assertEqual(
            AuditEvent.objects.filter(
                target_type="Student",
                target_id=str(self.student_a1.pk),
                metadata__source="mobile_student_edit",
            ).count(),
            1,
        )

    def test_housemaster_cannot_edit_student_records(self):
        response = self.client.post(
            f"/api/v1/students/{self.student_a1.pk}/edit/",
            data=json.dumps({"full_name": "Unauthorized Edit"}),
            content_type="application/json",
            **auth(self._token("hm-a")),
        )
        self.assertEqual(response.status_code, 403)
        self.student_a1.refresh_from_db()
        self.assertEqual(self.student_a1.full_name, "Kofi Mensah")

    def test_student_edit_returns_not_found_for_unknown_record(self):
        response = self.client.post(
            f"/api/v1/students/{uuid.uuid4()}/edit/",
            data=json.dumps({"full_name": "Unknown Student"}),
            content_type="application/json",
            **auth(self._token("admin")),
        )
        self.assertEqual(response.status_code, 404)

    def test_student_edit_rejects_an_identifier_used_by_another_student(self):
        response = self.client.post(
            f"/api/v1/students/{self.student_a2.pk}/edit/",
            data=json.dumps({"admission_no": self.student_a1.admission_no}),
            content_type="application/json",
            **auth(self._token("admin")),
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("admission_no", response.json()["error"]["fields"])
        self.student_a2.refresh_from_db()
        self.assertEqual(self.student_a2.admission_no, "ADM-002")

    def test_registration_rejects_duplicate_student_identifiers(self):
        response = self.client.post(
            "/api/v1/students/register/",
            data=json.dumps(
                {
                    "admission_no": self.student_a1.admission_no,
                    "index_number": "IDX-DUPLICATE",
                    "full_name": "Duplicate Student",
                    "gender": "male",
                    "programme": str(self.programme.pk),
                    "residency": "Day",
                    "status": "Enrolled",
                }
            ),
            content_type="application/json",
            **auth(self._token("admin")),
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("admission_no", response.json()["error"]["fields"])
        self.assertEqual(
            Student.objects.filter(full_name="Duplicate Student").count(), 0
        )

    @override_settings(API_MAX_UPLOAD_BYTES=10)
    def test_registration_rejects_photo_above_api_upload_limit(self):
        response = self.client.post(
            "/api/v1/students/register/",
            data={
                "photo": SimpleUploadedFile(
                    "student.jpg", b"x" * 11, content_type="image/jpeg"
                )
            },
            **auth(self._token("admin")),
        )
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json()["error"]["code"], "upload_too_large")
        self.assertIn("photo", response.json()["error"]["fields"])

    def test_roster_import_requires_preview_and_commits_idempotently(self):
        roster = (
            "Admission No,Index Number,Full Name,Gender,Programme,Residency,Status\n"
            "ROSTER-001,IDX-ROSTER-001,Imported Student,male,General Science,Day,Enrolled\n"
        ).encode()
        token = self._token("admin")
        preview = self.client.post(
            "/api/v1/students/import/preview/",
            data={
                "roster_file": SimpleUploadedFile(
                    "students.csv", roster, content_type="text/csv"
                )
            },
            **auth(token),
        )
        self.assertEqual(preview.status_code, 200, preview.content)
        preview_data = preview.json()["data"]
        self.assertTrue(preview_data["valid"], preview_data["errors"])
        self.assertEqual(preview_data["row_count"], 1)

        commit_data = {
            "preview_token": preview_data["preview_token"],
            "roster_file": SimpleUploadedFile(
                "students.csv", roster, content_type="text/csv"
            ),
        }
        committed = self.client.post(
            "/api/v1/students/import/commit/",
            data=commit_data,
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="roster-import-001",
        )
        self.assertEqual(committed.status_code, 201, committed.content)
        self.assertEqual(committed.json()["data"]["imported_count"], 1)
        self.assertTrue(
            AuditEvent.objects.filter(
                target_type="StudentRosterImport",
                metadata__source="mobile_roster_import",
            ).exists()
        )

        replay = self.client.post(
            "/api/v1/students/import/commit/",
            data={
                "preview_token": preview_data["preview_token"],
                "roster_file": SimpleUploadedFile(
                    "students.csv", roster, content_type="text/csv"
                ),
            },
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="roster-import-001",
        )
        self.assertEqual(replay.status_code, 201)
        self.assertEqual(replay["Idempotent-Replayed"], "true")
        self.assertEqual(Student.objects.filter(admission_no="ROSTER-001").count(), 1)

    def test_roster_import_template_is_downloadable_for_student_managers(self):
        response = self.client.get(
            "/api/v1/students/import/template/",
            **auth(self._token("admin")),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertTrue(response.content.startswith(b"Admission No.,Index Number"))

    def test_roster_import_rejects_a_file_that_differs_from_preview(self):
        token = self._token("admin")
        preview = self.client.post(
            "/api/v1/students/import/preview/",
            data={
                "roster_file": SimpleUploadedFile(
                    "students.csv",
                    (
                        "Admission No,Index Number,Full Name,Gender,Programme,Residency,Status\n"
                        "ROSTER-002,IDX-ROSTER-002,Preview Student,male,General Science,Day,Enrolled\n"
                    ).encode(),
                    content_type="text/csv",
                )
            },
            **auth(token),
        )
        preview_token = preview.json()["data"]["preview_token"]
        changed_file = (
            "Admission No,Index Number,Full Name,Gender,Programme,Residency,Status\n"
            "ROSTER-003,IDX-ROSTER-003,Changed Student,male,General Science,Day,Enrolled\n"
        ).encode()
        response = self.client.post(
            "/api/v1/students/import/commit/",
            data={
                "preview_token": preview_token,
                "roster_file": SimpleUploadedFile(
                    "students.csv", changed_file, content_type="text/csv"
                ),
            },
            **auth(token),
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["error"]["code"], "import_preview_invalid"
        )
        self.assertFalse(Student.objects.filter(admission_no="ROSTER-003").exists())

    def test_roster_import_preview_reports_invalid_file_without_a_commit_token(self):
        response = self.client.post(
            "/api/v1/students/import/preview/",
            data={
                "roster_file": SimpleUploadedFile(
                    "students.csv",
                    b"Name,Gender\nIncomplete Student,male\n",
                    content_type="text/csv",
                )
            },
            **auth(self._token("admin")),
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertFalse(data["valid"])
        self.assertGreater(data["error_count"], 0)
        self.assertNotIn("preview_token", data)

    def test_roster_import_is_limited_to_student_managers(self):
        token = self._token("hm-a")
        for endpoint in (
            "/api/v1/students/import/preview/",
            "/api/v1/students/import/commit/",
        ):
            response = self.client.post(
                endpoint,
                data={},
                **auth(token),
            )
            self.assertEqual(response.status_code, 403, response.content)

    @override_settings(API_MAX_UPLOAD_BYTES=10)
    def test_roster_import_rejects_files_over_the_api_upload_limit(self):
        response = self.client.post(
            "/api/v1/students/import/preview/",
            data={
                "roster_file": SimpleUploadedFile(
                    "students.csv", b"x" * 11, content_type="text/csv"
                )
            },
            **auth(self._token("admin")),
        )
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json()["error"]["code"], "upload_too_large")

    def test_roster_preview_token_is_bound_to_the_authorized_user(self):
        create_staff("senior", role=StaffRole.SENIOR_HOUSEMASTER)
        create_staff("other-admin", role=StaffRole.ADMIN)
        roster = (
            "Admission No,Index Number,Full Name,Gender,Programme,Residency\n"
            "ROSTER-004,IDX-ROSTER-004,Bound Student,male,General Science,Day\n"
        ).encode()
        preview = self.client.post(
            "/api/v1/students/import/preview/",
            data={
                "roster_file": SimpleUploadedFile(
                    "students.csv", roster, content_type="text/csv"
                )
            },
            **auth(self._token("admin")),
        )
        self.assertEqual(preview.status_code, 200, preview.content)
        preview_data = preview.json()["data"]
        self.assertTrue(preview_data["valid"], preview_data["errors"])
        preview_token = preview_data["preview_token"]
        shm_denied = self.client.post(
            "/api/v1/students/import/commit/",
            data={
                "preview_token": preview_token,
                "roster_file": SimpleUploadedFile(
                    "students.csv", roster, content_type="text/csv"
                ),
            },
            **auth(self._token("senior")),
        )
        self.assertEqual(shm_denied.status_code, 403)
        response = self.client.post(
            "/api/v1/students/import/commit/",
            data={
                "preview_token": preview_token,
                "roster_file": SimpleUploadedFile(
                    "students.csv", roster, content_type="text/csv"
                ),
            },
            **auth(self._token("other-admin")),
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["error"]["code"], "import_preview_invalid"
        )
        self.assertFalse(Student.objects.filter(admission_no="ROSTER-004").exists())

    def test_progression_preview_and_confirmation_are_idempotent_and_audited(self):
        target_class = ClassGroup.objects.create(
            name="3A1", programme=self.programme
        )
        token = self._token("admin")
        payload = {
            "academic_year": str(self.academic_year.pk),
            "source_class": str(self.class_group.pk),
            "target_class": str(target_class.pk),
        }
        preview = self.client.post(
            "/api/v1/students/progression/preview/",
            data=json.dumps(payload),
            content_type="application/json",
            **auth(token),
        )
        self.assertEqual(preview.status_code, 200, preview.content)
        preview_data = preview.json()["data"]
        self.assertEqual(preview_data["student_count"], 1)
        self.assertEqual(
            preview_data["students"][0]["id"], str(self.student_a1.pk)
        )

        confirmation_payload = {
            **payload,
            "preview_token": preview_data["preview_token"],
        }
        confirmed = self.client.post(
            "/api/v1/students/progression/confirm/",
            data=json.dumps(confirmation_payload),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="progression-class-2a1",
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.content)
        self.assertEqual(confirmed.json()["data"]["promoted_count"], 1)
        self.student_a1.refresh_from_db()
        self.assertEqual(self.student_a1.class_group_id, target_class.pk)
        self.assertEqual(
            StudentProgressionRecord.objects.filter(
                student=self.student_a1,
                academic_year=self.academic_year,
                event=StudentProgressionRecord.Event.PROMOTED,
            ).count(),
            1,
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                target_type="StudentCohort",
                metadata__source="mobile_student_progression",
            ).exists()
        )

        replay = self.client.post(
            "/api/v1/students/progression/confirm/",
            data=json.dumps(confirmation_payload),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="progression-class-2a1",
        )
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay["Idempotent-Replayed"], "true")
        self.assertEqual(StudentProgressionRecord.objects.count(), 1)

    def test_progression_confirmation_rejects_a_changed_cohort(self):
        target_class = ClassGroup.objects.create(
            name="3A1", programme=self.programme
        )
        token = self._token("admin")
        payload = {
            "academic_year": str(self.academic_year.pk),
            "source_class": str(self.class_group.pk),
            "target_class": str(target_class.pk),
        }
        preview = self.client.post(
            "/api/v1/students/progression/preview/",
            data=json.dumps(payload),
            content_type="application/json",
            **auth(token),
        )
        self.assertEqual(preview.status_code, 200, preview.content)
        self.student_a2.class_group = self.class_group
        self.student_a2.save(update_fields=["class_group", "updated_at"])

        response = self.client.post(
            "/api/v1/students/progression/confirm/",
            data=json.dumps(
                {
                    **payload,
                    "preview_token": preview.json()["data"]["preview_token"],
                }
            ),
            content_type="application/json",
            **auth(token),
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["error"]["code"], "student_progression_conflict"
        )
        self.student_a1.refresh_from_db()
        self.student_a2.refresh_from_db()
        self.assertEqual(self.student_a1.class_group_id, self.class_group.pk)
        self.assertEqual(self.student_a2.class_group_id, self.class_group.pk)
        self.assertFalse(StudentProgressionRecord.objects.exists())

    def test_progression_preview_token_is_bound_to_the_authorized_user(self):
        create_staff("senior", role=StaffRole.SENIOR_HOUSEMASTER)
        create_staff("other-admin", role=StaffRole.ADMIN)
        target_class = ClassGroup.objects.create(
            name="3A1", programme=self.programme
        )
        payload = {
            "academic_year": str(self.academic_year.pk),
            "source_class": str(self.class_group.pk),
            "target_class": str(target_class.pk),
        }
        preview = self.client.post(
            "/api/v1/students/progression/preview/",
            data=json.dumps(payload),
            content_type="application/json",
            **auth(self._token("admin")),
        )
        shm_denied = self.client.post(
            "/api/v1/students/progression/confirm/",
            data=json.dumps(
                {
                    **payload,
                    "preview_token": preview.json()["data"]["preview_token"],
                }
            ),
            content_type="application/json",
            **auth(self._token("senior")),
        )
        self.assertEqual(shm_denied.status_code, 403)
        response = self.client.post(
            "/api/v1/students/progression/confirm/",
            data=json.dumps(
                {
                    **payload,
                    "preview_token": preview.json()["data"]["preview_token"],
                }
            ),
            content_type="application/json",
            **auth(self._token("other-admin")),
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["error"]["code"], "promotion_preview_invalid"
        )
        self.assertFalse(StudentProgressionRecord.objects.exists())

    def test_progression_endpoints_are_restricted_to_student_managers(self):
        token = self._token("hm-a")
        payload = json.dumps({})
        for endpoint in (
            "/api/v1/students/progression/preview/",
            "/api/v1/students/progression/confirm/",
        ):
            response = self.client.post(
                endpoint,
                data=payload,
                content_type="application/json",
                **auth(token),
            )
            self.assertEqual(response.status_code, 403, response.content)

    def test_admin_can_reassign_boarding_student_to_an_available_room(self):
        next_room = DormitoryRoom.objects.create(
            dormitory=self.dormitory, name="A2", capacity=2
        )
        path = f"/api/v1/students/{self.student_a1.pk}/allocation/"
        payload = json.dumps(
            {
                "dormitory_id": str(self.dormitory.pk),
                "room_id": str(next_room.pk),
            }
        )
        headers = {
            **auth(self._token("admin")),
            "HTTP_IDEMPOTENCY_KEY": "reassign-student-a1-room",
        }
        response = self.client.post(
            path,
            data=payload,
            content_type="application/json",
            **headers,
        )
        self.assertEqual(response.status_code, 200, response.content)
        replay = self.client.post(
            path,
            data=payload,
            content_type="application/json",
            **headers,
        )
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertEqual(replay["Idempotent-Replayed"], "true")
        self.student_a1.refresh_from_db()
        self.assertEqual(self.student_a1.dormitory_id, self.dormitory.pk)
        self.assertEqual(self.student_a1.room_id, next_room.pk)
        self.assertEqual(
            AuditEvent.objects.filter(
                target_type="Student",
                target_id=str(self.student_a1.pk),
                metadata__source="mobile_student_allocation",
            ).count(),
            1,
        )

    def test_student_allocation_requires_an_active_calendar(self):
        AcademicTerm.objects.update(is_current=False)
        response = self.client.post(
            f"/api/v1/students/{self.student_a1.pk}/allocation/",
            data=json.dumps(
                {
                    "dormitory_id": str(self.dormitory.pk),
                    "room_id": str(self.room.pk),
                }
            ),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {self._token('admin')}",
            HTTP_IDEMPOTENCY_KEY="allocation-without-calendar",
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["error"]["code"],
            "academic_calendar_required",
        )

    def test_allocation_options_exclude_guardian_data_and_are_admin_only(self):
        response = self.client.get(
            "/api/v1/students/allocation-options/",
            **auth(self._token("admin")),
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertEqual(
            data["rooms"],
            [
                {
                    "id": str(self.room.pk),
                    "dormitory_id": str(self.dormitory.pk),
                    "name": "A1",
                    "capacity": 20,
                }
            ],
        )
        self.assertNotIn("guardians", data)

        other_dormitory = Dormitory.objects.create(
            house=self.house_b,
            name="B Block",
            gender=Dormitory.GenderBlock.FEMALE,
        )
        other_room = DormitoryRoom.objects.create(
            dormitory=other_dormitory,
            name="B1",
            capacity=10,
        )
        hm_response = self.client.get(
            "/api/v1/students/allocation-options/",
            **auth(self._token("hm-a")),
        )
        self.assertEqual(hm_response.status_code, 200, hm_response.content)
        hm_data = hm_response.json()["data"]
        self.assertEqual(
            hm_data["rooms"],
            [
                {
                    "id": str(self.room.pk),
                    "dormitory_id": str(self.dormitory.pk),
                    "name": "A1",
                    "capacity": 20,
                }
            ],
        )
        self.assertNotIn(str(other_room.pk), [room["id"] for room in hm_data["rooms"]])
        self.assertNotIn("guardians", hm_data)

        forbidden = self.client.get(
            "/api/v1/students/allocation-options/",
            **auth(self._token("gate")),
        )
        self.assertEqual(forbidden.status_code, 403)

    def test_allocation_rejects_a_room_from_another_dormitory(self):
        other_dormitory = Dormitory.objects.create(
            house=self.house_a,
            name="Another Block",
            gender=Dormitory.GenderBlock.MALE,
        )
        other_room = DormitoryRoom.objects.create(
            dormitory=other_dormitory, name="B1", capacity=2
        )
        response = self.client.post(
            f"/api/v1/students/{self.student_a1.pk}/allocation/",
            data=json.dumps(
                {
                    "dormitory_id": str(self.dormitory.pk),
                    "room_id": str(other_room.pk),
                }
            ),
            content_type="application/json",
            **auth(self._token("admin")),
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.student_a1.refresh_from_db()
        self.assertEqual(self.student_a1.room_id, self.room.pk)

    def test_allocation_rejects_a_full_room_with_validation_details(self):
        full_room = DormitoryRoom.objects.create(
            dormitory=self.dormitory, name="Full", capacity=1
        )
        create_student(
            "ADM-004",
            house=self.house_a,
            dormitory=self.dormitory,
            room=full_room,
        )
        response = self.client.post(
            f"/api/v1/students/{self.student_a1.pk}/allocation/",
            data=json.dumps(
                {
                    "dormitory_id": str(self.dormitory.pk),
                    "room_id": str(full_room.pk),
                }
            ),
            content_type="application/json",
            **auth(self._token("admin")),
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()["error"]["code"], "invalid_allocation")
        self.assertIn("room", response.json()["error"]["fields"])
        self.student_a1.refresh_from_db()
        self.assertEqual(self.student_a1.room_id, self.room.pk)

    def test_gate_officer_cannot_browse_the_registry(self):
        token = self._token("gate")
        response = self.client.get("/api/v1/students/", **auth(token))
        self.assertEqual(response.status_code, 403)

    def test_search_matches_name_and_admission_number(self):
        token = self._token("admin")
        by_name = self.client.get("/api/v1/students/search/?q=Kofi", **auth(token))
        self.assertEqual(by_name.status_code, 200)
        self.assertEqual(len(by_name.json()["data"]), 1)

        by_admission = self.client.get(
            "/api/v1/students/search/?q=ADM-00", **auth(token)
        )
        self.assertEqual(len(by_admission.json()["data"]), 3)

    def test_search_requires_two_characters(self):
        token = self._token("admin")
        response = self.client.get("/api/v1/students/search/?q=K", **auth(token))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"], [])

    def test_lookup_by_admission_and_qr_token(self):
        token = self._token("admin")
        by_admission = self.client.get(
            "/api/v1/students/lookup/?q=ADM-001", **auth(token)
        )
        self.assertEqual(by_admission.status_code, 200)
        self.assertEqual(by_admission.json()["data"]["full_name"], "Kofi Mensah")

        public_url = (
            f"https://school.example/verify/student/{self.student_a1.public_token}/"
        )
        by_qr = self.client.get(
            f"/api/v1/students/lookup/?q={public_url}", **auth(token)
        )
        self.assertEqual(by_qr.status_code, 200)
        self.assertEqual(by_qr.json()["data"]["id"], str(self.student_a1.pk))

    def test_lookup_unknown_code_returns_404(self):
        token = self._token("admin")
        response = self.client.get("/api/v1/students/lookup/?q=NOPE-1", **auth(token))
        self.assertEqual(response.status_code, 404)

    def test_expired_qr_token_returns_410(self):
        self.student_a1.public_token_expires_at = timezone.now() - timedelta(minutes=1)
        self.student_a1.save(update_fields=["public_token_expires_at"])
        token = self._token("admin")
        response = self.client.get(
            f"/api/v1/students/lookup/?q={self.student_a1.public_token}",
            **auth(token),
        )
        self.assertEqual(response.status_code, 410)
        self.assertEqual(response.json()["error"]["code"], "qr_expired")

    def test_invalid_house_filter_uuid_is_rejected(self):
        token = self._token("admin")
        response = self.client.get(
            "/api/v1/students/?house_id=not-a-uuid", **auth(token)
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "invalid_filter")

    def test_invalid_ordering_is_rejected(self):
        token = self._token("admin")
        response = self.client.get(
            "/api/v1/students/?ordering=guardian__phone_number", **auth(token)
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "invalid_ordering")

    def test_options_expose_only_management_structure(self):
        token = self._token("admin")
        response = self.client.get("/api/v1/students/options/", **auth(token))
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(data["houses"][0]["name"], "House A")
        self.assertEqual(data["guardians"][0]["phone_number"], "+233200000222")

    def test_registration_options_match_dependent_web_choices(self):
        token = self._token("admin")
        unassigned_class = ClassGroup.objects.create(name="Shared Class")
        ClassGroup.objects.create(
            name="Other Class",
            programme=Programme.objects.create(name="General Arts"),
        )

        classes = self.client.get(
            f"/api/v1/students/registration-options/?type=class_groups"
            f"&programme_id={self.programme.pk}",
            **auth(token),
        )
        self.assertEqual(classes.status_code, 200, classes.content)
        class_ids = {row["id"] for row in classes.json()["data"]["results"]}
        self.assertEqual(
            class_ids,
            {str(self.class_group.pk), str(unassigned_class.pk)},
        )

        Dormitory.objects.create(
            house=self.house_a,
            name="A Girl Block",
            gender=Dormitory.GenderBlock.FEMALE,
        )
        dormitories = self.client.get(
            f"/api/v1/students/registration-options/?type=dormitories"
            f"&house_id={self.house_a.pk}&gender=male",
            **auth(token),
        )
        self.assertEqual(dormitories.status_code, 200, dormitories.content)
        self.assertEqual(
            [row["name"] for row in dormitories.json()["data"]["results"]],
            ["A Block"],
        )

        self.room.capacity = 1
        self.room.save(update_fields=["capacity"])
        rooms = self.client.get(
            f"/api/v1/students/registration-options/?type=rooms"
            f"&house_id={self.house_a.pk}&dormitory_id={self.dormitory.pk}"
            f"&gender=male",
            **auth(token),
        )
        self.assertEqual(rooms.status_code, 200, rooms.content)
        self.assertEqual(rooms.json()["data"]["results"], [])

        current_room = self.client.get(
            f"/api/v1/students/registration-options/?type=rooms"
            f"&house_id={self.house_a.pk}&dormitory_id={self.dormitory.pk}"
            f"&gender=male&include_room_id={self.room.pk}",
            **auth(token),
        )
        self.assertEqual(current_room.status_code, 200, current_room.content)
        self.assertEqual(
            current_room.json()["data"]["results"],
            [{"id": str(self.room.pk), "name": self.room.name}],
        )

    def test_registration_options_reject_invalid_filters(self):
        token = self._token("admin")
        invalid_gender = self.client.get(
            f"/api/v1/students/registration-options/?type=dormitories"
            f"&house_id={self.house_a.pk}&gender=unknown",
            **auth(token),
        )
        self.assertEqual(invalid_gender.status_code, 400)
        self.assertEqual(
            invalid_gender.json()["error"]["code"],
            "validation_error",
        )

        invalid_type = self.client.get(
            "/api/v1/students/registration-options/?type=unknown",
            **auth(token),
        )
        self.assertEqual(invalid_type.status_code, 400)
        self.assertEqual(
            invalid_type.json()["error"]["code"],
            "invalid_filter",
        )

    def test_id_card_metadata_and_rotation(self):
        token = self._token("admin")
        original = self.student_a1.public_token
        response = self.client.get(
            f"/api/v1/students/{self.student_a1.pk}/id-card/", **auth(token)
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["data"]["public_token"], str(original)
        )
        self.assertEqual(
            response.json()["data"]["layouts"],
            ["classic", "crest", "modern", "heritage", "ocean"],
        )
        self.assertIn("/verify/student/", response.json()["data"]["public_qr_url"])
        detail = self.client.get(
            f"/api/v1/students/{self.student_a1.pk}/", **auth(token)
        )
        self.assertEqual(detail.status_code, 200)
        self.assertNotIn("public_token", detail.json()["data"])
        self.assertNotIn("public_qr_url", detail.json()["data"])

        rotated = self.client.post(
            f"/api/v1/students/{self.student_a1.pk}/rotate-public-token/",
            **auth(token),
        )
        self.assertEqual(rotated.status_code, 200)
        self.student_a1.refresh_from_db()
        self.assertNotEqual(self.student_a1.public_token, original)
        self.assertEqual(
            rotated.json()["data"]["public_token"],
            str(self.student_a1.public_token),
        )

    @override_settings(PRIVATE_STUDENT_PHOTO_ROOT=Path(tempfile.mkdtemp()))
    def test_photo_is_scoped_and_streamed(self):
        buffer = BytesIO()
        Image.new("RGB", (20, 20), "red").save(buffer, "JPEG")
        self.student_a1.photo.save(
            "portrait.jpg",
            SimpleUploadedFile(
                "portrait.jpg", buffer.getvalue(), content_type="image/jpeg"
            ),
            save=True,
        )

        admin_token = self._token("admin")
        response = self.client.get(
            f"/api/v1/students/{self.student_a1.pk}/photo/", **auth(admin_token)
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertTrue(b"".join(response.streaming_content))

        hm_b_token = self._token("hm-b")
        denied = self.client.get(
            f"/api/v1/students/{self.student_a1.pk}/photo/", **auth(hm_b_token)
        )
        self.assertEqual(denied.status_code, 404)

    def test_student_with_exeat_is_flagged_in_list(self):
        token = self._token("admin")
        exeat = Exeat.objects.create(
            student=self.student_a1,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=f"{self.calendar_year}-10-24T08:00:00Z",
            expected_return=f"{self.calendar_year}-10-24T17:00:00Z",
            destination="Town",
            reason="Family visit",
        )
        exeat.status = Exeat.Status.APPROVED
        exeat.approved_by_user = self.admin
        exeat.save()
        response = self.client.get("/api/v1/students/", **auth(token))
        rows = {row["admission_no"]: row for row in response.json()["data"]}
        self.assertTrue(rows["ADM-001"]["is_active_exeat"])
        self.assertFalse(rows["ADM-002"]["is_active_exeat"])

    def test_has_active_exeat_filter_accepts_true_and_false(self):
        token = self._token("admin")
        exeat = Exeat.objects.create(
            student=self.student_a1,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=f"{self.calendar_year}-10-24T08:00:00Z",
            expected_return=f"{self.calendar_year}-10-24T17:00:00Z",
            destination="Town",
            reason="Family visit",
        )
        exeat.status = Exeat.Status.APPROVED
        exeat.approved_by_user = self.admin
        exeat.save()

        with_active = self.client.get(
            "/api/v1/students/?has_active_exeat=true",
            **auth(token),
        )
        without_active = self.client.get(
            "/api/v1/students/?has_active_exeat=false",
            **auth(token),
        )

        self.assertEqual(with_active.status_code, 200)
        self.assertEqual(without_active.status_code, 200)
        active_numbers = {
            row["admission_no"] for row in with_active.json()["data"]
        }
        inactive_numbers = {
            row["admission_no"] for row in without_active.json()["data"]
        }
        self.assertIn("ADM-001", active_numbers)
        self.assertNotIn("ADM-001", inactive_numbers)

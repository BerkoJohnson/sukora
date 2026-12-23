import json
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from kombu.exceptions import OperationalError

from core.api.tests.factories import auth, create_school, create_staff, login, token_from
from core.models import StaffRole, StudentIDExport
from core.services.student_id_images import (
    student_id_export_name,
    student_id_export_storage,
)


@override_settings(
    TENANCY_ENABLED=False,
    MEDIA_STORAGE_BACKEND="filesystem",
    # Exports are refused without a queue, so never inherit this from the machine.
    BACKGROUND_JOBS_ENABLED=True,
)
class StudentIDExportApiTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.admin = create_staff("student-export-admin", role=StaffRole.ADMIN)
        self.token = token_from(login(self.client, "student-export-admin"))
        self.create_url = "/api/v1/students/id-card-exports/"

    def _post(self, payload, **headers):
        return self.client.post(
            self.create_url,
            data=json.dumps(payload),
            content_type="application/json",
            **auth(self.token),
            **headers,
        )

    def _export(self, **overrides):
        values = {
            "requested_by": self.admin,
            "layout": "crest",
            "image_format": StudentIDExport.ImageFormat.PNG,
            "status": StudentIDExport.Status.QUEUED,
            "expires_at": timezone.now() + timedelta(days=7),
        }
        values.update(overrides)
        return StudentIDExport.objects.create(**values)

    @patch("core.tasks.generate_student_id_export.delay")
    def test_admin_can_queue_export_and_poll_its_status(self, enqueue):
        response = self._post({"layout": "MODERN", "image_format": "jpeg"})

        self.assertEqual(response.status_code, 202, response.content)
        data = response.json()["data"]
        self.assertEqual(data["status"], StudentIDExport.Status.QUEUED)
        self.assertEqual(data["layout"], "modern")
        self.assertEqual(data["image_format"], StudentIDExport.ImageFormat.JPEG)
        self.assertFalse(data["download_available"])
        enqueue.assert_called_once()

        status_response = self.client.get(
            reverse(
                "core_api:student_id_export_status",
                kwargs={"export_id": data["id"]},
            ),
            **auth(self.token),
        )
        self.assertEqual(status_response.status_code, 200, status_response.content)
        self.assertEqual(status_response.json()["data"]["id"], data["id"])

    @patch("core.tasks.generate_student_id_export.delay")
    def test_export_creation_is_idempotent(self, enqueue):
        headers = {"HTTP_IDEMPOTENCY_KEY": "student-export-create-once"}
        first = self._post({"layout": "crest"}, **headers)
        replay = self._post({"layout": "crest"}, **headers)

        self.assertEqual(first.status_code, 202)
        self.assertEqual(replay.status_code, 202)
        self.assertEqual(replay["Idempotent-Replayed"], "true")
        self.assertEqual(StudentIDExport.objects.count(), 1)
        enqueue.assert_called_once()

    @patch("core.tasks.generate_student_id_export.delay")
    def test_new_layout_is_accepted_for_card_export(self, enqueue):
        response = self._post({"layout": "heritage"})

        self.assertEqual(response.status_code, 202, response.content)
        self.assertEqual(response.json()["data"]["layout"], "heritage")
        enqueue.assert_called_once()

    def test_invalid_export_options_and_unknown_fields_are_rejected(self):
        invalid_layout = self._post({"layout": "custom"})
        invalid_format = self._post({"image_format": "pdf"})
        unknown_field = self._post({"layout": "crest", "requested_by": "forged"})

        self.assertEqual(invalid_layout.status_code, 400)
        self.assertIn("layout", invalid_layout.json()["error"]["fields"])
        self.assertEqual(invalid_format.status_code, 400)
        self.assertIn("image_format", invalid_format.json()["error"]["fields"])
        self.assertEqual(unknown_field.status_code, 400)
        self.assertIn("requested_by", unknown_field.json()["error"]["fields"])
        self.assertEqual(StudentIDExport.objects.count(), 0)

    def test_only_admins_can_create_student_card_exports(self):
        create_staff("student-export-housemaster", role=StaffRole.HOUSEMASTER)
        housemaster_token = token_from(
            login(self.client, "student-export-housemaster")
        )

        response = self.client.post(
            self.create_url,
            data=json.dumps({}),
            content_type="application/json",
            **auth(housemaster_token),
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(StudentIDExport.objects.count(), 0)

    def test_student_card_feature_is_required(self):
        with override_settings(TENANCY_ENABLED=True), patch(
            "tenancy.entitlements.feature_enabled",
            return_value=False,
        ):
            response = self._post({})

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "feature_unavailable")
        self.assertEqual(StudentIDExport.objects.count(), 0)

    @patch("core.tasks.generate_student_id_export.delay", side_effect=OperationalError)
    def test_queue_failure_is_reported_and_recorded(self, _enqueue):
        with self.assertLogs("core.api.views.students", level="ERROR"):
            response = self._post({})

        self.assertEqual(response.status_code, 503)
        export = StudentIDExport.objects.get()
        self.assertEqual(export.status, StudentIDExport.Status.FAILED)
        self.assertEqual(export.error_message, "The export could not be queued.")

    @override_settings(BACKGROUND_JOBS_ENABLED=False, CELERY_TASK_ALWAYS_EAGER=False)
    @patch("core.tasks.generate_student_id_export.delay")
    def test_export_is_refused_when_background_jobs_are_off(self, enqueue):
        with self.assertLogs("core.api.views.students", level="ERROR"):
            response = self._post({})

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json()["error"]["code"], "export_queue_unavailable"
        )
        enqueue.assert_not_called()
        self.assertEqual(
            StudentIDExport.objects.get().status, StudentIDExport.Status.FAILED
        )

    def test_only_the_requesting_admin_can_read_export_status(self):
        export = self._export()
        create_staff("other-student-export-admin", role=StaffRole.ADMIN)
        other_token = token_from(login(self.client, "other-student-export-admin"))

        response = self.client.get(
            f"/api/v1/students/id-card-exports/{export.pk}/",
            **auth(other_token),
        )

        self.assertEqual(response.status_code, 404)

    def test_export_download_requires_completed_unexpired_archive(self):
        queued = self._export()
        expired = self._export(
            status=StudentIDExport.Status.COMPLETED,
            expires_at=timezone.now() - timedelta(seconds=1),
        )

        queued_response = self.client.get(
            f"/api/v1/students/id-card-exports/{queued.pk}/download/",
            **auth(self.token),
        )
        expired_response = self.client.get(
            f"/api/v1/students/id-card-exports/{expired.pk}/download/",
            **auth(self.token),
        )

        self.assertEqual(queued_response.status_code, 409)
        self.assertEqual(expired_response.status_code, 410)

    def test_completed_export_is_downloaded_from_private_storage(self):
        export = self._export(status=StudentIDExport.Status.COMPLETED)
        with tempfile.TemporaryDirectory() as temporary_directory:
            with override_settings(BASE_DIR=Path(temporary_directory)):
                storage = student_id_export_storage()
                storage.save(
                    student_id_export_name(export.archive_name),
                    ContentFile(b"private zip contents"),
                )
                response = self.client.get(
                    f"/api/v1/students/id-card-exports/{export.pk}/download/",
                    **auth(self.token),
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Type"], "application/zip")
                self.assertIn("attachment", response["Content-Disposition"])
                self.assertIn("no-store", response["Cache-Control"])
                self.assertEqual(
                    b"".join(response.streaming_content),
                    b"private zip contents",
                )

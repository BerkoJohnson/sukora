"""Teacher web/service boundaries on two real, disposable tenant schemas.

Run under ``schoolsystem.settings.tenancy_test`` or a private ``test_*``
PostgreSQL database (never against the live school database).
"""
from __future__ import annotations

import json
import os
import unittest
import uuid
from io import BytesIO
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.db import connection
from django.test import Client, TransactionTestCase, override_settings
from django_pgschemas.schema import activate_public, get_current_schema
from PIL import Image

from core.models import (
    AuditEvent,
    DisciplinaryCode,
    DisciplinaryRecord,
    Guardian,
    House,
    Programme,
    StaffNotification,
    StaffRole,
    Student,
    TeacherIncidentReport,
    UserProfile,
)
from core.services.teacher_conduct import (
    review_teacher_incident,
    submit_teacher_incident,
    teacher_incidents_for_user,
)
from core.services.teacher_lookup import lookup_teacher_students, teacher_students
from core.testing import create_active_calendar
from tenancy.models import Domain, PlanTier, Tenant, TenantSubscription


PASSWORD = "TeacherIsolation!2026"
QUERY = "Isolation Pupil"


def _is_isolated_test_db(db_name: str | None) -> bool:
    live_db = os.getenv("DB_NAME", "schoolsystem")
    return bool(db_name and db_name.startswith("test_") and db_name != live_db)


@override_settings(
    SMS_ENABLED=False,
    CACHES={"default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "teacher-workspace-isolation",
    }},
)
class TeacherWorkspaceTenantIsolationTests(TransactionTestCase):
    databases = {"default"}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if connection.vendor != "postgresql" or not settings.TENANCY_ENABLED:
            raise unittest.SkipTest("PostgreSQL tenancy settings are required.")
        if not _is_isolated_test_db(connection.settings_dict.get("NAME")):
            raise RuntimeError("Use an isolated test_* PostgreSQL database.")
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            if not _is_isolated_test_db(cursor.fetchone()[0]):
                raise RuntimeError("Refusing to provision schemas outside an isolated test DB.")

        photos = TemporaryDirectory(prefix="teacher-tenancy-photos-")
        cls.addClassCleanup(photos.cleanup)
        media_settings = override_settings(
            MEDIA_STORAGE_BACKEND="filesystem",
            PRIVATE_STUDENT_PHOTO_ROOT=photos.name,
        )
        media_settings.enable()
        cls.addClassCleanup(media_settings.disable)
        cls._owned_schemas = []
        # Class cleanups also run if provisioning or fixture creation fails.
        cls.addClassCleanup(cls._drop_owned_schemas)
        suffix = uuid.uuid4().hex
        schools = []
        activate_public()
        for label in ("A", "B"):
            schema = f"teacher_{label.lower()}_{suffix}"
            domain = f"teacher-{label.lower()}-{suffix}.example.test"
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", [schema])
                if cursor.fetchone() or Tenant.objects.filter(schema_name=schema).exists():
                    raise RuntimeError("Refusing to reuse an existing tenant schema.")
            cls._owned_schemas.append(schema)
            call_command(
                "provision_school", f"--name=Teacher Isolation School {label}",
                f"--schema={schema}", f"--domain={domain}",
                "--confirm-domain-verified", verbosity=0,
            )
            tenant = Tenant.objects.get(schema_name=schema)
            Tenant.objects.filter(pk=tenant.pk).update(is_active=True)
            tenant.refresh_from_db()
            TenantSubscription.objects.update_or_create(
                tenant=tenant,
                defaults={"plan_tier": PlanTier.PREMIUM},
            )
            cache.clear()
            schools.append(cls._school_data(tenant, domain, label))
            activate_public()
        cls.school_a, cls.school_b = schools

    @classmethod
    def _school_data(cls, tenant, domain, label):
        with tenant:
            _, term = create_active_calendar()
            users = {}
            # Auth IDs deliberately collide: author/reviewer PK checks alone
            # must not expose the other school's reports.
            for pk, key, role in (
                (101, "teacher", StaffRole.TEACHER),
                (102, "senior", StaffRole.SENIOR_HOUSEMASTER),
            ):
                user = get_user_model().objects.create_user(
                    pk=pk, username=f"isolation-{label.lower()}-{key}",
                    password=PASSWORD, is_active=True,
                    first_name=f"School{label}", last_name=key.title(),
                )
                UserProfile.objects.update_or_create(user=user, defaults={"role": role})
                users[key] = user
            programme = Programme.objects.create(name=f"Isolation Science {label}", code=f"ISO{label}")
            students = []
            for number in (1, 2):
                guardian = Guardian.objects.create(
                    full_name=f"Private Guardian {label}{number}",
                    phone_number=f"+23320{1 if label == 'A' else 2}00000{number}",
                )
                students.append(Student.objects.create(
                    full_name=f"{QUERY} {label}{number}",
                    admission_no=f"ISO-{label}-{number}",
                    index_number=f"ISO-IDX-{label}-{number}",
                    gender=Student.Gender.MALE,
                    residency=Student.ResidencyStatus.DAY,
                    status=Student.EnrollmentStatus.ENROLLED,
                    programme=programme,
                    house=House.objects.create(name=f"Isolation House {label}{number}"),
                    guardian=guardian,
                ))
            image = BytesIO()
            Image.new("RGB", (2, 2), "red" if label == "A" else "blue").save(image, "PNG")
            photo_bytes = image.getvalue()
            try:
                students[0].photo.save(f"isolation-{label}.png", ContentFile(photo_bytes))
            finally:
                # Model image validation opens the stored FieldFile. Close our
                # retained fixture's handle so Windows can remove the temp tree.
                students[0].photo.close()
            major = DisciplinaryCode.objects.create(
                code=f"ISO-{label}-MAJOR", name=f"Private category {label}",
                severity=DisciplinaryCode.Severity.MAJOR,
                default_action="Leadership review", is_active=True,
            )
            minor = DisciplinaryCode.objects.create(
                code=f"ISO-{label}-MINOR", name=f"Minor category {label}",
                severity=DisciplinaryCode.Severity.MINOR,
                default_action="Verbal warning", is_active=True,
            )
            report = submit_teacher_incident(
                actor=users["teacher"], student=students[0], code=major,
                description=f"Private report observations from School {label}",
            )
            recorded = submit_teacher_incident(
                actor=users["teacher"], student=students[1], code=minor,
                description=f"Minor observations from School {label}",
            )
            return SimpleNamespace(
                tenant=tenant, domain=domain, users=users, term=term,
                students=students, major=major, report=report, recorded=recorded,
                photo_bytes=photo_bytes,
            )

    def setUp(self):
        activate_public()
        cache.clear()
        self.clients = {}

    def _fixture_teardown(self):
        # No public flush: class-owned tenant schemas retain their Domain rows,
        # and public content types have cross-schema auth_permission references.
        # Mutating tests use new reports or before/after snapshots, not row totals.
        activate_public()

    @classmethod
    def _drop_owned_schemas(cls):
        activate_public()
        Tenant.objects.filter(schema_name__in=cls._owned_schemas).delete()
        with connection.cursor() as cursor:
            for schema in cls._owned_schemas:
                cursor.execute(f"DROP SCHEMA IF EXISTS {connection.ops.quote_name(schema)} CASCADE")
        activate_public()

    def _pairs(self):
        return ((self.school_a, self.school_b), (self.school_b, self.school_a))

    def _client(self, school, role):
        key = (school.domain, role)
        if key not in self.clients:
            client = Client()
            with school.tenant:
                client.force_login(school.users[role])
            self.clients[key] = client
        return self.clients[key]

    def _request(self, school, role, method, path, data=None, **extra):
        client = self._client(school, role)
        activate_public()
        response = getattr(client, method)(path, data=data, HTTP_HOST=school.domain, **extra)
        self.assertEqual(response.wsgi_request.get_host(), school.domain)
        self.assertEqual(response.wsgi_request.tenant.pk, school.tenant.pk)
        self.assertEqual(get_current_schema().schema_name, "public")
        if not path.startswith("/api/"):
            self.assertEqual(response.wsgi_request.user.username, school.users[role].username)
        return response

    @staticmethod
    def _detail(report):
        return f"/teacher/incidents/{report.pk}/"

    @staticmethod
    def _state(school):
        with school.tenant:
            return {
                model.__name__: list(model.objects.order_by("pk").values())
                for model in (TeacherIncidentReport, DisciplinaryRecord, AuditEvent, StaffNotification)
            }

    def _assert_no_foreign_identity(self, response, foreign, *, status_code=200):
        for student in foreign.students:
            for value in (student.full_name, student.guardian.full_name, student.guardian.phone_number):
                self.assertNotContains(response, value, status_code=status_code)

    def test_verified_hosts_resolve_distinct_sessions_despite_matching_auth_ids(self):
        for role, expected_role in (("teacher", StaffRole.TEACHER), ("senior", StaffRole.SENIOR_HOUSEMASTER)):
            self.assertEqual(self.school_a.users[role].pk, self.school_b.users[role].pk)
            for school, _ in self._pairs():
                with self.subTest(host=school.domain, role=role):
                    self.assertTrue(Domain.objects.filter(
                        tenant=school.tenant, domain=school.domain, is_verified=True,
                    ).exists())
                    with school.tenant:
                        self.assertTrue(school.users[role].is_active)
                        self.assertEqual(UserProfile.objects.get(user=school.users[role]).role, expected_role)
                    response = self._request(school, role, "get", "/teacher/incidents/")
                    self.assertEqual(response.status_code, 200)

    def test_lookup_includes_both_local_houses_without_foreign_guardian_data(self):
        # Alternate hosts to exercise connection/cache reuse, including HTMX.
        for school, foreign in (*self._pairs(), (self.school_a, self.school_b)):
            for htmx in (False, True):
                with self.subTest(host=school.domain, htmx=htmx):
                    response = self._request(
                        school, "teacher", "get", "/teacher/students/", {"q": QUERY},
                        HTTP_HX_REQUEST="true" if htmx else "false",
                    )
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(
                        {item["id"] for item in response.context["students"]},
                        {student.pk for student in school.students},
                    )
                    self.assertNotEqual(school.students[0].house_id, school.students[1].house_id)
                    for student in school.students:
                        self.assertContains(response, student.full_name)
                        self.assertNotContains(response, student.guardian.full_name)
                        self.assertNotContains(response, student.guardian.phone_number)
                    self._assert_no_foreign_identity(response, foreign)
                    self.assertIn("no-store", response["Cache-Control"])
            for query in (foreign.students[0].admission_no, foreign.students[0].index_number):
                response = self._request(school, "teacher", "get", "/teacher/students/", {"q": query})
                self.assertEqual(response.context["students"], [])
                self._assert_no_foreign_identity(response, foreign)

    def test_global_search_is_school_local(self):
        for school, foreign in self._pairs():
            response = self._request(school, "teacher", "get", "/search/", {"q": QUERY})
            self.assertEqual(response.status_code, 200)
            for student in school.students:
                self.assertContains(response, student.full_name)
            self.assertContains(response, "/teacher/students/")
            self._assert_no_foreign_identity(response, foreign)
            self.assertEqual(response.context["conduct_records"], [])
            self.assertIn("no-store", response["Cache-Control"])

    def test_incident_selection_and_categories_are_school_local(self):
        for school, foreign in self._pairs():
            search = self._request(school, "teacher", "get", "/teacher/incidents/new/", {"q": QUERY})
            self.assertEqual({row["id"] for row in search.context["students"]}, {s.pk for s in school.students})
            self._assert_no_foreign_identity(search, foreign)
            selected = self._request(school, "teacher", "get", "/teacher/incidents/new/", {
                "student_id": school.students[0].pk,
            })
            self.assertEqual(selected.context["selected_student"].pk, school.students[0].pk)
            self.assertContains(selected, school.major.name)
            self.assertNotContains(selected, foreign.major.name)
            with school.tenant:
                form = selected.context["form"]
                self.assertSetEqual(set(form.fields["student"].queryset.values_list("pk", flat=True)), {s.pk for s in school.students})
                self.assertFalse(form.fields["code"].queryset.filter(pk=foreign.major.pk).exists())
            rejected = self._request(school, "teacher", "get", "/teacher/incidents/new/", {
                "student_id": foreign.students[0].pk,
            })
            self.assertIsNone(rejected.context["selected_student"])
            self._assert_no_foreign_identity(rejected, foreign)

    def test_web_submission_writes_only_to_the_host_school(self):
        for school, foreign in self._pairs():
            before_foreign = self._state(foreign)
            description = f"Local HTTP submission {uuid.uuid4().hex}"
            response = self._request(school, "teacher", "post", "/teacher/incidents/new/", {
                "student": school.students[1].pk, "code": school.major.pk, "description": description,
            })
            self.assertEqual(response.status_code, 302, response.content)
            with school.tenant:
                report = TeacherIncidentReport.objects.get(description=description)
                self.assertEqual(report.student_id, school.students[1].pk)
                self.assertEqual(report.reported_by_id, school.users["teacher"].pk)
                self.assertEqual(report.academic_term_id, school.term.pk)
                self.assertEqual(report.status, TeacherIncidentReport.Status.PENDING)
                self.assertIsNone(report.disciplinary_record_id)
                self.assertEqual(response["Location"], self._detail(report))
            self.assertEqual(self._state(foreign), before_foreign)

    def _assert_foreign_post_rejected(self, field):
        for school, foreign in self._pairs():
            before = (self._state(school), self._state(foreign))
            payload = {"student": school.students[0].pk, "code": school.major.pk, "description": "Foreign selection must be rejected"}
            payload[field] = foreign.students[0].pk if field == "student" else foreign.major.pk
            response = self._request(school, "teacher", "post", "/teacher/incidents/new/", payload)
            self.assertEqual(response.status_code, 200, response.content)
            self.assertIn(field, response.context["form"].errors)
            self._assert_no_foreign_identity(response, foreign)
            self.assertEqual((self._state(school), self._state(foreign)), before)

    def test_foreign_student_uuid_cannot_create_a_report(self):
        self._assert_foreign_post_rejected("student")

    def test_foreign_category_uuid_cannot_create_a_report(self):
        self._assert_foreign_post_rejected("code")

    def test_report_lists_are_local_for_teachers_and_seniors_with_matching_ids(self):
        for school, foreign in self._pairs():
            for role in ("teacher", "senior"):
                with self.subTest(host=school.domain, role=role):
                    response = self._request(school, role, "get", "/teacher/incidents/")
                    self.assertContains(response, str(school.report.pk))
                    self.assertContains(response, str(school.recorded.pk))
                    self.assertNotContains(response, str(foreign.report.pk))
                    self.assertNotContains(response, str(foreign.recorded.pk))
                    self._assert_no_foreign_identity(response, foreign)
                    filtered = self._request(school, role, "get", "/teacher/incidents/", {
                        "q": foreign.students[0].admission_no, "status": "pending",
                    })
                    self.assertEqual(filtered.context["reports_page"].paginator.count, 0)

    def test_foreign_report_detail_is_404_for_teacher_and_senior(self):
        for school, foreign in self._pairs():
            for role in ("teacher", "senior"):
                with self.subTest(host=school.domain, role=role):
                    own = self._request(school, role, "get", self._detail(school.report))
                    self.assertContains(own, school.report.description)
                    self.assertNotContains(own, foreign.report.description)
                    rejected = self._request(school, role, "get", self._detail(foreign.report))
                    self.assertEqual(rejected.status_code, 404)
                    self._assert_no_foreign_identity(rejected, foreign, status_code=404)
                    self.assertNotContains(rejected, foreign.report.description, status_code=404)

    def test_foreign_review_posts_cannot_modify_either_school(self):
        for school, foreign in self._pairs():
            for role in ("teacher", "senior"):
                for decision in ("recorded", "dismissed"):
                    with self.subTest(host=school.domain, role=role, decision=decision):
                        before = (self._state(school), self._state(foreign))
                        response = self._request(school, role, "post", self._detail(foreign.report), {
                            "decision": decision, "decision_notes": "Cross-school review attempt",
                            "action_taken": "Unauthorized sanction",
                        })
                        self.assertEqual(response.status_code, 404)
                        self.assertEqual((self._state(school), self._state(foreign)), before)

    def test_local_senior_review_does_not_change_the_other_school(self):
        for school, foreign in self._pairs():
            before_foreign = self._state(foreign)
            with school.tenant:
                report = submit_teacher_incident(
                    actor=school.users["teacher"], student=school.students[0], code=school.major,
                    description="Local independent review control",
                )
            response = self._request(school, "senior", "post", self._detail(report), {
                "decision": "recorded", "decision_notes": "Local witnesses interviewed",
                "action_taken": "Written warning",
            })
            self.assertEqual(response.status_code, 302, response.content)
            with school.tenant:
                report.refresh_from_db()
                self.assertEqual(report.status, TeacherIncidentReport.Status.RECORDED)
                self.assertEqual(report.reviewed_by_id, school.users["senior"].pk)
                self.assertEqual(report.disciplinary_record.student_id, school.students[0].pk)
                self.assertEqual(report.disciplinary_record.action_taken, "Written warning")
            self.assertEqual(self._state(foreign), before_foreign)

    def test_photos_are_local_and_foreign_ids_are_404(self):
        self.assertNotEqual(self.school_a.photo_bytes, self.school_b.photo_bytes)
        for school, foreign in self._pairs():
            for role in ("teacher", "senior"):
                with self.subTest(host=school.domain, role=role):
                    own = self._request(school, role, "get", f"/students/{school.students[0].pk}/photo/")
                    try:
                        self.assertEqual(own.status_code, 200)
                        self.assertEqual(b"".join(own.streaming_content), school.photo_bytes)
                    finally:
                        own.close()
                    rejected = self._request(school, role, "get", f"/students/{foreign.students[0].pk}/photo/")
                    self.assertEqual(rejected.status_code, 404)
                    self._assert_no_foreign_identity(rejected, foreign, status_code=404)

    def test_direct_services_keep_foreign_objects_out_of_the_current_schema(self):
        for school, foreign in self._pairs():
            before = (self._state(school), self._state(foreign))
            with school.tenant:
                self.assertSetEqual(set(teacher_students(school.users["teacher"]).values_list("pk", flat=True)), {s.pk for s in school.students})
                rows = lookup_teacher_students(school.users["teacher"], QUERY)
                self.assertEqual({row["id"] for row in rows}, {s.pk for s in school.students})
                for role in ("teacher", "senior"):
                    reports = teacher_incidents_for_user(school.users[role])
                    self.assertTrue(reports.filter(pk=school.report.pk).exists())
                    self.assertFalse(reports.filter(pk=foreign.report.pk).exists())
                for student, code, field in (
                    (foreign.students[0], school.major, "student"),
                    (school.students[0], foreign.major, "code"),
                ):
                    with self.assertRaises(ValidationError) as error:
                        submit_teacher_incident(
                            actor=school.users["teacher"], student=student, code=code,
                            description="Foreign object passed directly to service",
                        )
                    self.assertIn(field, error.exception.message_dict)
                with self.assertRaises(TeacherIncidentReport.DoesNotExist):
                    review_teacher_incident(
                        foreign.report, actor=school.users["senior"], decision="recorded",
                        decision_notes="Foreign service review", action_taken="Must not apply",
                    )
            self.assertEqual((self._state(school), self._state(foreign)), before)

    def _api_token(self, school, role):
        response = self._request(school, role, "post", "/api/v1/auth/login/", json.dumps({
            "username": school.users[role].username, "password": PASSWORD,
        }), content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["data"]["user"]["username"], school.users[role].username)
        return response.json()["data"]["token"]

    def test_teacher_web_grants_do_not_expand_mobile_official_conduct_permissions(self):
        for school, foreign in self._pairs():
            self.assertEqual(self._request(school, "teacher", "get", "/teacher/incidents/").status_code, 200)
            teacher_token = self._api_token(school, "teacher")
            senior_token = self._api_token(school, "senior")
            own_detail = f"/api/v1/conduct/{school.recorded.disciplinary_record_id}/"
            foreign_detail = f"/api/v1/conduct/{foreign.recorded.disciplinary_record_id}/"
            # A real official record and allowed reviewer prove these are the
            # mounted conduct endpoints, not an unrelated 403/404 or failed login.
            for path in ("/api/v1/conduct/", own_detail):
                allowed = self._request(school, "senior", "get", path, HTTP_AUTHORIZATION=f"Bearer {senior_token}")
                self.assertEqual(allowed.status_code, 200, allowed.content)
                self.assertNotIn(str(foreign.recorded.disciplinary_record_id), allowed.content.decode())
            before = (self._state(school), self._state(foreign))
            for method, path, payload in (
                ("get", "/api/v1/conduct/", None),
                ("get", own_detail, None),
                ("get", foreign_detail, None),
                ("post", "/api/v1/conduct/", json.dumps({
                    "student": str(school.students[0].pk), "offense": "Unauthorized mobile entry",
                    "severity": "Minor", "description": "Must not be recorded", "action_taken": "Warning",
                })),
            ):
                with self.subTest(host=school.domain, method=method, path=path):
                    extra = {"content_type": "application/json"} if method == "post" else {}
                    session_only = self._request(school, "teacher", method, path, payload, **extra)
                    self.assertEqual(session_only.status_code, 401)
                    self.assertEqual(session_only.json()["error"]["code"], "authentication_required")
                    forbidden = self._request(school, "teacher", method, path, payload,
                                              HTTP_AUTHORIZATION=f"Bearer {teacher_token}", **extra)
                    self.assertEqual(forbidden.status_code, 403, forbidden.content)
                    self.assertEqual(forbidden.json()["error"]["code"], "role_forbidden")
            self.assertEqual((self._state(school), self._state(foreign)), before)

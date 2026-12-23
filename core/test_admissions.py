from datetime import date
import unittest
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from core.models import (
    AcademicYear,
    AcademicTerm,
    AdmissionApplication,
    AdmissionApplicationDocument,
    AdmissionDocumentRequirement,
    AuditEvent,
    Campus,
    ClassGroup,
    Programme,
    SchoolConfiguration,
    SchoolLevel,
    StaffRole,
    Student,
    UserProfile,
)


class AdmissionApplicationWorkflowTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_user(
            username="admissions-admin",
            password="password123",
        )
        UserProfile.objects.update_or_create(
            user=self.admin,
            defaults={"role": StaffRole.ADMIN},
        )
        self.client.force_login(self.admin)
        self.academic_year = AcademicYear.objects.create(
            start_date=date(2027, 1, 1),
            end_date=date(2027, 12, 31),
            is_current=True,
        )
        AcademicTerm.objects.create(
            academic_year=self.academic_year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=date(2027, 1, 1),
            end_date=date(2027, 4, 30),
            is_current=True,
        )
        self.programme = Programme.objects.create(
            name="General Science",
            code="GSCI",
        )
        self.class_group = ClassGroup.objects.create(
            name="1A1",
            programme=self.programme,
        )
        self.document_requirement = AdmissionDocumentRequirement.objects.create(
            name="Placement letter",
            is_required=True,
        )
        self.application_data = {
            "applicant_full_name": "Ama Mensah",
            "applicant_gender": Student.Gender.FEMALE,
            "date_of_birth": "2012-06-05",
            "programme": str(self.programme.pk),
            "academic_year": str(self.academic_year.pk),
            "guardian_full_name": "Akosua Mensah",
            "guardian_phone_number": "0240000000",
        }

    def _create_pending_application(self, applicant_name="Ama Mensah"):
        application_data = dict(
            self.application_data,
            applicant_full_name=applicant_name,
        )
        response = self.client.post(
            reverse("core:admission_create"),
            application_data,
        )
        application = AdmissionApplication.objects.get(
            applicant_full_name=applicant_name,
        )
        self.assertRedirects(
            response,
            reverse("core:admission_detail", args=[application.pk]),
        )
        return application

    def test_new_application_form_renders_wizard_and_local_draft_actions(self):
        response = self.client.get(reverse("core:admission_create"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'aria-label="Admission application progress"')
        self.assertContains(response, "Applicant details")
        self.assertContains(response, "Intended entry")
        self.assertContains(response, "Guardian and review")
        self.assertContains(response, "data-dirty-form")
        self.assertContains(response, "data-save-draft")
        self.assertContains(response, "data-draft-exit-save")
        self.assertContains(response, "data-draft-exit-discard")
        self.assertContains(response, "data-draft-exit-stay")

    def test_single_level_school_needs_no_level_or_campus_choice(self):
        response = self.client.get(reverse("core:admission_create"))
        self.assertNotContains(response, 'name="school_level"')
        self.assertNotContains(response, 'name="campus"')

        application = self._create_pending_application()
        self.assertEqual(application.school_level, SchoolLevel.SHS)

        self.application_data["programme"] = ""
        response = self.client.post(
            reverse("core:admission_create"), self.application_data
        )
        self.assertIn("programme", response.context["form"].errors)

    def test_multi_level_school_records_level_and_campus(self):
        school = SchoolConfiguration.get_solo()
        school.enabled_levels = [SchoolLevel.JHS, SchoolLevel.SHS]
        school.save()
        cache.clear()
        campus = Campus.objects.create(name="Main", code="MAIN")
        response = self.client.get(reverse("core:admission_create"))
        self.assertContains(response, 'name="school_level"')
        self.assertContains(response, 'name="campus"')

        self.client.post(
            reverse("core:admission_create"),
            {
                **self.application_data,
                "school_level": SchoolLevel.JHS,
                "programme": "",
                "campus": campus.pk,
            },
        )
        application = AdmissionApplication.objects.get()
        self.assertEqual(application.school_level, SchoolLevel.JHS)
        self.assertEqual(application.campus, campus)
        self.assertIsNone(application.programme)

        response = self.client.post(
            reverse("core:admission_create"),
            {**self.application_data, "school_level": ""},
        )
        self.assertIn("school_level", response.context["form"].errors)

    def test_admin_can_submit_and_list_an_admission_application(self):
        application = self._create_pending_application()
        self.assertEqual(
            application.status,
            AdmissionApplication.Status.PENDING,
        )
        self.assertEqual(application.created_by, self.admin)
        self.assertEqual(application.applicant_full_name, "Ama Mensah")
        self.assertEqual(application.guardian_phone_number, "+233240000000")
        self.assertFalse(Student.objects.exists())
        self.assertEqual(
            list(
                application.document_checklist.values_list(
                    "name_snapshot",
                    flat=True,
                )
            ),
            ["Placement letter"],
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.ADMIN_EDIT,
                target_type="AdmissionApplication",
                target_id=str(application.pk),
                metadata__event="application_created",
            ).exists()
        )

        listing = self.client.get(reverse("core:admissions"))
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, "Ama Mensah")
        self.assertContains(
            listing,
            reverse("core:admission_detail", args=[application.pk]),
        )

    def test_requirements_are_configurable_and_snapshotted_per_application(self):
        response = self.client.post(
            reverse("core:admission_requirements"),
            {
                "name": "Birth certificate",
                "description": "Copy verified by school staff.",
                "is_required": "on",
                "sort_order": "2",
                "is_active": "on",
            },
        )
        self.assertRedirects(response, reverse("core:admission_requirements"))

        application = self._create_pending_application()
        self.assertEqual(
            set(application.document_checklist.values_list("name_snapshot", flat=True)),
            {"Placement letter", "Birth certificate"},
        )
        self.assertEqual(
            application.document_checklist.get(
                name_snapshot="Birth certificate"
            ).description_snapshot,
            "Copy verified by school staff.",
        )

        self.document_requirement.is_active = False
        self.document_requirement.save(update_fields=("is_active", "updated_at"))
        next_application = self._create_pending_application("Yaw Boateng")
        self.assertEqual(
            set(
                next_application.document_checklist.values_list(
                    "name_snapshot",
                    flat=True,
                )
            ),
            {"Birth certificate"},
        )
        self.assertEqual(application.document_checklist.count(), 2)

    def test_document_requirement_sort_order_must_be_positive(self):
        response = self.client.get(reverse("core:admission_requirements"))
        self.assertEqual(response.context["form"]["sort_order"].value(), 1)

        response = self.client.post(
            reverse("core:admission_requirements"),
            {
                "name": "Invalid order",
                "sort_order": "0",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].has_error("sort_order"))
        self.assertFalse(
            AdmissionDocumentRequirement.objects.filter(
                name="Invalid order",
            ).exists()
        )

    def test_admin_can_decide_once_and_decision_is_audited(self):
        application = self._create_pending_application()
        document = application.document_checklist.get()
        self.client.post(
            reverse(
                "core:admission_document_update",
                args=[application.pk, document.pk],
            ),
            {"action": "received"},
        )
        self.client.post(
            reverse(
                "core:admission_document_update",
                args=[application.pk, document.pk],
            ),
            {"action": "verify"},
        )
        response = self.client.post(
            reverse("core:admission_decide", args=[application.pk]),
            {
                "decision": AdmissionApplication.Status.ACCEPTED,
                "decision_reason": "Eligible for the selected programme.",
            },
        )

        self.assertRedirects(
            response,
            reverse("core:admission_detail", args=[application.pk]),
        )
        application.refresh_from_db()
        self.assertEqual(
            application.status,
            AdmissionApplication.Status.ACCEPTED,
        )
        self.assertEqual(application.decided_by, self.admin)
        self.assertIsNotNone(application.decided_at)
        decision_event = AuditEvent.objects.get(
            metadata__event="application_decision",
            target_type="AdmissionApplication",
            target_id=str(application.pk),
        )
        self.assertEqual(decision_event.actor, self.admin)
        self.assertEqual(
            decision_event.metadata["actor_display_name"],
            self.admin.get_username(),
        )

        declined_application = self._create_pending_application("Yaw Boateng")
        self.client.post(
            reverse("core:admission_decide", args=[declined_application.pk]),
            {
                "decision": AdmissionApplication.Status.DECLINED,
                "decision_reason": "The application is incomplete.",
            },
        )
        declined_application.refresh_from_db()
        self.assertEqual(
            declined_application.status,
            AdmissionApplication.Status.DECLINED,
        )
        self.assertEqual(declined_application.decided_by, self.admin)

        self.client.post(
            reverse("core:admission_decide", args=[application.pk]),
            {
                "decision": AdmissionApplication.Status.DECLINED,
                "decision_reason": "Attempt to change a final decision.",
            },
        )
        application.refresh_from_db()
        self.assertEqual(
            application.status,
            AdmissionApplication.Status.ACCEPTED,
        )
        self.assertEqual(
            AuditEvent.objects.filter(
                target_type="AdmissionApplication",
                target_id=str(application.pk),
            ).count(),
            2,
        )

    def test_registration_requires_verified_documents_and_prefills_student_form(self):
        application = self._create_pending_application()
        document = application.document_checklist.get()
        register_url = reverse("core:admission_register", args=[application.pk])

        response = self.client.get(register_url)
        self.assertRedirects(
            response,
            reverse("core:admission_detail", args=[application.pk]),
        )
        self.assertFalse(Student.objects.exists())
        response = self.client.post(
            reverse("core:admission_decide", args=[application.pk]),
            {
                "decision": AdmissionApplication.Status.ACCEPTED,
                "decision_reason": "Eligible for the selected programme.",
            },
        )
        self.assertRedirects(
            response,
            reverse("core:admission_detail", args=[application.pk]),
        )
        application.refresh_from_db()
        self.assertEqual(application.status, AdmissionApplication.Status.PENDING)

        self.client.post(
            reverse(
                "core:admission_document_update",
                args=[application.pk, document.pk],
            ),
            {"action": "received"},
        )
        self.client.post(
            reverse(
                "core:admission_document_update",
                args=[application.pk, document.pk],
            ),
            {"action": "verify"},
        )
        self.client.post(
            reverse("core:admission_decide", args=[application.pk]),
            {
                "decision": AdmissionApplication.Status.ACCEPTED,
                "decision_reason": "Eligible for the selected programme.",
            },
        )

        response = self.client.get(register_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["form"]["full_name"].value(),
            "Ama Mensah",
        )
        self.assertEqual(
            response.context["form"]["guardian_name"].value(),
            "Akosua Mensah",
        )
        self.assertContains(response, "Complete registration for Ama Mensah")

        response = self.client.post(
            register_url,
            {
                "admission_no": "ADM-2027-001",
                "index_number": "IDX-2027-001",
                "full_name": "Ama Mensah",
                "gender": Student.Gender.FEMALE,
                "date_of_birth": "2012-06-05",
                "programme": str(self.programme.pk),
                "class_group": str(self.class_group.pk),
                "residency": Student.ResidencyStatus.DAY,
                "guardian_name": "Akosua Mensah",
                "guardian_phone": "+233240000000",
            },
        )

        self.assertRedirects(
            response,
            reverse("core:admission_detail", args=[application.pk]),
        )
        application.refresh_from_db()
        student = Student.objects.get(admission_no="ADM-2027-001")
        self.assertEqual(application.status, AdmissionApplication.Status.REGISTERED)
        self.assertEqual(application.student, student)
        self.assertEqual(application.registered_by, self.admin)
        self.assertIsNotNone(application.registered_at)
        self.assertEqual(student.full_name, application.applicant_full_name)

        response = self.client.get(register_url)
        self.assertRedirects(
            response,
            reverse("core:admission_detail", args=[application.pk]),
        )
        self.assertEqual(Student.objects.count(), 1)

    def test_document_cannot_be_verified_before_it_is_received(self):
        application = self._create_pending_application()
        document = application.document_checklist.get()

        response = self.client.post(
            reverse(
                "core:admission_document_update",
                args=[application.pk, document.pk],
            ),
            {"action": "verify"},
        )

        self.assertRedirects(
            response,
            reverse("core:admission_detail", args=[application.pk]),
        )
        document.refresh_from_db()
        self.assertIsNone(document.received_at)
        self.assertIsNone(document.verified_at)

    def test_invalid_guardian_phone_does_not_create_an_application(self):
        self.application_data["guardian_phone_number"] = "not-a-phone"

        response = self.client.post(
            reverse("core:admission_create"),
            self.application_data,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Enter a valid phone number")
        self.assertFalse(AdmissionApplication.objects.exists())

    def test_non_admin_cannot_view_create_or_decide_applications(self):
        staff_user = get_user_model().objects.create_user(
            username="admissions-housemaster",
            password="password123",
        )
        UserProfile.objects.update_or_create(
            user=staff_user,
            defaults={"role": StaffRole.HOUSEMASTER},
        )
        self.client.force_login(staff_user)

        for response in (
            self.client.get(reverse("core:admissions")),
            self.client.get(reverse("core:admission_create")),
            self.client.get(reverse("core:admission_requirements")),
            self.client.post(
                reverse("core:admission_decide", args=[uuid4()]),
                {
                    "decision": AdmissionApplication.Status.ACCEPTED,
                    "decision_reason": "Unauthorized.",
                },
            ),
        ):
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response["Location"], reverse("core:dashboard"))


class AdmissionApplicationTenantIsolationTests(TransactionTestCase):
    databases = {"default"}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from django.conf import settings

        if connection.vendor != "postgresql" or not settings.TENANCY_ENABLED:
            raise unittest.SkipTest(
                "Run with PostgreSQL and schoolsystem.settings.tenancy_test."
            )

        from tenancy.models import Tenant

        suffix = uuid4().hex[:10]
        cls.schema_a = f"admission_a_{suffix}"
        cls.schema_b = f"admission_b_{suffix}"
        for schema, domain, name in (
            (
                cls.schema_a,
                f"admission-a-{suffix}.example.test",
                "Admissions Tenant A",
            ),
            (
                cls.schema_b,
                f"admission-b-{suffix}.example.test",
                "Admissions Tenant B",
            ),
        ):
            call_command(
                "provision_school",
                f"--name={name}",
                f"--schema={schema}",
                f"--domain={domain}",
                "--confirm-domain-verified",
                verbosity=0,
            )

        cls.tenant_a = Tenant.objects.get(schema_name=cls.schema_a)
        cls.tenant_b = Tenant.objects.get(schema_name=cls.schema_b)
        from django_pgschemas.schema import activate_public

        activate_public()

    def test_application_records_are_isolated_by_tenant_schema(self):
        from django_pgschemas.schema import activate_public

        user_model = get_user_model()
        with self.tenant_a:
            applicant_user = user_model.objects.create_user(username="admission-a")
            programme = Programme.objects.create(name="General Science")
            requirement = AdmissionDocumentRequirement.objects.create(
                name="Placement letter",
            )
            academic_year = AcademicYear.objects.create(
                start_date=date(2027, 1, 1),
                end_date=date(2027, 12, 31),
            )
            AdmissionApplication.objects.create(
                applicant_full_name="Ama Mensah",
                applicant_gender=Student.Gender.FEMALE,
                programme=programme,
                academic_year=academic_year,
                guardian_full_name="Akosua Mensah",
                guardian_phone_number="0240000000",
                created_by=applicant_user,
            )
            AdmissionApplicationDocument.objects.create(
                application=AdmissionApplication.objects.get(
                    applicant_full_name="Ama Mensah"
                ),
                requirement=requirement,
                name_snapshot=requirement.name,
                is_required_snapshot=requirement.is_required,
                sort_order=requirement.sort_order,
            )

        with self.tenant_a:
            self.assertEqual(AdmissionApplication.objects.count(), 1)
            self.assertEqual(AdmissionDocumentRequirement.objects.count(), 1)
            self.assertEqual(AdmissionApplicationDocument.objects.count(), 1)
        with self.tenant_b:
            self.assertEqual(AdmissionApplication.objects.count(), 0)
            self.assertEqual(AdmissionDocumentRequirement.objects.count(), 0)
            self.assertEqual(AdmissionApplicationDocument.objects.count(), 0)
        activate_public()

    def _fixture_teardown(self):
        from django_pgschemas.schema import activate_public

        activate_public()

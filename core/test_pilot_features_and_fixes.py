"""Tests for pilot features and audit fixes.

Covers:
1. Phone-call / verbal guardian consent recording by Housemasters/Admins.
2. CSSPS placement list import aliases and auto-admission number from index number.
3. Gate visitor registration, check-out, and printable register.
4. Roll-call printable muster sheet and Gate daily movement handover sheet.
5. Daily morning boarding digest service and task.
6. PWA Webmanifest JSON endpoint.
7. Header context processor cache invalidation.
"""

import io
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.core.cache import cache
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import (
    create_guardian,
    create_house,
    create_school,
    create_staff,
    create_student,
)
from core.context_processors import header_context
from core.models import (
    AuditEvent,
    ClassGroup,
    DisciplinaryRecord,
    Dormitory,
    DormitoryRoom,
    Exeat,
    ExeatMovement,
    ExeatReview,
    GateVisitorLog,
    Programme,
    StaffNotification,
    StaffRole,
    Student,
)
from core.services.daily_digest import generate_daily_boarding_digest
from core.services.guardian_decisions import (
    record_guardian_decision,
    record_guardian_phone_decision,
)
from core.services.student_import import validate_student_roster, import_student_roster
from core.tasks import backup_active_tenants
from core.testing import ensure_active_calendar


class PilotFeaturesAndFixesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.school = create_school()
        self.year, self.term = ensure_active_calendar()
        self.house = create_house("Aggrey House")
        self.programme = Programme.objects.create(name="General Arts")
        self.class_group = ClassGroup.objects.create(name="1 Arts 1", programme=self.programme)

        # Admin user
        self.admin_user = create_staff("Admin Officer", role=StaffRole.ADMIN)

        # Housemaster user (assigned to Aggrey House)
        self.housemaster_user = create_staff(
            "Kwame Housemaster",
            role=StaffRole.HOUSEMASTER,
            house=self.house,
        )

        # Gate Officer user
        self.gate_officer_user = create_staff(
            "Kofi Guard",
            role=StaffRole.GATE_OFFICER,
        )

        # Guardian and Student
        self.guardian = create_guardian(phone_number="+233244111222")
        self.student = create_student(
            "AGG-001",
            full_name="Kofi Mensah",
            house=self.house,
            class_group=self.class_group,
            programme=self.programme,
            guardian=self.guardian,
            residency=Student.ResidencyStatus.BOARDING,
        )
        self.housemaster_user.profile.roll_call_dormitories.add(self.student.dormitory)

        self.client = Client()

    def _create_pending_exeat(self):
        now = timezone.now()
        return Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Medical clinic visit",
            destination="Cape Coast Teaching Hospital",
            expected_departure=now + timedelta(hours=1),
            expected_return=now + timedelta(hours=5),
            status=Exeat.Status.PENDING,
            guardian_decision_phone="0244111222",
            guardian_decision_token_hash="fakehash" * 4,
        )

    # 1. Phone-call guardian consent recording
    def test_record_guardian_phone_decision_service(self):
        exeat = self._create_pending_exeat()
        updated = record_guardian_phone_decision(
            exeat,
            "approved",
            actor=self.housemaster_user,
            phone_number="0244999888",
            notes="Called mother directly; confirmed appointment.",
        )
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, "approved")
        self.assertEqual(exeat.guardian_decision_channel, Exeat.GuardianDecisionChannel.PHONE_CALL)
        self.assertEqual(exeat.guardian_decision_phone, "0244999888")
        self.assertEqual(exeat.guardian_decision_recorded_by, self.housemaster_user)
        self.assertEqual(exeat.guardian_decision_notes, "Called mother directly; confirmed appointment.")
        self.assertFalse(exeat.guardian_decision_token_hash)

        # Audit event created
        audit = AuditEvent.objects.filter(
            action=AuditEvent.Action.GUARDIAN_DECISION_RECORDED,
            actor=self.housemaster_user,
        ).first()
        self.assertIsNotNone(audit)
        self.assertEqual(audit.metadata.get("channel"), "phone_call")
        self.assertEqual(audit.metadata.get("decision"), "approved")

    def test_record_guardian_phone_decision_view_authorized(self):
        exeat = self._create_pending_exeat()
        self.client.force_login(self.housemaster_user)
        url = reverse("core:exeat_record_guardian_decision", kwargs={"pk": exeat.pk})
        response = self.client.post(
            url,
            {
                "phone": "0244111222",
                "decision": "approved",
                "notes": "Verified by telephone with father.",
            },
        )
        self.assertRedirects(response, reverse("core:exeat_detail", kwargs={"pk": exeat.pk}))
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, "approved")
        self.assertEqual(exeat.guardian_decision_channel, Exeat.GuardianDecisionChannel.PHONE_CALL)

    # 2. Gate visitor register & checkout
    def test_gate_visitor_checkin_and_checkout(self):
        self.client.force_login(self.gate_officer_user)
        visitors_url = reverse("core:gate_visitors")

        # GET visitors page
        response = self.client.get(visitors_url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "core/operations/gate_visitors.html")

        # POST check-in new visitor
        post_data = {
            "visitor_name": "Esi Mensah",
            "visitor_phone": "0244555666",
            "visitor_id_number": "GHA-123456789-1",
            "relationship": "Parent/Guardian",
            "purpose": "Drop off medication",
            "host_name": "Senior Housemaster",
            "badge_number": "TAG-12",
            "gate_station": "Main Gate",
            "notes": "Allowed 20 min stay",
        }
        res = self.client.post(visitors_url, post_data)
        self.assertRedirects(res, visitors_url)

        visitor = GateVisitorLog.objects.filter(visitor_name="Esi Mensah").first()
        self.assertIsNotNone(visitor)
        self.assertTrue(visitor.is_on_campus)
        self.assertEqual(visitor.badge_number, "TAG-12")
        self.assertIsNone(visitor.checked_out_at)

        # Checkout visitor
        checkout_url = reverse("core:gate_visitor_checkout", kwargs={"pk": visitor.pk})
        checkout_res = self.client.post(checkout_url, {"next": visitors_url})
        self.assertRedirects(checkout_res, visitors_url)

        visitor.refresh_from_db()
        self.assertFalse(visitor.is_on_campus)
        self.assertIsNotNone(visitor.checked_out_at)
        self.assertEqual(visitor.checked_out_by, self.gate_officer_user)

    def test_gate_visitors_print_view(self):
        self.client.force_login(self.gate_officer_user)
        print_url = reverse("core:gate_visitors_print")
        response = self.client.get(print_url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "core/operations/gate_visitors_print.html")

    # 3. Roll-call & gate printable sheets
    def test_roll_call_print_sheet_view(self):
        self.client.force_login(self.housemaster_user)
        url = reverse("core:roll_call_print_sheet")
        response = self.client.get(f"{url}?house={self.house.pk}")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "core/operations/roll_call_print_sheet.html")
        self.assertContains(response, self.house.name)
        self.assertContains(response, self.student.full_name)

    def test_gate_print_sheet_view(self):
        self.client.force_login(self.gate_officer_user)
        url = reverse("core:gate_print_sheet")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "core/operations/gate_print_sheet.html")

    # 4. CSSPS Placement List Import support
    def test_cssps_placement_import_aliases_and_auto_admission(self):
        # CSV with CSSPS style column headers: BECE Index No, Candidate Name, Sex, Boarding Status, Course
        csv_content = (
            "BECE Index No,Candidate Name,Sex,Boarding Status,Course,Emergency Contact\n"
            "1023456789,Ama Serwaa,F,Day,General Arts,0200112233\n"
        )
        from django.core.files.uploadedfile import SimpleUploadedFile

        csv_file = SimpleUploadedFile(
            "cssps_placement.csv",
            csv_content.encode("utf-8"),
            content_type="text/csv",
        )

        validation = validate_student_roster(
            csv_file,
            auto_admission_from_index=True,
        )
        self.assertTrue(validation.is_valid, validation.errors)
        self.assertEqual(validation.row_count, 1)

        # Import the roster
        csv_file.seek(0)
        created_count, errors = import_student_roster(
            csv_file,
            auto_admission_from_index=True,
        )
        self.assertEqual(errors, [])
        self.assertEqual(created_count, 1)

        imported = Student.objects.filter(admission_no="1023456789").first()
        self.assertIsNotNone(imported)
        self.assertEqual(imported.full_name, "Ama Serwaa")
        self.assertEqual(imported.residency, Student.ResidencyStatus.DAY)

    # 5. Daily boarding digest service
    def test_daily_boarding_digest_calculation(self):
        created_count = generate_daily_boarding_digest()
        self.assertGreaterEqual(created_count, 0)

    def test_daily_digest_counts_overdue_emergency_reviews_for_reviewers(self):
        senior = create_staff("Digest Senior", role=StaffRole.SENIOR_HOUSEMASTER)
        now = timezone.now()
        ExeatReview.objects.create(
            exeat=self._create_pending_exeat(),
            review_type=ExeatReview.ReviewType.EMERGENCY_OVERRIDE,
            reason="Urgent",
            authorized_by=senior,
            authorized_at=now - timedelta(hours=25),
            due_at=now - timedelta(hours=1),
        )

        generate_daily_boarding_digest()

        note = "1 emergency review(s) overdue."
        for user, expected in (
            (self.admin_user, True),
            (senior, False),
            (self.housemaster_user, False),
        ):
            with self.subTest(user=user.username):
                digest = StaffNotification.objects.get(
                    user=user, kind=StaffNotification.Kind.DAILY_DIGEST
                )
                self.assertEqual(note in digest.message, expected)

    # 6. PWA Webmanifest JSON endpoint & Service Worker
    def test_pwa_manifest_endpoint(self):
        url = reverse("core:pwa_manifest")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/manifest+json")
        data = response.json()
        self.assertEqual(data["display"], "standalone")
        self.assertIn("icons", data)
        sizes = {icon.get("sizes") for icon in data["icons"]}
        self.assertTrue({"192x192", "512x512"}.issubset(sizes))
        self.assertIn("name", data)

        favicons_dir = Path(settings.BASE_DIR) / "static" / "favicons"
        self.assertTrue((favicons_dir / "android-chrome-192x192.png").is_file())
        self.assertTrue((favicons_dir / "android-chrome-512x512.png").is_file())

    def test_pwa_service_worker_endpoint(self):
        response = self.client.get(reverse("core:pwa_service_worker"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("application/javascript", response["Content-Type"])
        self.assertEqual(response["Service-Worker-Allowed"], "/")
        self.assertContains(response, "url.pathname.startsWith('/static/')")
        self.assertNotContains(response, "/operations/roll-call/print-sheet/")

    # 7. Backup task tenant_backup argument & error notification context
    @override_settings(TENANCY_ENABLED=True)
    @patch("django.core.management.call_command")
    @patch("tenancy.models.Tenant.objects.filter")
    def test_backup_active_tenants_uses_schema_option_and_notifies_in_tenant(
        self, mock_filter, mock_call_command
    ):
        mock_tenant = MagicMock()
        mock_tenant.name = "Accra High"
        mock_tenant.schema_name = "accra_high"
        mock_tenant.__enter__.return_value = mock_tenant
        mock_tenant.__exit__.return_value = False
        mock_filter.return_value = [mock_tenant]

        result = backup_active_tenants()
        self.assertEqual(result["backed_up"], 1)
        self.assertEqual(result["errors"], 0)
        mock_call_command.assert_called_once_with(
            "tenant_backup",
            schema="accra_high",
            include_media=True,
            allow_empty_media=True,
            verify=True,
            offsite=False,
            verbosity=0,
        )

        # Simulate backup failure -> enters tenant context & notifies admins
        mock_call_command.reset_mock()
        mock_call_command.side_effect = RuntimeError("pg_dump missing")
        result = backup_active_tenants()
        self.assertEqual(result["backed_up"], 0)
        self.assertEqual(result["errors"], 1)
        mock_tenant.__enter__.assert_called_once()
        self.assertTrue(
            StaffNotification.objects.filter(
                user=self.admin_user,
                kind=StaffNotification.Kind.SYSTEM_ALERT,
                title="Scheduled Backup Alert",
            ).exists()
        )

        mock_call_command.reset_mock()
        mock_call_command.side_effect = None
        mock_call_command.return_value = {
            "status": "failed",
            "error": "pg_restore verification failed",
        }
        result = backup_active_tenants()
        self.assertEqual(result["backed_up"], 0)
        self.assertEqual(result["errors"], 1)

    # 8. Physical departure semantics on daily digest and gate print sheet
    def test_daily_digest_and_gate_print_sheet_distinguish_departed_vs_awaiting(self):
        # Midday, so the departure below is always on today's sheet.
        now = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
        clock = patch("django.utils.timezone.now", return_value=now)
        clock.start()
        self.addCleanup(clock.stop)
        departed_student = create_student(
            "AGG-002",
            full_name="Yaw Boateng",
            house=self.house,
            class_group=self.class_group,
            programme=self.programme,
            guardian=self.guardian,
            residency=Student.ResidencyStatus.BOARDING,
        )

        # Approved pass NOT physically departed (expected_return already passed)
        awaiting_exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Bank errand",
            destination="Cape Coast",
            expected_departure=now - timedelta(hours=3),
            expected_return=now - timedelta(hours=1),
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster_user.housemaster,
            is_active=True,
        )
        ExeatMovement.objects.create(exeat=awaiting_exeat)

        # Approved pass physically departed and overdue
        departed_exeat = Exeat.objects.create(
            student=departed_student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Hospital review",
            destination="Regional Hospital",
            expected_departure=now - timedelta(hours=4),
            expected_return=now - timedelta(hours=1),
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster_user.housemaster,
            is_active=True,
        )
        ExeatMovement.objects.create(
            exeat=departed_exeat,
            actual_departure=now - timedelta(hours=3, minutes=45),
        )

        created = generate_daily_boarding_digest()
        self.assertGreater(created, 0)
        hm_digest = StaffNotification.objects.get(
            user=self.housemaster_user,
            kind=StaffNotification.Kind.DAILY_DIGEST,
        )
        self.assertIn("1 student(s) currently out (1 overdue).", hm_digest.message)
        self.assertIn("1 approved pass(es) awaiting departure.", hm_digest.message)

        self.client.force_login(self.gate_officer_user)
        resp = self.client.get(reverse("core:gate_print_sheet"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Gate Officer")
        self.assertEqual(resp.context["out_count"], 1)
        self.assertEqual(resp.context["awaiting_departure_count"], 1)
        self.assertEqual([e.pk for e in resp.context["currently_out"]], [departed_exeat.pk])
        self.assertEqual(
            [e.pk for e in resp.context["awaiting_departure"]], [awaiting_exeat.pk]
        )

    # 9. Header cache invalidation & phone_number + safe redirect
    def test_header_context_cache_invalidation_on_notification_read(self):
        note = StaffNotification.objects.create(
            user=self.housemaster_user,
            kind=StaffNotification.Kind.GENERAL,
            title="Test Alert",
            message="Unread alert",
        )
        rf = RequestFactory()
        req = rf.get("/")
        req.user = self.housemaster_user

        ctx1 = header_context(req)
        before_count = ctx1["notification_count"]
        self.assertGreaterEqual(before_count, 1)

        self.client.force_login(self.housemaster_user)
        self.client.post(reverse("core:notification_read", args=[note.pk]))

        ctx2 = header_context(req)
        self.assertEqual(ctx2["notification_count"], before_count - 1)

    def test_guardian_phone_decision_accepts_phone_number_and_blocks_open_redirect(self):
        exeat = self._create_pending_exeat()
        self.client.force_login(self.housemaster_user)
        detail_resp = self.client.get(reverse("core:exeat_detail", kwargs={"pk": exeat.pk}))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertContains(detail_resp, 'name="phone_number"')

        url = reverse("core:exeat_record_guardian_decision", kwargs={"pk": exeat.pk})
        response = self.client.post(
            url,
            {
                "phone_number": "0244777888",
                "decision": "rejected",
                "notes": "Mother declined permission.",
                "next": "https://evil.example.com/phish",
            },
        )
        self.assertRedirects(
            response,
            reverse("core:exeat_detail", kwargs={"pk": exeat.pk}),
            fetch_redirect_response=False,
        )
        exeat.refresh_from_db()
        self.assertEqual(exeat.guardian_decision, "rejected")
        self.assertEqual(exeat.guardian_decision_phone, "0244777888")

    # 10. Gate visitor security, overnight visibility, bulk checkout, & student search
    def test_gate_visitor_endpoints_reject_unauthorized_roles_and_open_redirects(self):
        visitor = GateVisitorLog.objects.create(
            visitor_name="Kojo Antwi",
            visitor_phone="0244000111",
            purpose="Visit son",
            checked_in_at=timezone.now(),
        )
        self.client.force_login(self.housemaster_user)

        for method_call in (
            lambda: self.client.post(
                reverse("core:gate_visitor_checkout", args=[visitor.pk])
            ),
            lambda: self.client.post(reverse("core:gate_visitor_bulk_checkout")),
            lambda: self.client.get(reverse("core:gate_visitors_print")),
        ):
            resp = method_call()
            self.assertRedirects(
                resp, reverse("core:dashboard"), fetch_redirect_response=False
            )

        visitor.refresh_from_db()
        self.assertIsNone(visitor.checked_out_at)

        # Gate officer open-redirect protection
        self.client.force_login(self.gate_officer_user)
        resp = self.client.post(
            reverse("core:gate_visitor_checkout", args=[visitor.pk]),
            {"next": "https://evil.example.com/steal"},
        )
        self.assertRedirects(
            resp, reverse("core:gate_visitors"), fetch_redirect_response=False
        )
        visitor.refresh_from_db()
        self.assertIsNotNone(visitor.checked_out_at)

    def test_overnight_overstay_visitors_visible_and_bulk_checkout(self):
        now = timezone.now()
        overnight_visitor = GateVisitorLog.objects.create(
            visitor_name="Yesterday Guest",
            visitor_phone="0201112223",
            purpose="Evening visit",
            checked_in_at=now - timedelta(days=1, hours=2),
        )
        overstay_visitor = GateVisitorLog.objects.create(
            visitor_name="Long Stay Guest",
            visitor_phone="0209998887",
            purpose="Contractor work",
            checked_in_at=now - timedelta(hours=5),
        )

        self.client.force_login(self.gate_officer_user)
        resp = self.client.get(reverse("core:gate_visitors"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["on_campus_count"], 2)
        self.assertEqual(resp.context["overstay_count"], 2)
        self.assertContains(resp, overnight_visitor.visitor_name)
        self.assertContains(resp, overstay_visitor.visitor_name)
        self.assertContains(resp, "Overnight")
        self.assertContains(resp, "Overstay")

        bulk_resp = self.client.post(reverse("core:gate_visitor_bulk_checkout"))
        self.assertRedirects(
            bulk_resp, reverse("core:gate_visitors"), fetch_redirect_response=False
        )
        self.assertEqual(
            GateVisitorLog.objects.filter(checked_out_at__isnull=True).count(), 0
        )

    def test_student_search_visitor_mode_respects_authorization(self):
        self.client.force_login(self.gate_officer_user)
        resp = self.client.get(
            f"{reverse('core:student_search')}?q=Kofi&mode=visitor"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "selectVisitorStudent(")
        self.assertContains(resp, "+233244111222")

        # Housemaster is not gate-visitor authorized; mode=visitor must not bypass scoping
        self.client.force_login(self.housemaster_user)
        hm_resp = self.client.get(
            f"{reverse('core:student_search')}?q=Kofi&mode=visitor"
        )
        self.assertEqual(hm_resp.status_code, 200)
        self.assertNotContains(hm_resp, "selectVisitorStudent(")

    # 11. Conduct CSV formula injection & export audit trail
    def test_conduct_export_sanitizes_formulas_and_logs_audit(self):
        DisciplinaryRecord.objects.create(
            student=self.student,
            academic_term=self.term,
            offense="=CMD('calc')",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Warning",
            description="+SUM(1,2)",
            logged_by=self.housemaster_user.housemaster,
        )
        self.client.force_login(self.housemaster_user)
        resp = self.client.get(reverse("core:conduct_export"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode("utf-8")
        self.assertIn("'=CMD('calc')", body)
        self.assertIn("'+SUM(1,2)", body)
        self.assertTrue(
            AuditEvent.objects.filter(
                actor=self.housemaster_user,
                action=AuditEvent.Action.EXPORT,
                target_type="DisciplinaryRecord",
            ).exists()
        )

    # 12. Approvals hub inline phone consent & bulk room + auto-bunk allocation
    def test_approvals_hub_shows_inline_phone_consent_form(self):
        exeat = self._create_pending_exeat()
        self.client.force_login(self.housemaster_user)
        resp = self.client.get(reverse("core:exeat_approvals"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Log Phone Consent")
        self.assertContains(
            resp, reverse("core:exeat_record_guardian_decision", args=[exeat.pk])
        )

    def test_bulk_room_assignment_auto_allocates_bunk_beds(self):
        dorm = self.student.dormitory
        room = DormitoryRoom.objects.create(
            dormitory=dorm,
            name="Room Alpha",
            capacity=4,
        )
        s1 = create_student(
            "AGG-101",
            full_name="Abena Mensah",
            house=self.house,
            dormitory=dorm,
            class_group=self.class_group,
            programme=self.programme,
            residency=Student.ResidencyStatus.BOARDING,
            gender=Student.Gender.MALE,
        )
        s2 = create_student(
            "AGG-102",
            full_name="Kwabena Osei",
            house=self.house,
            dormitory=dorm,
            class_group=self.class_group,
            programme=self.programme,
            residency=Student.ResidencyStatus.BOARDING,
            gender=Student.Gender.MALE,
        )

        self.client.force_login(self.housemaster_user)
        resp = self.client.post(
            reverse("core:house_bulk_room_assignment", args=[self.house.pk]),
            {
                "save_bulk": "1",
                "student_ids": f"{s1.pk},{s2.pk}",
                "dormitory": str(dorm.pk),
                "room": str(room.pk),
                "auto_allocate_beds": "1",
            },
        )
        self.assertEqual(resp.status_code, 302)
        s1.refresh_from_db()
        s2.refresh_from_db()
        self.assertEqual(s1.room_id, room.pk)
        self.assertEqual(s2.room_id, room.pk)
        self.assertEqual(s1.bed_number, 1)
        self.assertEqual(s2.bed_number, 2)
        self.assertEqual(s1.bed_label, "Bed 1 · Upper")
        self.assertEqual(s2.bed_label, "Bed 1 · Lower")

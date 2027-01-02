from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from core.models import (
    AcademicTerm,
    AcademicYear,
    ClassGroup,
    Dormitory,
    Exeat,
    ExeatMovement,
    GateScanLog,
    Guardian,
    House,
    HouseMaster,
    Programme,
    StaffRole,
    Student,
    UserProfile,
    get_user_profile,
)


class GateOperationsTests(TestCase):
    def setUp(self):
        self.year = AcademicYear.objects.create(
            name="2026/2027",
            start_date=timezone.now().date() - timezone.timedelta(days=60),
            end_date=timezone.now().date() + timezone.timedelta(days=200),
            is_current=True,
        )
        self.term = AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_1,
            start_date=self.year.start_date,
            end_date=self.year.end_date,
            is_current=True,
        )
        self.house = House.objects.create(name="Aggrey House")
        self.dorm = Dormitory.objects.create(
            house=self.house,
            name="Block A",
            gender=Dormitory.GenderBlock.MALE,
            capacity=50,
        )
        self.prog = Programme.objects.create(name="General Science", code="GSCI")
        self.class_group = ClassGroup.objects.create(
            name="Form 2 Science 1",
            programme=self.prog,
        )

        self.user_hm = User.objects.create_user(
            username="aggrey_hm", password="password123"
        )
        self.profile_hm = get_user_profile(self.user_hm)
        self.profile_hm.role = StaffRole.HOUSEMASTER
        self.profile_hm.save(update_fields=["role"])
        self.housemaster = HouseMaster.objects.create(
            user=self.user_hm,
            house=self.house,
            full_name="Mr. John Mensah",
            staff_id="HM-AGG-01",
            phone_number="0244111222",
        )

        self.user_gate = User.objects.create_user(
            username="gate_guard",
            first_name="Kwame",
            last_name="Boateng",
            password="password123",
        )
        self.profile_gate = get_user_profile(self.user_gate)
        self.profile_gate.role = StaffRole.GATE_OFFICER
        self.profile_gate.save(update_fields=["role"])

        self.guardian = Guardian.objects.create(
            full_name="Madam Akosua Mensah",
            phone_number="0244999888",
        )
        self.student = Student.objects.create(
            full_name="Kofi Owusu",
            admission_no="SHS-2026-001",
            index_number="IDX-2026-001",
            gender=Student.Gender.MALE,
            date_of_birth=timezone.now().date() - timezone.timedelta(days=365 * 16),
            residency=Student.ResidencyStatus.BOARDING,
            house=self.house,
            dormitory=self.dorm,
            programme=self.prog,
            class_group=self.class_group,
            guardian=self.guardian,
            status=Student.EnrollmentStatus.ENROLLED,
        )

    def test_header_user_menu_alignment_uses_ml_auto(self):
        """On big screens, the right control cluster must be pushed right with ml-auto."""
        self.client.force_login(self.user_gate)
        response = self.client.get("/operations/gate/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            '<div class="flex items-center gap-1 sm:gap-2.5 ml-auto shrink-0">',
        )

    def test_gate_officer_sidebar_navigation_has_three_core_links(self):
        """Gate officers see Dashboard, Scan QR, and Find Student links in the sidebar."""
        self.client.force_login(self.user_gate)
        response = self.client.get("/operations/gate/dashboard/")
        self.assertEqual(response.status_code, 200)

        self.assertContains(response, 'href="/operations/gate/dashboard/"')
        self.assertContains(response, 'href="/operations/gate/"')
        self.assertContains(response, 'href="/operations/gate/students/"')
        self.assertContains(response, ">Dashboard</span>")
        self.assertContains(response, ">Scan QR</span>")
        self.assertContains(response, ">Find Student</span>")

        # Must not see administrative modules
        self.assertNotContains(response, 'href="/students/"')
        self.assertNotContains(response, 'href="/houses/"')
        self.assertNotContains(response, 'href="/operations/late-returns/"')
        self.assertNotContains(response, 'href="/disputes/"')

    def test_gate_dashboard_view_renders_personal_stats_and_station(self):
        """Gate Dashboard renders KPIs, duty station, and personal operation logs."""
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(hours=2),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Town Market",
            reason="Purchasing personal items",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )
        ExeatMovement.objects.create(
            exeat=exeat,
            actual_departure=now - timezone.timedelta(hours=1),
            actual_return=now - timezone.timedelta(minutes=15),
            departure_recorded_by_user=self.user_gate,
            return_recorded_by_user=self.user_gate,
        )

        self.client.force_login(self.user_gate)
        response = self.client.get("/operations/gate/dashboard/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Main Gate (School Compound)")
        self.assertContains(response, "Boarders in Campus")
        self.assertContains(response, "My Gate Operations")
        self.assertContains(response, "Today's Shift Logs")
        self.assertEqual(response.context["personal_departures_count"], 1)
        self.assertEqual(response.context["personal_returns_count"], 1)
        self.assertEqual(response.context["personal_total_movements"], 1)
        self.assertEqual(response.context["today_departures"], 1)
        self.assertEqual(response.context["today_returns"], 1)

    def test_gate_terminal_action_redirects_to_referer_when_present(self):
        """When logging action from the dashboard, redirect back to the dashboard."""
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(minutes=10),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Market",
            reason="Purchasing personal items",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )
        self.client.force_login(self.user_gate)
        # Log exit with HTTP_REFERER set to dashboard
        dash_url = "http://testserver/operations/gate/dashboard/"
        post_response = self.client.post(
            f"/operations/gate/{exeat.pk}/departure/",
            {"handover": "alone"},
            HTTP_REFERER=dash_url,
        )
        self.assertRedirects(post_response, dash_url)

    def test_gate_verify_pass_tracks_scans_and_reveals_last_exeat_status(self):
        """
        Scanning tracks scans in GateScanLog.
        A repeated scan after return reveals the student's last exeat status.
        """
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(minutes=5),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Hospital",
            reason="Medical checkup",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )

        self.client.force_login(self.user_gate)

        # 1. First scan: pass awaiting departure
        response = self.client.get(f"/operations/gate/verify/?q={exeat.exeat_number}")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Log Departure (Exit Gate)")
        self.assertTrue(
            GateScanLog.objects.filter(
                officer=self.user_gate,
                exeat=exeat,
                scan_result=GateScanLog.ScanResult.APPROVED_AWAITING_EXIT,
            ).exists()
        )

        # 2. Log departure
        post_response = self.client.post(
            f"/operations/gate/{exeat.pk}/departure/", {"handover": "alone"}
        )
        self.assertEqual(post_response.status_code, 302)

        # 3. Second scan: student currently out -> should show "Log Return"
        response2 = self.client.get(f"/operations/gate/verify/?q={exeat.exeat_number}")
        self.assertEqual(response2.status_code, 200)
        self.assertContains(response2, "Log Return (Enter Campus)")
        self.assertTrue(
            GateScanLog.objects.filter(
                officer=self.user_gate,
                exeat=exeat,
                scan_result=GateScanLog.ScanResult.CURRENTLY_OUT,
            ).exists()
        )

        # 4. Log return
        post_return = self.client.post(
            f"/operations/gate/{exeat.pk}/return/"
        )
        self.assertEqual(post_return.status_code, 302)

        # 5. Subsequent scan by admission number (student has no active pass)
        # -> Should reveal the last exeat status!
        response3 = self.client.get(f"/operations/gate/verify/?q={self.student.admission_no}")
        self.assertEqual(response3.status_code, 200)
        self.assertTrue(response3.context["is_last_exeat_reveal"])
        self.assertEqual(response3.context["exeat"].pk, exeat.pk)
        self.assertContains(response3, "Last Exeat Record (Scanned Pass Status)")
        self.assertContains(response3, "Returned & Completed")
        self.assertTrue(
            GateScanLog.objects.filter(
                officer=self.user_gate,
                student=self.student,
                scan_result=GateScanLog.ScanResult.RETURNED,
            ).exists()
        )

    def test_gate_verify_pass_displays_guardian_consent_status(self):
        now = timezone.now()
        consented_exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timezone.timedelta(minutes=20),
            expected_return=now + timezone.timedelta(hours=3),
            destination="Town",
            reason="Family visit",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
            guardian_decision=Exeat.GuardianDecision.APPROVED,
            guardian_decision_channel=Exeat.GuardianDecisionChannel.PHONE_CALL,
        )
        self.client.force_login(self.user_gate)

        response = self.client.get(
            f"/operations/gate/verify/?q={consented_exeat.exeat_number}"
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Guardian consented (Phone)")

    def test_expired_unused_pass_offers_no_departure_on_gate_screens(self):
        """The scan card and awaiting-departure list must not offer an old pass."""
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Town Market",
            reason="Purchasing personal items",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )
        departure_url = f"/operations/gate/{exeat.pk}/departure/"
        self.client.force_login(self.user_gate)
        pages = (
            ("/operations/gate/verify/", {"q": exeat.exeat_number}),
            ("/operations/gate/verify/", {"q": self.student.admission_no}),
            ("/operations/gate/dashboard/", {}),
        )
        for url, params in pages:
            with self.subTest(state="valid", url=url, params=params):
                response = self.client.get(url, params)
                self.assertContains(response, departure_url)
                self.assertNotContains(response, "Pass expired")

        Exeat.objects.filter(pk=exeat.pk).update(
            expected_departure=now - timezone.timedelta(days=2),
            expected_return=now - timezone.timedelta(days=1),
        )
        for url, params in pages:
            with self.subTest(state="expired", url=url, params=params):
                response = self.client.get(url, params)
                self.assertNotContains(response, departure_url)
                self.assertContains(response, "Pass expired")

        # A student who already left can still be logged back in.
        ExeatMovement.objects.update_or_create(
            exeat=exeat,
            defaults={"actual_departure": now - timezone.timedelta(days=2)},
        )
        response = self.client.get(
            "/operations/gate/verify/", {"q": exeat.exeat_number}
        )
        self.assertContains(response, f"/operations/gate/{exeat.pk}/return/")
        self.assertNotContains(response, "Pass expired")

    def test_find_student_shows_basic_info_and_blocks_exeat_actions(self):
        """Find Student page provides basic school info and housemaster contact, view-only."""
        self.client.force_login(self.user_gate)
        response = self.client.get("/operations/gate/students/?q=Owusu")
        self.assertEqual(response.status_code, 200)

        # Basic details present
        self.assertContains(response, self.student.full_name)
        self.assertContains(response, self.student.admission_no)
        self.assertContains(response, "Aggrey House")
        self.assertContains(response, "Block A")
        self.assertContains(response, "Form 2 Science 1")
        self.assertContains(response, "General Science")
        self.assertContains(response, "Mr. John Mensah")
        self.assertContains(response, "0244111222")

        # Exeat and conduct actions must be strictly absent
        self.assertNotContains(response, 'href="/exeats/new/"')
        self.assertNotContains(response, 'href="/exeats/create/"')
        self.assertNotContains(response, 'href="/conduct/create/"')
        self.assertNotContains(response, "+ Exeat")
        self.assertNotContains(response, "+ Incident")

    def test_gate_officer_global_search_succeeds_without_house_scope_error(self):
        """Global search works for gate officer and provides basic school info view-only."""
        self.client.force_login(self.user_gate)
        response = self.client.get("/search/?q=Owusu")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.student.full_name)
        self.assertContains(response, "View-only")
        self.assertNotContains(response, "+ Exeat")
        self.assertNotContains(response, "+ Incident")

    def test_scan_qr_terminal_is_focused_without_dashboard_tables(self):
        """Scan QR page focuses purely on the scanner and does not duplicate dashboard tables."""
        self.client.force_login(self.user_gate)
        response = self.client.get("/operations/gate/")
        self.assertEqual(response.status_code, 200)

        # Scanner elements must be present
        self.assertContains(response, 'id="gate-scan-input"')
        self.assertContains(response, "Scan with Camera")
        self.assertContains(response, 'id="gate-qr-reader"')
        self.assertContains(response, "QR Code & Pass Scanner")

        # Dashboard tables and metric strips must NOT be present on the Scan QR terminal
        self.assertNotContains(response, "Boarders in Campus")
        self.assertNotContains(response, "Currently Departed (")
        self.assertNotContains(response, "Approved Passes Awaiting Exit (")
        self.assertNotContains(response, "Recent Campus Gate Movements")

        # But they must remain accessible on the dedicated Gate Dashboard
        dash_response = self.client.get("/operations/gate/dashboard/")
        self.assertEqual(dash_response.status_code, 200)
        self.assertContains(dash_response, "Boarders in Campus")
        self.assertContains(dash_response, "Currently Departed (")
        self.assertContains(dash_response, "Approved Passes Awaiting Exit (")
        self.assertContains(dash_response, "My Gate Operations")

    def test_gate_officer_notification_popover_hides_gate_movement_and_conduct_links(self):
        """Gate officers must not see Gate Movement Log or Conduct & Logs in notification popover or header."""
        self.client.force_login(self.user_gate)
        response = self.client.get("/operations/gate/dashboard/")
        self.assertEqual(response.status_code, 200)

        # Gate Officer must NOT see unauthorized links in notification popover
        self.assertNotContains(response, "Gate Movement Log")
        self.assertNotContains(response, "Conduct &amp; Logs")
        self.assertNotContains(response, "Conduct & Logs")

        # Header quick button 'Gate Movement' must also be hidden for gate officer
        self.assertNotContains(response, "<span>Gate Movement</span>")

        # Admin user should see authorized links in the popover
        admin_user = User.objects.create_superuser(
            username="head_admin", password="password123", email="admin@school.org"
        )
        self.client.force_login(admin_user)
        admin_response = self.client.get("/")
        self.assertContains(admin_response, "Gate Movement Log")
        self.assertContains(admin_response, "Conduct &amp; Logs")

    def test_gate_photo_and_guardian_phone_displayed_on_verification_and_search(self):
        """
        Photo and guardian emergency contact details are rendered in:
        1. Pass verification card
        2. Find student directory lookup
        3. Global search
        """
        import io
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.urls import reverse

        img_buf = io.BytesIO()
        Image.new("RGB", (20, 20), color="blue").save(img_buf, format="JPEG")
        self.student.photo = SimpleUploadedFile("kofi.jpg", img_buf.getvalue(), content_type="image/jpeg")
        self.student.save()

        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(minutes=5),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Hospital",
            reason="Medical checkup",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )

        self.client.force_login(self.user_gate)
        photo_url = reverse("core:student_photo", args=[self.student.pk])

        # 1. Verification card
        response_verify = self.client.get(f"/operations/gate/verify/?q={exeat.exeat_number}")
        self.assertEqual(response_verify.status_code, 200)
        self.assertContains(response_verify, photo_url)
        self.assertContains(response_verify, "Madam Akosua Mensah")
        self.assertContains(response_verify, "tel:+233244999888")

        # 2. Find Student directory
        response_find = self.client.get("/operations/gate/students/?q=Owusu")
        self.assertEqual(response_find.status_code, 200)
        self.assertContains(response_find, photo_url)
        self.assertContains(response_find, "Madam Akosua Mensah")
        self.assertContains(response_find, "tel:+233244999888")

        # 3. Global search
        response_search = self.client.get("/search/?q=Owusu")
        self.assertEqual(response_search.status_code, 200)
        self.assertContains(response_search, photo_url)

"""
Unit tests for Mobile-Hardening & Streamlined Operations:
1. Gate Verification with raw UUID or public QR link.
2. Roll call fast status updates (Present, Absent, Sickbay).
3. Dashboard SMS health context.
"""
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from core.models import (
    Student,
    House,
    Dormitory,
    AcademicYear,
    AcademicTerm,
    Programme,
    ClassGroup,
    Exeat,
    UserProfile,
    StaffRole,
    HouseMaster,
    SMSConfiguration,
    SMSDelivery,
    RollCallSession,
    RollCallEntry,
    RollCallAbsenceFollowUp,
)
from django.contrib.auth.models import User
import uuid


class MobileHardeningTests(TestCase):
    def setUp(self):
        self.client = Client()
        today = timezone.now().date()
        self.year = AcademicYear.objects.create(
            name="2025/2026",
            start_date=today,
            end_date=today + timezone.timedelta(days=365),
            is_current=True,
        )
        self.term = AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=today,
            end_date=today + timezone.timedelta(days=90),
            is_current=True,
        )
        self.house = House.objects.create(name="Aggrey House")
        self.dorm = Dormitory.objects.create(
            name="Block A",
            house=self.house,
            capacity=50,
            gender=Dormitory.GenderBlock.MALE,
        )
        self.programme = Programme.objects.create(name="General Science")
        self.class_group = ClassGroup.objects.create(name="3S1", programme=self.programme)

        self.student = Student.objects.create(
            full_name="Kwame Mensah",
            admission_no="ADM-9001",
            index_number="1009001",
            gender=Student.Gender.MALE,
            house=self.house,
            dormitory=self.dorm,
            programme=self.programme,
            class_group=self.class_group,
            public_token=uuid.uuid4(),
        )

        # Gate Officer Account
        self.gate_user = User.objects.create_user(username="gateofficer", password="password123")
        UserProfile.objects.filter(user=self.gate_user).update(role=StaffRole.GATE_OFFICER)

        # Housemaster Account
        self.hm_user = User.objects.create_user(username="housemaster", password="password123")
        profile = UserProfile.objects.get(user=self.hm_user)
        profile.role = StaffRole.HOUSEMASTER
        profile.save(update_fields=("role",))
        profile.roll_call_dormitories.add(self.dorm)
        self.hm_record = HouseMaster.objects.create(
            user=self.hm_user,
            house=self.house,
            full_name="Master Osei",
            staff_id="HM-001",
            phone_number="0240001111",
        )

        # Admin Account
        self.admin_user = User.objects.create_superuser(username="adminuser", password="password123")

    def test_gate_verify_with_scanned_public_token_url(self):
        """Scanning a full public URL containing a student's public_token resolves their active exeat."""
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=timezone.now() - timezone.timedelta(hours=1),
            expected_return=timezone.now() + timezone.timedelta(hours=4),
            destination="Kumasi Central Market",
            reason="Dental consultation",
            status=Exeat.Status.APPROVED,
            approved_by_user=self.admin_user,
        )

        self.client.login(username="gateofficer", password="password123")

        # Simulate scanning full public URL from ID card QR code
        scan_url = f"https://school.domain.com/students/public-exeat/{self.student.public_token}/"
        response = self.client.get(reverse("core:gate_verify_pass"), {"q": scan_url})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["exeat"], exeat)

    def test_roll_call_touch_pills_update_entry(self):
        """Clicking fast pills updates student attendance to Present and Infirmary with CSRF protection."""
        session = RollCallSession.objects.create(
            house=self.house,
            dormitory=self.dorm,
            date=timezone.now().date(),
            conducted_by=self.hm_record,
            status=RollCallSession.Status.IN_PROGRESS,
        )
        entry = RollCallEntry.objects.create(
            session=session,
            student=self.student,
            status=RollCallEntry.Status.UNMARKED,
        )

        # Verify with CSRF enforcement enabled
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.login(username="housemaster", password="password123")

        # 1. GET roll call session roster
        get_res = csrf_client.get(reverse("core:roll_call_sessions") + f"?session_id={session.id}")
        self.assertEqual(get_res.status_code, 200)
        content = get_res.content.decode("utf-8")
        self.assertIn("csrfmiddlewaretoken", content)
        self.assertIn("Mark Present", content)

        # Extract CSRF token from page form
        import re
        m = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', content)
        self.assertIsNotNone(m, "csrfmiddlewaretoken input must be rendered in entry row")
        csrf_token = m.group(1)

        # 2. Tap Present with form CSRF token
        resp = csrf_client.post(
            reverse("core:roll_call_update_entry", kwargs={"entry_pk": entry.id}),
            {"status": "Present", "csrfmiddlewaretoken": csrf_token},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(resp.status_code, 200)
        entry.refresh_from_db()
        self.assertEqual(entry.status, RollCallEntry.Status.PRESENT)

        # 3. Tap Sickbay (Infirmary)
        resp2 = csrf_client.post(
            reverse("core:roll_call_update_entry", kwargs={"entry_pk": entry.id}),
            {"status": "Infirmary", "csrfmiddlewaretoken": csrf_token},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(resp2.status_code, 200)
        entry.refresh_from_db()
        self.assertEqual(entry.status, RollCallEntry.Status.INFIRMARY)

    def _open_session_entry(self):
        self.client.login(username="housemaster", password="password123")
        session = RollCallSession.objects.create(
            house=self.house,
            dormitory=self.dorm,
            date=timezone.now().date(),
            conducted_by=self.hm_record,
            status=RollCallSession.Status.IN_PROGRESS,
        )
        return RollCallEntry.objects.create(
            session=session,
            student=self.student,
            status=RollCallEntry.Status.UNMARKED,
        )

    def test_replayed_offline_mark_with_same_idempotency_key_is_not_reapplied(self):
        """A queued mark retried after the server already applied it must not overwrite newer state."""
        entry = self._open_session_entry()
        url = reverse("core:roll_call_update_entry", kwargs={"entry_pk": entry.id})

        first = self.client.post(
            url, {"status": "Absent"}, HTTP_IDEMPOTENCY_KEY="queued-mark-1"
        )
        self.assertEqual(first.status_code, 302)
        entry.refresh_from_db()
        self.assertEqual(entry.status, RollCallEntry.Status.ABSENT)
        self.assertEqual(entry.absence_follow_ups.count(), 1)

        # Another staff member corrects the mark before the offline queue retries.
        corrected = self.client.post(
            url, {"status": "Present"}, HTTP_IDEMPOTENCY_KEY="queued-mark-2"
        )
        self.assertEqual(corrected.status_code, 302)
        entry.refresh_from_db()
        self.assertEqual(entry.status, RollCallEntry.Status.PRESENT)

        replay = self.client.post(
            url, {"status": "Absent"}, HTTP_IDEMPOTENCY_KEY="queued-mark-1"
        )
        entry.refresh_from_db()
        self.assertEqual(entry.status, RollCallEntry.Status.PRESENT)
        self.assertEqual(entry.absence_follow_ups.count(), 1)
        self.assertEqual(replay["Idempotent-Replayed"], "true")

    def test_mark_with_a_different_idempotency_key_is_applied(self):
        entry = self._open_session_entry()
        url = reverse("core:roll_call_update_entry", kwargs={"entry_pk": entry.id})

        self.client.post(url, {"status": "Absent"}, HTTP_IDEMPOTENCY_KEY="mark-a")
        response = self.client.post(
            url, {"status": "Infirmary"}, HTTP_IDEMPOTENCY_KEY="mark-b"
        )

        entry.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(entry.status, RollCallEntry.Status.INFIRMARY)

    def test_mark_without_idempotency_key_is_applied(self):
        entry = self._open_session_entry()
        url = reverse("core:roll_call_update_entry", kwargs={"entry_pk": entry.id})

        response = self.client.post(url, {"status": "Present"})

        entry.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(entry.status, RollCallEntry.Status.PRESENT)

    def test_roll_call_follow_up_targets_the_related_entry(self):
        session = RollCallSession.objects.create(
            house=self.house,
            dormitory=self.dorm,
            date=timezone.now().date(),
            conducted_by=self.hm_record,
            status=RollCallSession.Status.IN_PROGRESS,
        )
        entry = RollCallEntry.objects.create(
            session=session,
            student=self.student,
            status=RollCallEntry.Status.ABSENT,
        )
        follow_up = RollCallAbsenceFollowUp.objects.create(
            entry=entry,
            reported_by=self.hm_user,
        )

        self.client.login(username="housemaster", password="password123")
        response = self.client.get(
            reverse("core:roll_call_sessions"),
            {"session_id": str(session.id), "follow_up_id": str(follow_up.id)},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["highlighted_follow_up_entry_id"],
            str(entry.id),
        )
        content = response.content.decode("utf-8")
        self.assertIn(f'id="entry-row-{entry.id}"', content)
        self.assertIn("ring-2 ring-inset ring-amber-400", content)

    def test_dashboard_sms_health_indicator(self):
        """Dashboard flags failed SMS deliveries within the last 24h."""
        SMSConfiguration.objects.update_or_create(id=1, defaults={"enabled": True})
        SMSDelivery.objects.create(
            phone_number="0241234567",
            message="Test SMS alert",
            event_type=SMSDelivery.EventType.DEPARTURE,
            status=SMSDelivery.Status.FAILED,
        )

        self.client.login(username="adminuser", password="password123")
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["sms_enabled"])
        self.assertGreaterEqual(response.context["recent_sms_failures"], 1)

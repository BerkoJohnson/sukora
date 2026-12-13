from datetime import timedelta
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.test import SimpleTestCase, TestCase
from django.template.loader import render_to_string
from django.utils import timezone

from core.models import (
    DisciplinaryRecord,
    Dormitory,
    Exeat,
    House,
    HouseMaster,
    LateReturnIncident,
    Programme,
    RollCallAbsenceFollowUp,
    RollCallCorrection,
    RollCallEntry,
    RollCallSession,
    Student,
)
from core.services.reports import get_detailed_report
from core.testing import create_active_calendar


User = get_user_model()
migration = import_module("core.migrations.0054_actor_name_snapshots")


class ActorNameSnapshotMigrationTests(SimpleTestCase):
    def test_historical_user_names_use_fields_without_model_methods(self):
        actor = SimpleNamespace(
            first_name="Ada",
            last_name="Lovelace",
            username="ada",
        )

        self.assertFalse(hasattr(actor, "get_full_name"))
        self.assertEqual(migration._actor_name_snapshot(actor), "Ada Lovelace")

    def test_housemaster_name_and_legacy_fallback_are_supported(self):
        self.assertEqual(
            migration._actor_name_snapshot(SimpleNamespace(full_name="Master Volta")),
            "Master Volta",
        )
        self.assertEqual(
            migration._actor_name_snapshot(None),
            "Unavailable (legacy record)",
        )


class ActorNameSnapshotModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.year, cls.term = create_active_calendar()
        cls.house = House.objects.create(name="Snapshot House")
        cls.dormitory = Dormitory.objects.create(
            house=cls.house,
            name="Snapshot Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=20,
        )
        cls.programme = Programme.objects.create(name="Snapshot Programme", code="SNP")
        cls.student = Student.objects.create(
            admission_no="SNAPSHOT-001",
            index_number="SNAPSHOT-ID-001",
            full_name="Snapshot Student",
            gender=Student.Gender.MALE,
            programme=cls.programme,
            house=cls.house,
            dormitory=cls.dormitory,
            residency=Student.ResidencyStatus.BOARDING,
        )
        cls.actor = User.objects.create_user(
            username="snapshot-actor",
            password="test-password",
            first_name="Amina",
            last_name="Staff",
        )
        cls.housemaster = HouseMaster.objects.create(
            user=cls.actor,
            full_name="Master Snapshot",
            staff_id="SNAPSHOT-HM-1",
            phone_number="+233200000001",
            house=cls.house,
        )

    def setUp(self):
        self.now = timezone.now()
        self.record = DisciplinaryRecord.objects.create(
            student=self.student,
            academic_term=self.term,
            offense="Missed roll call",
            action_taken="Written warning",
            logged_by=self.housemaster,
            corrected_at=self.now,
            corrected_by=self.actor,
            correction_note="Attendance was verified.",
        )
        with patch.object(RollCallSession, "full_clean"):
            self.session = RollCallSession.objects.create(
                house=self.house,
                session_type=RollCallSession.SessionType.EVENING,
                date=self.now.date(),
            )
        self.entry = RollCallEntry.objects.create(
            session=self.session,
            student=self.student,
            status=RollCallEntry.Status.ABSENT,
        )
        self.session.status = RollCallSession.Status.COMPLETED
        self.session.save(update_fields={"status"})
        self.follow_up = RollCallAbsenceFollowUp.objects.create(
            entry=self.entry,
            status=RollCallAbsenceFollowUp.Status.EXCUSED,
            resolved_by=self.actor,
            resolved_at=self.now,
            resolution_note="The student was in the infirmary.",
        )
        self.correction = RollCallCorrection.objects.create(
            entry=self.entry,
            previous_status=RollCallEntry.Status.ABSENT,
            requested_status=RollCallEntry.Status.PRESENT,
            reason="The original attendance mark was incorrect.",
            requested_by=self.actor,
            status=RollCallCorrection.Status.REJECTED,
            reviewed_by=self.actor,
            reviewed_at=self.now,
        )
        with patch.object(Exeat, "full_clean"):
            exeat = Exeat.objects.create(
                student=self.student,
                academic_term=self.term,
                reason="Test investigation",
                destination="School grounds",
                expected_departure=self.now,
                expected_return=self.now + timedelta(hours=4),
            )
        self.late_return = LateReturnIncident.objects.create(
            exeat=exeat,
            student=self.student,
            expected_return=self.now,
            owner=self.housemaster,
            status=LateReturnIncident.Status.RESOLVED,
            resolution="Return was verified.",
            resolved_by=self.actor,
            resolved_at=self.now,
        )

    def test_actor_names_are_stamped_and_survive_linked_record_deletion(self):
        self.assertEqual(self.record.logged_by_name_snapshot, "Master Snapshot")
        self.assertEqual(self.record.corrected_by_name_snapshot, "Amina Staff")
        self.assertEqual(self.follow_up.resolved_by_name_snapshot, "Amina Staff")
        self.assertEqual(self.correction.requested_by_name_snapshot, "Amina Staff")
        self.assertEqual(self.correction.reviewed_by_name_snapshot, "Amina Staff")
        self.assertEqual(self.late_return.owner_name_snapshot, "Master Snapshot")
        self.assertEqual(self.late_return.resolved_by_name_snapshot, "Amina Staff")

        self.actor.delete()
        self.housemaster.delete()
        for record in (
            self.record,
            self.follow_up,
            self.correction,
            self.late_return,
        ):
            record.refresh_from_db()

        self.assertEqual(self.record.logged_by_display, "Master Snapshot")
        self.assertEqual(self.record.corrected_by_display, "Amina Staff")
        self.assertEqual(self.follow_up.resolved_by_display, "Amina Staff")
        self.assertEqual(self.correction.requested_by_display, "Amina Staff")
        self.assertEqual(self.correction.reviewed_by_display, "Amina Staff")
        self.assertEqual(self.late_return.owner_display, "Master Snapshot")
        self.assertEqual(self.late_return.resolved_by_display, "Amina Staff")

        request = SimpleNamespace(
            path="/",
            htmx=False,
            user=AnonymousUser(),
            resolver_match=SimpleNamespace(url_name=""),
        )
        conduct_table = render_to_string(
            "core/conduct/partials/conduct_table.html",
            {
                "request": request,
                "records": [self.record],
                "total_matching": 1,
            },
        )
        incident_drawer = render_to_string(
            "core/conduct/partials/incident_detail_drawer.html",
            {
                "request": request,
                "record": self.record,
            },
        )
        corrections_page = render_to_string(
            "core/operations/corrections.html",
            {
                "request": request,
                "pending_corrections": [self.correction],
                "recent_corrections": [self.correction],
            },
        )
        late_returns_page = render_to_string(
            "core/operations/late_returns.html",
            {
                "request": request,
                "incidents": [self.late_return],
                "status_filter": "",
                "open_count": 0,
            },
        )
        conduct_report = get_detailed_report("conduct", term_id=self.term.pk)

        self.assertIn("Master Snapshot", conduct_table)
        self.assertIn("Master Snapshot", incident_drawer)
        self.assertIn("Amina Staff", incident_drawer)
        self.assertIn("Amina Staff", corrections_page)
        self.assertIn("Master Snapshot", late_returns_page)
        self.assertEqual(conduct_report["rows"][0][7], "Master Snapshot")

    def test_snapshot_is_written_when_update_fields_omits_snapshot_field(self):
        self.record.corrected_by_name_snapshot = ""
        self.record.save(update_fields={"corrected_by"})
        self.record.refresh_from_db()

        self.assertEqual(self.record.corrected_by_name_snapshot, "Amina Staff")

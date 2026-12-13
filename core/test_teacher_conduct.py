from datetime import timedelta
from importlib import import_module
from queue import Queue
from threading import Event, Thread
from time import monotonic
from unittest.mock import patch

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, connections
from django.db.migrations.loader import MigrationLoader
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from core.forms import TeacherIncidentReportForm, TeacherIncidentReviewForm
from core.models import (
    AcademicTerm,
    AcademicYear,
    AuditEvent,
    DisciplinaryCode,
    DisciplinaryRecord,
    House,
    HouseMaster,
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
from core.testing import create_active_calendar


User = get_user_model()


class TeacherConductTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.year, cls.term = create_active_calendar()
        cls.house = House.objects.create(name="Teacher conduct house")
        cls.other_house = House.objects.create(name="Other conduct house")
        cls.programme = Programme.objects.create(name="Conduct programme", code="TCP")
        cls.student = Student.objects.create(
            admission_no="TC001", index_number="TC001", full_name="First Student",
            gender=Student.Gender.MALE, programme=cls.programme,
            house=cls.house, residency=Student.ResidencyStatus.DAY,
        )
        cls.other_student = Student.objects.create(
            admission_no="TC002", index_number="TC002", full_name="Other Student",
            gender=Student.Gender.FEMALE, programme=cls.programme,
            house=cls.other_house, residency=Student.ResidencyStatus.DAY,
        )
        cls.teacher = cls.make_user("teacher", StaffRole.TEACHER, "Ada", "Teacher")
        cls.other_teacher = cls.make_user("other-teacher", StaffRole.TEACHER)
        cls.admin = cls.make_user("admin", StaffRole.ADMIN, "Ann", "Admin")
        cls.senior = cls.make_user("senior", StaffRole.SENIOR_HOUSEMASTER)
        cls.hm = cls.make_user("housemaster", StaffRole.HOUSEMASTER)
        cls.foreign_hm = cls.make_user("foreign-housemaster", StaffRole.HOUSEMASTER)
        cls.tutor = cls.make_user("tutor", StaffRole.HOUSE_TUTOR)
        cls.gate = cls.make_user("gate", StaffRole.GATE_OFFICER)
        cls.unassigned = cls.make_user("unassigned", StaffRole.UNASSIGNED)
        cls.superuser = User.objects.create_user(username="superuser", is_superuser=True)
        for user, house in ((cls.hm, cls.house), (cls.foreign_hm, cls.other_house),
                            (cls.tutor, cls.house)):
            HouseMaster.objects.create(
                user=user, full_name=f"Legacy {user.username}", staff_id=user.username,
                house=house, phone_number="+233200000001",
            )
        cls.minor = DisciplinaryCode.objects.create(
            code="TC-MINOR", name="Class lateness", severity="Minor",
            default_action="Configured warning",
        )
        cls.major = DisciplinaryCode.objects.create(
            code="TC-MAJOR", name="Serious incident", severity="Major",
            default_action="Suggested leadership action",
        )
        cls.critical = DisciplinaryCode.objects.create(
            code="TC-CRITICAL", name="Critical incident", severity="Critical",
        )

    @staticmethod
    def make_user(username, role, first_name="", last_name=""):
        user = User.objects.create_user(
            username=username, first_name=first_name, last_name=last_name,
        )
        UserProfile.objects.update_or_create(user=user, defaults={"role": role})
        return user

    def submit(self, **kwargs):
        values = dict(actor=self.teacher, student=self.student, code=self.major,
                      description="Observed the incident.", immediate_action="Separated students")
        values.update(kwargs)
        return submit_teacher_incident(**values)

    def review(self, report, **kwargs):
        values = dict(actor=self.hm, decision="recorded", decision_notes="Evidence verified.",
                      action_taken="Written warning")
        values.update(kwargs)
        return review_teacher_incident(report, **values)

    def counts(self):
        return (TeacherIncidentReport.objects.count(), DisciplinaryRecord.objects.count(),
                AuditEvent.objects.count(), StaffNotification.objects.count())

    def test_minor_uses_configured_action_and_teacher_attribution(self):
        report = self.submit(code=self.minor)
        report.refresh_from_db()
        record = report.disciplinary_record
        self.assertEqual(report.status, "recorded")
        self.assertEqual(report.action_taken, "Configured warning")
        self.assertEqual(record.action_taken, "Configured warning")
        self.assertEqual(record.logged_by_user, self.teacher)
        self.assertIsNone(record.logged_by)
        self.assertEqual(record.logged_by_display, "Ada Teacher")
        self.assertEqual(record.logged_by_role_snapshot, "TEACHER")
        self.assertEqual(record.academic_term, self.term)
        self.assertEqual(report.immediate_action, "Separated students")
        self.assertIsNone(report.reviewed_by)
        self.assertTrue(StaffNotification.objects.filter(user=self.teacher).exists())
        self.assertEqual(AuditEvent.objects.filter(target_id=str(report.pk)).count(), 1)

    def test_minor_without_configured_action_is_pending(self):
        DisciplinaryCode.objects.filter(pk=self.minor.pk).update(default_action="  ")
        report = self.submit(code=self.minor)
        self.assertEqual(report.status, "pending")
        self.assertEqual(report.action_taken, "")
        self.assertFalse(DisciplinaryRecord.objects.exists())

    def test_major_and_critical_are_not_official_until_reviewed(self):
        for code in (self.major, self.critical):
            report = self.submit(code=code)
            self.assertEqual(report.status, "pending")
            self.assertIsNone(report.disciplinary_record_id)
            self.assertEqual(report.action_taken, "")
        self.assertFalse(DisciplinaryRecord.objects.exists())

    def test_pending_notifies_only_assigned_housemaster_and_senior(self):
        report = self.submit()
        notices = StaffNotification.objects.filter(
            url=reverse("core:teacher_incident_detail", args=[report.pk]),
        )
        self.assertSetEqual(set(notices.values_list("user_id", flat=True)),
                            {self.hm.pk, self.senior.pk})
        self.assertEqual(set(notices.values_list("kind", flat=True)), {"general"})

    def test_pending_uses_admin_fallback_without_available_leadership(self):
        User.objects.filter(pk__in=[self.hm.pk, self.senior.pk]).update(is_active=False)
        self.submit()
        self.assertTrue(StaffNotification.objects.filter(user=self.admin).exists())
        self.assertFalse(StaffNotification.objects.filter(
            user__in=[self.hm, self.senior, self.foreign_hm, self.tutor],
        ).exists())

    def test_review_attributes_record_to_reporter_and_decision_to_reviewer(self):
        report = self.review(self.submit())
        self.assertEqual(report.status, "recorded")
        self.assertEqual(report.reviewed_by, self.hm)
        self.assertIsNotNone(report.reviewed_at)
        self.assertEqual(report.disciplinary_record.logged_by_user, self.teacher)
        self.assertEqual(report.disciplinary_record.logged_by_role_snapshot, "TEACHER")
        notice = StaffNotification.objects.get(user=self.teacher)
        self.assertEqual(notice.url, reverse("core:teacher_incident_detail", args=[report.pk]))
        self.assertEqual(AuditEvent.objects.filter(target_id=str(report.pk)).count(), 2)

    def test_review_stamps_authoritative_role_and_audits_both_decisions(self):
        reviewer = User.objects.select_related("profile").get(pk=self.hm.pk)
        self.assertEqual(reviewer.profile.role, "HOUSEMASTER")
        UserProfile.objects.filter(user=self.hm).update(role=StaffRole.SENIOR_HOUSEMASTER)
        for decision in ("recorded", "dismissed"):
            with self.subTest(decision=decision):
                report = self.review(self.submit(), actor=reviewer, decision=decision)
                report.refresh_from_db()
                self.assertEqual(
                    getattr(report, "reviewed_by_role_snapshot", None), "SENIOR_HOUSEMASTER",
                )
                audit = AuditEvent.objects.get(
                    target_id=str(report.pk), after__status=decision,
                )
                self.assertEqual(audit.after.get("reviewed_by_role_snapshot"), "SENIOR_HOUSEMASTER")

    def test_reviewer_role_snapshot_survives_role_change_and_user_deletion(self):
        report = self.review(self.submit(), actor=self.admin)
        UserProfile.objects.filter(user=self.admin).update(role=StaffRole.TEACHER)
        report.refresh_from_db()
        report.save(update_fields=["decision_notes"])
        report.refresh_from_db()
        self.assertEqual(getattr(report, "reviewed_by_role_snapshot", None), "ADMIN")
        self.admin.delete()
        report.refresh_from_db()
        self.assertIsNone(report.reviewed_by_id)
        self.assertEqual(report.reviewed_by_role_snapshot, "ADMIN")
        audit = AuditEvent.objects.get(target_id=str(report.pk), after__status="recorded")
        self.assertEqual(audit.after["reviewed_by_role_snapshot"], "ADMIN")

    def test_superuser_review_uses_profile_role_or_explicit_unprofiled_fallback(self):
        for role, expected in ((StaffRole.ADMIN, "ADMIN"), (None, "SUPERUSER")):
            with self.subTest(role=role):
                UserProfile.objects.filter(user=self.superuser).delete()
                if role:
                    UserProfile.objects.create(user=self.superuser, role=role)
                report = self.review(self.submit(), actor=self.superuser)
                report.refresh_from_db()
                self.assertEqual(getattr(report, "reviewed_by_role_snapshot", None), expected)
                audit = AuditEvent.objects.get(target_id=str(report.pk), after__status="recorded")
                self.assertEqual(audit.after.get("reviewed_by_role_snapshot"), expected)

    def test_dismissal_has_notes_but_never_an_official_record_or_sanction(self):
        report = self.review(self.submit(), decision="dismissed", action_taken="Ignored sanction")
        self.assertEqual(report.status, "dismissed")
        self.assertEqual(report.decision_notes, "Evidence verified.")
        self.assertEqual(report.action_taken, "")
        self.assertFalse(DisciplinaryRecord.objects.exists())
        self.assertTrue(StaffNotification.objects.filter(user=self.teacher).exists())

    def test_visibility_is_own_reports_for_teachers_and_house_for_housemasters(self):
        own = self.submit()
        other = self.submit(actor=self.other_teacher)
        foreign = self.submit(student=self.other_student)
        self.assertSetEqual(set(teacher_incidents_for_user(self.teacher)), {own, foreign})
        self.assertSetEqual(set(teacher_incidents_for_user(self.other_teacher)), {other})
        self.assertSetEqual(set(teacher_incidents_for_user(self.hm)), {own, other})
        self.assertSetEqual(set(teacher_incidents_for_user(self.foreign_hm)), {foreign})
        for actor in (self.admin, self.senior, self.superuser):
            self.assertSetEqual(set(teacher_incidents_for_user(actor)), {own, other, foreign})

    def test_unauthorized_and_inactive_users_see_no_reports(self):
        self.submit()
        for actor in (self.tutor, self.gate, self.unassigned, AnonymousUser(), None):
            self.assertFalse(teacher_incidents_for_user(actor).exists())
        User.objects.filter(pk=self.teacher.pk).update(is_active=False)
        self.assertFalse(teacher_incidents_for_user(self.teacher).exists())

    def test_teacher_foreign_housemaster_and_tutor_cannot_review(self):
        report = self.submit()
        before = self.counts()
        for actor in (self.teacher, self.other_teacher, self.foreign_hm, self.tutor,
                      self.gate, self.unassigned, AnonymousUser(), None):
            with self.subTest(actor=actor), self.assertRaises(PermissionDenied):
                self.review(report, actor=actor)
        self.assertEqual(self.counts(), before)

    def test_unassigned_housemaster_cannot_review_or_see_reports(self):
        report = self.submit()
        actor = self.make_user("unlinked-hm", StaffRole.HOUSEMASTER)
        self.assertFalse(teacher_incidents_for_user(actor).exists())
        with self.assertRaises(PermissionDenied):
            self.review(report, actor=actor)

    def test_stale_senior_housemaster_flag_does_not_override_teacher_role(self):
        HouseMaster.objects.create(
            user=self.other_teacher, full_name="Old senior", staff_id="old-senior",
            phone_number="+233200000002", is_senior_housemaster=True,
        )
        report = self.submit()
        self.assertFalse(teacher_incidents_for_user(self.other_teacher).exists())
        with self.assertRaises(PermissionDenied):
            self.review(report, actor=self.other_teacher)
        self.assertFalse(StaffNotification.objects.filter(user=self.other_teacher).exists())

    def test_reporter_cannot_self_review_after_becoming_admin(self):
        report = self.submit()
        UserProfile.objects.filter(user=self.teacher).update(role=StaffRole.ADMIN)
        with self.assertRaises(PermissionDenied):
            self.review(report, actor=self.teacher)

    def test_schoolwide_leaders_can_review_other_house(self):
        for actor in (self.admin, self.senior, self.superuser):
            report = self.review(self.submit(student=self.other_student), actor=actor)
            self.assertEqual(report.reviewed_by, actor)

    def test_inactive_reviewer_is_rejected_even_with_stale_actor(self):
        report = self.submit()
        User.objects.filter(pk=self.hm.pk).update(is_active=False)
        with self.assertRaises(PermissionDenied):
            self.review(report)

    def test_duplicate_review_does_not_add_records_audit_or_notices(self):
        stale = self.submit()
        self.review(stale)
        before = self.counts()
        with self.assertRaises(ValidationError):
            self.review(stale, decision="dismissed")
        self.assertEqual(self.counts(), before)

    def test_finalized_minor_and_dismissed_reports_cannot_be_reviewed(self):
        for report in (self.submit(code=self.minor),
                       self.review(self.submit(), decision="dismissed")):
            before = self.counts()
            with self.assertRaises(ValidationError):
                self.review(report)
            self.assertEqual(self.counts(), before)

    def test_review_requires_valid_decision_notes_and_recorded_action(self):
        report = self.submit()
        before = self.counts()
        for kwargs in ({"decision": "invalid"}, {"decision_notes": " "},
                       {"action_taken": " "}, {"action_taken": "x" * 201},
                       {"decision": "dismissed", "decision_notes": ""}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValidationError):
                self.review(report, **kwargs)
        self.assertEqual(self.counts(), before)

    def test_submission_requires_active_authenticated_teacher(self):
        before = self.counts()
        for actor in (self.admin, self.hm, self.senior, self.tutor, self.gate,
                      self.unassigned, AnonymousUser(), None):
            with self.subTest(actor=actor), self.assertRaises(PermissionDenied):
                self.submit(actor=actor)
        User.objects.filter(pk=self.teacher.pk).update(is_active=False)
        with self.assertRaises(PermissionDenied):
            self.submit()
        self.assertEqual(self.counts(), before)

    def test_submission_rejects_blank_description_and_long_safety_note(self):
        for kwargs in ({"description": " "}, {"immediate_action": "x" * 201}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValidationError):
                self.submit(**kwargs)
        self.assertFalse(TeacherIncidentReport.objects.exists())

    def test_inactive_or_deleted_code_is_rejected_from_stale_object(self):
        DisciplinaryCode.objects.filter(pk=self.minor.pk).update(is_active=False)
        with self.assertRaises(ValidationError):
            self.submit(code=self.minor)
        DisciplinaryCode.objects.filter(pk=self.major.pk).delete()
        with self.assertRaises(ValidationError):
            self.submit(code=self.major)
        self.assertFalse(TeacherIncidentReport.objects.exists())

    def test_submission_reads_current_code_severity_name_and_action(self):
        DisciplinaryCode.objects.filter(pk=self.minor.pk).update(
            severity="Critical", name="Updated category", default_action="Updated action",
        )
        report = self.submit(code=self.minor)
        self.assertEqual(report.severity, "Critical")
        self.assertEqual(report.offense, "Updated category")
        self.assertEqual(report.status, "pending")
        self.assertFalse(DisciplinaryRecord.objects.exists())

    def test_submission_requires_active_term_and_year(self):
        AcademicTerm.objects.filter(pk=self.term.pk).update(is_current=False)
        with self.assertRaises(ValidationError):
            self.submit()
        AcademicTerm.objects.filter(pk=self.term.pk).update(is_current=True)
        AcademicYear.objects.filter(pk=self.year.pk).update(is_current=False)
        with self.assertRaises(ValidationError):
            self.submit()
        self.assertFalse(TeacherIncidentReport.objects.exists())

    def test_review_retains_submission_term_after_year_switch(self):
        report = self.submit()
        create_active_calendar(start_date=self.year.end_date + timedelta(days=1))
        result = self.review(report)
        self.assertEqual(result.academic_term_id, self.term.pk)
        self.assertEqual(result.disciplinary_record.academic_term_id, self.term.pk)

    def test_direct_conduct_creation_still_rejects_inactive_term(self):
        AcademicTerm.objects.filter(pk=self.term.pk).update(is_current=False)
        self.term.refresh_from_db()
        with self.assertRaises(ValidationError):
            DisciplinaryRecord.objects.create(student=self.student, academic_term=self.term,
                                               offense="Direct", action_taken="Warning")

    def test_inactive_student_is_rejected_from_stale_object(self):
        Student.all_objects.filter(pk=self.student.pk).update(status="Completed")
        with self.assertRaises(ValidationError):
            self.submit()
        self.assertFalse(TeacherIncidentReport.objects.exists())

    def test_snapshots_survive_reporter_reviewer_and_code_deletion(self):
        report = self.review(self.submit(), actor=self.admin)
        self.teacher.delete()
        self.admin.delete()
        self.major.delete()
        report.refresh_from_db()
        record = report.disciplinary_record
        self.assertIsNone(report.reported_by_id)
        self.assertIsNone(report.reviewed_by_id)
        self.assertIsNone(report.code_id)
        self.assertEqual(report.reported_by_display, "Ada Teacher")
        self.assertEqual(report.reviewed_by_display, "Ann Admin")
        self.assertEqual(report.reported_by_role_snapshot, "TEACHER")
        self.assertEqual(record.logged_by_display, "Ada Teacher")
        self.assertEqual(record.logged_by_role_snapshot, "TEACHER")
        self.assertEqual(report.offense, "Serious incident")
        self.assertEqual(report.severity, "Major")

    def test_report_can_be_reviewed_after_reporter_and_code_deletion(self):
        report = self.submit()
        self.teacher.delete()
        self.major.delete()
        result = self.review(report)
        self.assertEqual(result.disciplinary_record.logged_by_display, "Ada Teacher")
        self.assertEqual(result.disciplinary_record.logged_by_role_snapshot, "TEACHER")

    def test_role_snapshot_is_submission_role_not_reporters_later_role(self):
        report = self.submit()
        UserProfile.objects.filter(user=self.teacher).update(role=StaffRole.ADMIN)
        result = self.review(report)
        self.assertEqual(result.disciplinary_record.logged_by_role_snapshot, "TEACHER")

    def test_new_user_attribution_takes_precedence_over_legacy_housemaster(self):
        record = DisciplinaryRecord.objects.create(
            student=self.student, offense="Direct", action_taken="Warning",
            logged_by=self.hm.housemaster, logged_by_user=self.teacher,
        )
        self.assertEqual(record.logged_by_display, "Ada Teacher")
        self.assertEqual(record.logged_by_name_snapshot, "Ada Teacher")
        self.assertEqual(record.logged_by_role_snapshot, "TEACHER")

    def test_same_user_attribution_keeps_housemaster_display_and_stamps_that_name(self):
        User.objects.filter(pk=self.hm.pk).update(first_name="Account", last_name="Name")
        record = DisciplinaryRecord.objects.create(
            student=self.student, offense="Same identity", action_taken="Warning",
            logged_by=self.hm.housemaster, logged_by_user=self.hm,
        )
        record.refresh_from_db()
        self.assertEqual(record.logged_by_display, "Legacy housemaster")
        self.assertEqual(record.logged_by_name_snapshot, "Legacy housemaster")

    def test_user_only_logger_prefers_preserved_snapshot_after_name_change(self):
        record = self.submit(code=self.minor).disciplinary_record
        User.objects.filter(pk=self.teacher.pk).update(first_name="Changed", last_name="Name")
        record.refresh_from_db()
        record.save(update_fields=["action_taken"])
        record.refresh_from_db()
        self.assertEqual(record.logged_by_display, "Ada Teacher")
        self.assertEqual(record.logged_by_name_snapshot, "Ada Teacher")

    def test_legacy_housemaster_display_and_snapshot_remain_supported(self):
        record = DisciplinaryRecord.objects.create(
            student=self.student, offense="Legacy", action_taken="Warning",
            logged_by=self.hm.housemaster,
        )
        self.assertEqual(record.logged_by_display, "Legacy housemaster")
        self.hm.housemaster.delete()
        record.refresh_from_db()
        self.assertEqual(record.logged_by_display, "Legacy housemaster")

    def test_submission_audit_failure_rolls_back_report_record_and_notifications(self):
        before = self.counts()
        with patch.object(AuditEvent, "record", side_effect=RuntimeError("audit failed")):
            with self.assertRaises(RuntimeError):
                self.submit(code=self.minor)
        self.assertEqual(self.counts(), before)

    def test_pending_audit_failure_rolls_back_report_and_leadership_notifications(self):
        before = self.counts()
        with patch.object(AuditEvent, "record", side_effect=RuntimeError("audit failed")):
            with self.assertRaises(RuntimeError):
                self.submit()
        self.assertEqual(self.counts(), before)

    def test_review_audit_failure_rolls_back_decision_record_and_notifications(self):
        report = self.submit()
        before = self.counts()
        with patch.object(AuditEvent, "record", side_effect=RuntimeError("audit failed")):
            with self.assertRaises(RuntimeError):
                self.review(report)
        report.refresh_from_db()
        self.assertEqual(report.status, "pending")
        self.assertIsNone(report.disciplinary_record_id)
        self.assertIsNone(report.reviewed_by_id)
        self.assertEqual(self.counts(), before)

    def test_report_form_requires_scoped_student_active_code_and_description(self):
        data = dict(student=self.student.pk, code=self.minor.pk, description="Observed.")
        form = TeacherIncidentReportForm(data, user=self.teacher)
        self.assertFalse(form.is_valid())
        self.assertTrue(self._fresh_scoped_form(data).is_valid())
        self.assertIsInstance(form.fields["description"].widget, forms.Textarea)
        for changes in ({"student": self.other_student.pk}, {"description": " "},
                        {"immediate_action": "x" * 201}):
            self.assertFalse(self._fresh_scoped_form({**data, **changes}).is_valid())
        DisciplinaryCode.objects.filter(pk=self.minor.pk).update(is_active=False)
        self.assertFalse(self._fresh_scoped_form(data).is_valid())

    def _fresh_scoped_form(self, data):
        form = TeacherIncidentReportForm(data, user=self.teacher)
        form.fields["student"].queryset = Student.objects.filter(house=self.house)
        return form

    def test_review_form_requires_notes_and_sanction_only_when_recording(self):
        for data, valid in (
            ({"decision": "recorded", "decision_notes": "Verified.", "action_taken": "Warning"}, True),
            ({"decision": "recorded", "decision_notes": "Verified."}, False),
            ({"decision": "dismissed", "decision_notes": "Not substantiated."}, True),
            ({"decision": "dismissed", "decision_notes": " "}, False),
            ({"decision": "pending", "decision_notes": "Not a decision."}, False),
        ):
            with self.subTest(data=data):
                self.assertEqual(TeacherIncidentReviewForm(data).is_valid(), valid)

    def test_backfill_uses_historical_user_fields_without_inventing_identities(self):
        migration = import_module("core.migrations.0070_teacher_conduct")
        apps = MigrationLoader(connection).project_state(
            ("core", "0070_teacher_conduct"),
        ).apps
        HistoricalRecord = apps.get_model("core", "DisciplinaryRecord")
        linked_records = []
        for snapshot, expected_snapshot in (
            ("Archived housemaster name", "Archived housemaster name"),
            ("", "Legacy housemaster"),
        ):
            # Historical models bypass current save() snapshot stamping.
            historical = HistoricalRecord.objects.create(
                student_id=self.student.pk, academic_term_id=self.term.pk,
                offense="Linked", action_taken="Warning", logged_by_id=self.hm.housemaster.pk,
                logged_by_name_snapshot=snapshot,
            )
            linked = DisciplinaryRecord.objects.get(pk=historical.pk)
            self.assertEqual(linked.logged_by_display, "Legacy housemaster")
            linked_records.append((linked, expected_snapshot, linked.logged_by_display))
        missing = HistoricalRecord.objects.create(
            student_id=self.student.pk, academic_term_id=self.term.pk,
            offense="Missing", action_taken="Warning",
            logged_by_name_snapshot="Unknown former reporter",
        )
        with connection.schema_editor() as editor:
            migration.backfill_logged_by_user(apps, editor)
            migration.backfill_logged_by_user(apps, editor)
        for linked, expected_snapshot, before_display in linked_records:
            with self.subTest(snapshot=expected_snapshot, stage="backfilled"):
                linked.refresh_from_db()
                self.assertEqual(linked.logged_by_user_id, self.hm.pk)
                self.assertEqual(linked.logged_by_role_snapshot, "HOUSEMASTER")
                self.assertEqual(linked.logged_by_name_snapshot, expected_snapshot)
                self.assertEqual(linked.logged_by_display, before_display)
                linked.save(update_fields=["action_taken"])
                linked.refresh_from_db()
                self.assertEqual(linked.logged_by_name_snapshot, expected_snapshot)
        self.hm.housemaster.delete()
        for linked, expected_snapshot, _ in linked_records:
            with self.subTest(snapshot=expected_snapshot, stage="housemaster deleted"):
                linked.refresh_from_db()
                self.assertIsNone(linked.logged_by_id)
                self.assertEqual(linked.logged_by_user_id, self.hm.pk)
                self.assertEqual(linked.logged_by_display, expected_snapshot)
                linked.save(update_fields=["action_taken"])
                linked.refresh_from_db()
                self.assertEqual(linked.logged_by_name_snapshot, expected_snapshot)
        self.hm.delete()
        for linked, expected_snapshot, _ in linked_records:
            with self.subTest(snapshot=expected_snapshot, stage="user deleted"):
                linked.refresh_from_db()
                self.assertIsNone(linked.logged_by_user_id)
                self.assertEqual(linked.logged_by_display, expected_snapshot)
        missing.refresh_from_db()
        self.assertIsNone(missing.logged_by_user_id)
        self.assertEqual(missing.logged_by_name_snapshot, "Unknown former reporter")


class TeacherConductConcurrencyTests(TransactionTestCase):
    def test_concurrent_finalization_records_exactly_one_decision(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row-lock observation.")
        create_active_calendar()
        teacher = User.objects.create_user(username="concurrent-teacher")
        reviewer = User.objects.create_user(username="concurrent-reviewer")
        for user, role in ((teacher, StaffRole.TEACHER), (reviewer, StaffRole.ADMIN)):
            UserProfile.objects.update_or_create(user=user, defaults={"role": role})
        student = Student.objects.create(
            admission_no="TC-CONCURRENT", index_number="TC-CONCURRENT", full_name="Concurrent Student",
            gender=Student.Gender.MALE, residency=Student.ResidencyStatus.DAY,
            programme=Programme.objects.create(name="Concurrency programme", code="TCC"),
        )
        code = DisciplinaryCode.objects.create(
            code="TC-CONCURRENT", name="Concurrent incident", severity="Major",
        )
        report = submit_teacher_incident(
            actor=teacher, student=student, code=code, description="Observed incident.",
        )
        notices_before = StaffNotification.objects.count()
        winner_locked = Event()
        contender_attempted = Event()
        release_winner = Event()
        backends = {}
        outcomes = Queue()

        def finalize(name):
            db = connections["default"]

            def coordinate(execute, sql, params, many, context):
                if '"core_teacherincidentreport"' in sql and "FOR UPDATE" in sql:
                    if name == "contender":
                        contender_attempted.set()
                    result = execute(sql, params, many, context)
                    if name == "winner":
                        winner_locked.set()
                        if not release_winner.wait(timeout=10):
                            raise AssertionError("Timed out waiting to release the winner's lock.")
                    return result
                return execute(sql, params, many, context)

            try:
                with db.cursor() as cursor:
                    cursor.execute("SET statement_timeout = '15s'")
                    cursor.execute("SET lock_timeout = '10s'")
                    cursor.execute("SELECT pg_backend_pid()")
                    backends[name] = cursor.fetchone()[0]
                if name == "contender" and not winner_locked.wait(timeout=5):
                    raise AssertionError("The first reviewer never acquired the report lock.")
                actor = User.objects.get(pk=reviewer.pk)
                with db.execute_wrapper(coordinate):
                    result = review_teacher_incident(
                        TeacherIncidentReport(pk=report.pk), actor=actor, decision="recorded",
                        decision_notes=f"{name} evidence", action_taken=f"{name} warning",
                    )
                outcomes.put((name, result))
            except Exception as error:
                outcomes.put((name, error))
            finally:
                db.close()

        workers = [Thread(target=finalize, args=(name,), daemon=True)
                   for name in ("winner", "contender")]
        for worker in workers:
            worker.start()
        try:
            self.assertTrue(winner_locked.wait(timeout=5), "Winner did not acquire the row lock.")
            self.assertTrue(contender_attempted.wait(timeout=5), "Contender did not attempt the lock.")
            self.assertNotEqual(backends["winner"], backends["contender"])
            # Observe real database contention, not merely two sequential thread calls.
            blocked = False
            deadline = monotonic() + 5
            with connection.cursor() as cursor:
                while monotonic() < deadline:
                    cursor.execute(
                        "SELECT %s = ANY(pg_blocking_pids(%s))",
                        [backends["winner"], backends["contender"]],
                    )
                    if cursor.fetchone()[0]:
                        blocked = True
                        break
            self.assertTrue(blocked, "The second connection never blocked on the first reviewer.")
        finally:
            release_winner.set()
            for worker in workers:
                worker.join(timeout=20)
        self.assertFalse(any(worker.is_alive() for worker in workers), "Review workers did not finish.")
        results = dict(outcomes.get_nowait() for _ in workers)
        self.assertIsInstance(results["winner"], TeacherIncidentReport)
        self.assertIsInstance(results["contender"], ValidationError)
        self.assertIn("already been finalized", str(results["contender"]))
        report.refresh_from_db()
        self.assertEqual(report.status, "recorded")
        self.assertEqual(report.decision_notes, "winner evidence")
        self.assertEqual(report.action_taken, "winner warning")
        self.assertEqual(report.reviewed_by_id, reviewer.pk)
        self.assertEqual(report.reviewed_by_role_snapshot, "ADMIN")
        self.assertEqual(DisciplinaryRecord.objects.count(), 1)
        self.assertEqual(report.disciplinary_record.action_taken, "winner warning")
        self.assertEqual(AuditEvent.objects.filter(target_id=str(report.pk)).count(), 2)
        self.assertEqual(StaffNotification.objects.count(), notices_before + 1)
        self.assertEqual(StaffNotification.objects.filter(user=teacher).count(), 1)

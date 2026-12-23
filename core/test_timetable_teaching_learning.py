from datetime import date, time, timedelta
from decimal import Decimal
import json
import random
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.forms import (
    AssessmentConfigForm,
    BulkClassGroupGeneratorForm,
    StaffAccountForm,
    TeacherPreferenceForm,
)
from core.models import (
    AcademicTerm,
    AcademicYear,
    Assessment,
    AssessmentReminder,
    ClassAttendance,
    ClassAttendanceRecord,
    ClassGroup,
    ClassWork,
    Department,
    DisciplinaryCode,
    Dormitory,
    Examination,
    FormMasterAssignment,
    Guardian,
    House,
    HouseMaster,
    LessonAttendanceRecord,
    ParallelSubjectGroup,
    Period,
    Programme,
    ReservedPeriod,
    Schedule,
    SickBayVisit,
    StaffNotification,
    StaffRole,
    Student,
    Subject,
    ClassYear,
    SubjectAllocation,
    TeacherAttendance,
    TeacherClassification,
    TeacherIncidentReport,
    TeacherPreference,
    TimeSlot,
    TimeTable,
    TimetableGenerationReport,
    TotalAssessment,
    UserProfile,
)
from core.permissions import (
    can_access_teaching_workspace,
    can_manage_timetable,
    can_submit_classroom_conduct,
    get_available_workspaces,
    get_teaching_eligible_profiles_queryset,
    is_academic_head_or_admin,
    is_form_master_user,
    is_hod_user,
)
from core.views import _save_staff_account
from core.services.teaching_learning import (
    assign_or_reassign_form_master,
    carry_over_form_masters_to_year,
    get_academic_head_overview,
    get_form_master_class_overview,
    recalculate_total_assessments,
    record_classwork_marks,
    record_exam_marks,
    record_lesson_attendance,
)
from core.services.timetable import (
    GeneticTimetableGeneratorV2,
    assign_teacher_to_subject_class,
    build_class_group_names_for_programme,
    build_classroom_timetable_matrix,
    build_teacher_timetable_matrix,
    configure_yearly_bell_schedule,
    generate_programme_class_groups,
    initialize_standard_bell_schedule,
    notify_assigned_teachers_for_year,
    resolve_block_durations,
    submit_teacher_slot_preferences,
    sync_timetable_periods,
    validate_timetable_capacity,
)

User = get_user_model()


class TimetableAndTeachingLearningBackendTests(TestCase):
    def setUp(self):
        self.academic_year = AcademicYear.objects.create(
            name="2026/2027",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 7, 31),
            is_current=True,
        )
        self.term = AcademicTerm.objects.create(
            academic_year=self.academic_year,
            term=AcademicTerm.TermChoice.SEM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=date(2026, 9, 1),
            end_date=date(2026, 12, 18),
            is_current=True,
        )

        # Programmes
        self.prog_agric = Programme.objects.create(name="Agriculture", code="AS")
        self.prog_business = Programme.objects.create(name="Business", code="B")
        self.prog_arts = Programme.objects.create(name="General Arts", code="A")
        self.prog_science = Programme.objects.create(name="General Science", code="Sc")

        # Staff users & profiles
        self.academic_head_user = User.objects.create_user(
            username="acad_head",
            password="password123",
            first_name="Kofi",
            last_name="Mensah",
            is_staff=True,
        )
        self.academic_head_profile, _ = UserProfile.objects.update_or_create(
            user=self.academic_head_user,
            defaults={"role": StaffRole.ACADEMIC_HEAD},
        )

        self.hod_maths_user = User.objects.create_user(
            username="hod_maths",
            password="password123",
            first_name="Ama",
            last_name="Boateng",
            is_staff=True,
        )
        self.hod_maths_profile, _ = UserProfile.objects.update_or_create(
            user=self.hod_maths_user,
            defaults={"role": StaffRole.HOD},
        )

        self.teacher1_user = User.objects.create_user(
            username="tr_patrick",
            password="password123",
            first_name="Patrick",
            last_name="Ayamba",
            is_staff=True,
        )
        self.teacher1_profile, _ = UserProfile.objects.update_or_create(
            user=self.teacher1_user,
            defaults={"role": StaffRole.TEACHER},
        )

        self.teacher2_user = User.objects.create_user(
            username="tr_francis",
            password="password123",
            first_name="Francis",
            last_name="Gyasi",
            is_staff=True,
        )
        self.teacher2_profile, _ = UserProfile.objects.update_or_create(
            user=self.teacher2_user,
            defaults={"role": StaffRole.TEACHER},
        )

        self.teacher3_user = User.objects.create_user(
            username="tr_french",
            password="password123",
            first_name="Adwoa",
            last_name="Osei",
            is_staff=True,
        )
        self.teacher3_profile, _ = UserProfile.objects.update_or_create(
            user=self.teacher3_user,
            defaults={"role": StaffRole.TEACHER},
        )

        # Departments
        self.dept_maths = Department.objects.create(
            name="Mathematics & ICT",
            code="MATH",
            head=self.hod_maths_profile,
        )
        self.dept_langs = Department.objects.create(
            name="Languages & Liberal Arts",
            code="LANG",
        )

        # Subjects
        self.sub_cmaths = Subject.objects.create(
            name="Core Mathematics",
            short_name="C-MATHS",
            code="CMATH",
            category=Subject.Category.CORE,
            department=self.dept_maths,
            default_weekly_slots=4,
        )
        self.sub_ict = Subject.objects.create(
            name="Information & Communications Technology",
            short_name="ICT",
            code="ICT",
            category=Subject.Category.CORE,
            department=self.dept_maths,
            default_weekly_slots=2,
        )
        self.sub_french = Subject.objects.create(
            name="French",
            short_name="FRENCH",
            code="FRE",
            category=Subject.Category.ELECTIVE,
            department=self.dept_langs,
            default_weekly_slots=4,
        )
        self.sub_history = Subject.objects.create(
            name="History",
            short_name="HIST",
            code="HIST",
            category=Subject.Category.ELECTIVE,
            department=self.dept_langs,
            default_weekly_slots=4,
        )

    # ------------------------------------------------------------------
    # 1. Single-Division vs. Multi-Division ClassGroup Naming
    # ------------------------------------------------------------------

    def test_single_vs_multi_division_classgroup_naming_and_level_extraction(self):
        # Single-division programme (Agric -> 2AS, 3AS, no trailing 1)
        single_names = build_class_group_names_for_programme("AS", 2, divisions_count=1)
        self.assertEqual(single_names, ["2AS"])

        agric_classes = generate_programme_class_groups(
            programme=self.prog_agric,
            form_levels=(1, 2, 3),
            divisions_count=1,
        )
        self.assertEqual([c.name for c in agric_classes], ["1AS", "2AS", "3AS"])
        self.assertEqual(agric_classes[1].form_level, 2)
        self.assertEqual(agric_classes[1].level_choice, "SHS2")
        self.assertEqual(agric_classes[2].form_level, 3)

        # Multi-division programme (Science -> 3SC1, 3SC2; Programme.code normalizes to uppercase)
        sci_classes = generate_programme_class_groups(
            programme=self.prog_science,
            form_levels=(3,),
            divisions_count=2,
        )
        self.assertEqual([c.name for c in sci_classes], ["3SC1", "3SC2"])

        form = BulkClassGroupGeneratorForm(
            data={
                "programme": self.prog_business.pk,
                "form_levels": ["2", "3"],
                "divisions_count": 1,
            }
        )
        self.assertTrue(form.is_valid())

    # ------------------------------------------------------------------
    # 2. Academic Head Governance & Yearly Form Master Assignments
    # ------------------------------------------------------------------

    def test_academic_head_form_master_yearly_assignment_and_rollover(self):
        cg_2as = ClassGroup.objects.create(name="2AS", programme=self.prog_agric)
        cg_3b = ClassGroup.objects.create(name="3B", programme=self.prog_business)

        self.assertTrue(is_academic_head_or_admin(self.academic_head_user))
        self.assertTrue(can_manage_timetable(self.academic_head_user))
        self.assertFalse(is_academic_head_or_admin(self.teacher1_user))

        # Regular teacher or HOD cannot assign Form Masters
        with self.assertRaises(PermissionDenied):
            assign_or_reassign_form_master(
                academic_year=self.academic_year,
                class_group=cg_2as,
                teacher=self.teacher1_profile,
                actor=self.hod_maths_user,
            )

        # Academic Head assigns Form Masters for the current year
        assignment = assign_or_reassign_form_master(
            academic_year=self.academic_year,
            class_group=cg_2as,
            teacher=self.teacher1_profile,
            actor=self.academic_head_user,
            notes="Oversee Form 2 Agric",
        )
        cg_2as.refresh_from_db()
        self.assertEqual(cg_2as.form_master, self.teacher1_profile)
        self.assertIsNotNone(assignment.notified_at)
        self.assertTrue(
            StaffNotification.objects.filter(
                user=self.teacher1_user,
                kind=StaffNotification.Kind.FORM_MASTER_ASSIGNMENT,
            ).exists()
        )

        assign_or_reassign_form_master(
            academic_year=self.academic_year,
            class_group=cg_3b,
            teacher=self.teacher2_profile,
            actor=self.academic_head_user,
        )

        # Roll over Form Master assignments into next academic year
        next_year = AcademicYear.objects.create(
            name="2027/2028",
            start_date=date(2027, 9, 1),
            end_date=date(2028, 7, 31),
            is_current=False,
        )
        rollover = carry_over_form_masters_to_year(
            source_year=self.academic_year,
            target_year=next_year,
            actor=self.academic_head_user,
        )
        self.assertEqual(rollover["assigned_count"], 2)
        self.assertEqual(
            FormMasterAssignment.objects.filter(academic_year=next_year).count(),
            2,
        )

    def test_academic_service_writes_are_denied_when_feature_is_disabled(self):
        from core.services.teaching_learning import (
            create_assessment_reminder,
            record_teacher_attendance,
            toggle_assessment_reminder,
        )

        class_group = ClassGroup.objects.create(
            name="1AS",
            programme=self.prog_agric,
        )
        reminder = AssessmentReminder.objects.create(
            academic_year=self.academic_year,
            teacher=self.teacher1_profile,
            title="Submit marks",
            due_date=date(2026, 11, 30),
        )
        next_year = AcademicYear.objects.create(
            name="2027/2028-disabled",
            start_date=date(2027, 9, 1),
            end_date=date(2028, 7, 31),
            is_current=False,
        )

        with patch(
            "core.services.teaching_learning.feature_enabled",
            return_value=False,
        ):
            with self.assertRaises(PermissionDenied):
                assign_or_reassign_form_master(
                    academic_year=self.academic_year,
                    class_group=class_group,
                    teacher=self.teacher1_profile,
                    actor=self.academic_head_user,
                )
            with self.assertRaises(PermissionDenied):
                carry_over_form_masters_to_year(
                    source_year=self.academic_year,
                    target_year=next_year,
                    actor=self.academic_head_user,
                )
            with self.assertRaises(PermissionDenied):
                record_teacher_attendance(
                    academic_year=self.academic_year,
                    teacher=self.teacher1_profile,
                    status=TeacherAttendance.Status.PRESENT,
                    recorded_by=self.academic_head_user,
                )
            with self.assertRaises(PermissionDenied):
                create_assessment_reminder(
                    academic_year=self.academic_year,
                    teacher=self.teacher1_profile,
                    title="Submit marks",
                    due_date=date(2026, 11, 30),
                    actor=self.teacher1_user,
                )
            with self.assertRaises(PermissionDenied):
                toggle_assessment_reminder(
                    reminder,
                    actor=self.teacher1_user,
                )
            with self.assertRaises(PermissionDenied):
                assign_or_reassign_form_master(
                    academic_year=self.academic_year,
                    class_group=class_group,
                    teacher=self.teacher1_profile,
                    actor=None,
                )

        self.assertFalse(
            FormMasterAssignment.objects.filter(
                academic_year=self.academic_year,
                class_group=class_group,
            ).exists()
        )
        self.assertFalse(
            TeacherAttendance.objects.filter(
                academic_year=self.academic_year,
                teacher=self.teacher1_profile,
            ).exists()
        )
        self.assertEqual(
            AssessmentReminder.objects.filter(teacher=self.teacher1_profile).count(),
            1,
        )
        reminder.refresh_from_db()
        self.assertFalse(reminder.is_completed)

    def test_timetable_teacher_assignment_requires_academic_feature(self):
        class_group = ClassGroup.objects.create(
            name="1AS",
            programme=self.prog_agric,
        )

        with patch(
            "core.services.timetable.feature_enabled",
            return_value=False,
        ):
            with self.assertRaises(PermissionDenied):
                assign_teacher_to_subject_class(
                    academic_year=self.academic_year,
                    teacher=self.teacher1_profile,
                    subject=self.sub_cmaths,
                    class_group=class_group,
                    assigned_by=self.academic_head_user,
                )

        self.assertFalse(
            TeacherClassification.objects.filter(
                academic_year=self.academic_year,
                subject=self.sub_cmaths,
                class_group=class_group,
            ).exists()
        )

    @patch(
        "core.services.teaching_learning.feature_enabled",
        return_value=False,
    )
    def test_staff_configuration_can_assign_form_master_when_feature_is_disabled(
        self,
        mock_feature,
    ):
        class_group = ClassGroup.objects.create(
            name="1AS-config",
            programme=self.prog_agric,
        )
        admin = User.objects.create_superuser(
            "config_admin_feature_off",
            "config_admin_feature_off@school.com",
            "password123",
        )
        self.client.force_login(admin)

        response = self.client.post(
            reverse("core:configuration_entity_create", args=["staff"]),
            {
                "username": "fm_configured_feature_off",
                "first_name": "Esi",
                "last_name": "Assigned",
                "email": "fm_configured_feature_off@school.com",
                "role": StaffRole.FORM_MASTER,
                "academic_duties_submitted": "1",
                "form_master_classes": [str(class_group.pk)],
                "password": "FmFeatureOff!2026",
                "is_active": "true",
            },
            follow=True,
        )

        self.assertContains(response, "Staff account saved.")
        profile = User.objects.get(username="fm_configured_feature_off").profile
        self.assertTrue(
            FormMasterAssignment.objects.filter(
                academic_year=self.academic_year,
                teacher=profile,
                class_group=class_group,
                is_active=True,
            ).exists()
        )

    # ------------------------------------------------------------------
    # 3. HOD Pre-Generation Allocation, Notification & Teacher Preferences
    # ------------------------------------------------------------------

    def test_hod_allocation_notification_and_advisory_preference_window(self):
        cg_2as = ClassGroup.objects.create(name="2AS", programme=self.prog_agric)
        timetable = TimeTable.objects.create(
            academic_year=self.academic_year,
            planned_generation_date=timezone.localdate() + timedelta(days=14),
            allocation_lead_days=14,
            preference_window_open=True,
            preference_deadline=timezone.localdate() + timedelta(days=10),
        )
        slots = initialize_standard_bell_schedule(timetable, include_bookends=True)
        self.assertEqual(
            timetable.recommended_allocation_open_date,
            timezone.localdate(),
        )

        self.assertTrue(is_hod_user(self.hod_maths_user))
        self.assertFalse(can_access_teaching_workspace(self.hod_maths_user))
        self.assertTrue(can_access_teaching_workspace(self.teacher1_user))

        # HOD of Maths cannot assign Languages subject
        with self.assertRaises(PermissionDenied):
            assign_teacher_to_subject_class(
                academic_year=self.academic_year,
                teacher=self.teacher3_profile,
                subject=self.sub_french,
                class_group=cg_2as,
                assigned_by=self.hod_maths_user,
            )

        # Unassigned teacher cannot submit slot preferences
        with self.assertRaises(ValidationError):
            submit_teacher_slot_preferences(
                academic_year=self.academic_year,
                teacher=self.teacher1_profile,
                preferred_days=["Mon", "Tue"],
            )

        # HOD assigns teacher1 to Core Maths in 2AS (2 weeks before timetable generation)
        tc = assign_teacher_to_subject_class(
            academic_year=self.academic_year,
            teacher=self.teacher1_profile,
            subject=self.sub_cmaths,
            class_group=cg_2as,
            assigned_by=self.hod_maths_user,
            notify=False,
        )
        self.assertIsNone(tc.notified_at)

        # Notify all assigned teachers in the department
        notif_result = notify_assigned_teachers_for_year(
            academic_year=self.academic_year,
            department=self.dept_maths,
            actor=self.hod_maths_user,
        )
        self.assertEqual(notif_result["teachers_notified"], 1)
        tc.refresh_from_db()
        self.assertIsNotNone(tc.notified_at)
        self.assertTrue(
            StaffNotification.objects.filter(
                user=self.teacher1_user,
                kind=StaffNotification.Kind.TEACHING_ASSIGNMENT,
            ).exists()
        )

        # Teacher submits advisory teaching slot preferences while window is open
        morning_slots = [
            s for s in slots if s.type == TimeSlot.SlotType.LESSON and s.label in ("1ST", "2ND")
        ]
        pref = submit_teacher_slot_preferences(
            academic_year=self.academic_year,
            teacher=self.teacher1_profile,
            preferred_days=["Mon", "Wed"],
            preferred_timeslots=morning_slots,
            notes="Prefer morning slots on Monday and Wednesday",
        )
        self.assertEqual(pref.preferred_days, ["Mon", "Wed"])
        self.assertEqual(pref.preferred_timeslots.count(), 2)

        # When the preference window closes, submissions are rejected
        timetable.preference_window_open = False
        timetable.save(update_fields=["preference_window_open"])
        with self.assertRaises(ValidationError):
            submit_teacher_slot_preferences(
                academic_year=self.academic_year,
                teacher=self.teacher1_profile,
                preferred_days=["Thu"],
            )

    # ------------------------------------------------------------------
    # 4. Yearly Dynamic Bell Schedule (3:00 PM vs 4:00 PM) & Randomized Block Splits
    # ------------------------------------------------------------------

    def test_bell_schedule_break_barriers_and_split_strategies(self):
        # 1. Test Last Year's Timetable (7:00 AM to 3:00 PM / 15:00 closing -> 7 periods/day = 35/week)
        last_year = AcademicYear.objects.create(
            name="2025/2026",
            start_date=date(2025, 9, 1),
            end_date=date(2026, 7, 31),
            is_current=False,
        )
        tt_last_year = TimeTable.objects.create(academic_year=last_year)
        slots_3pm = configure_yearly_bell_schedule(
            tt_last_year,
            lessons_start_time=time(7, 0),
            lessons_end_time=time(15, 0),
            period_duration_minutes=60,
            include_bookends=True,
        )
        lesson_slots_3pm = [
            s for s in slots_3pm if s.type == TimeSlot.SlotType.LESSON
        ]
        self.assertEqual(len(lesson_slots_3pm), 7)
        self.assertEqual([s.label for s in lesson_slots_3pm], ["1ST", "2ND", "3RD", "4TH", "5TH", "6TH", "7TH"])
        closing_3pm = [s for s in slots_3pm if s.label == "CLOSING"][0]
        self.assertEqual(closing_3pm.start, time(15, 0))
        self.assertEqual(closing_3pm.end, time(16, 0))

        # 2. Test This Year's Timetable (7:00 AM to 4:00 PM / 16:00 closing -> 8 periods/day = 40/week)
        timetable = TimeTable.objects.create(academic_year=self.academic_year)
        slots = configure_yearly_bell_schedule(
            timetable,
            lessons_start_time=time(7, 0),
            lessons_end_time=time(16, 0),
            period_duration_minutes=60,
            include_bookends=True,
        )
        by_label = {s.label: s for s in slots}
        lesson_slots_4pm = [
            s for s in slots if s.type == TimeSlot.SlotType.LESSON
        ]
        self.assertEqual(len(lesson_slots_4pm), 8)
        self.assertEqual(by_label["CLOSING"].start, time(16, 0))
        self.assertEqual(by_label["CLOSING"].end, time(17, 0))

        # 1ST pairs with 2ND, but 2ND CANNOT pair with 3RD because BREAK FAST sits between them
        self.assertEqual(by_label["1ST"].can_be_double_with, by_label["2ND"])
        self.assertIsNone(by_label["2ND"].can_be_double_with)
        self.assertEqual(by_label["3RD"].can_be_double_with, by_label["4TH"])
        self.assertEqual(by_label["4TH"].can_be_double_with, by_label["5TH"])
        # 5TH CANNOT pair with 6TH because LUNCH sits between them
        self.assertIsNone(by_label["5TH"].can_be_double_with)
        self.assertEqual(by_label["6TH"].can_be_double_with, by_label["7TH"])
        self.assertEqual(by_label["7TH"].can_be_double_with, by_label["8TH"])
        self.assertIsNone(by_label["8TH"].can_be_double_with)
        self.assertIsNone(by_label["CLEANING/MORNING PREP"].can_be_double_with)

        # 3. Verify randomized block splitting rules:
        # 4 = [2, 2] or [2, 1, 1]*, 3 = [2, 1]*, 2 = [2], 1 = [1]
        rng = random.Random(101)
        observed_4 = {
            tuple(resolve_block_durations(4, Subject.SplitStrategy.AUTO, rng=rng))
            for _ in range(40)
        }
        self.assertIn((2, 2), observed_4)
        self.assertTrue(
            observed_4 & {(2, 1, 1), (1, 2, 1), (1, 1, 2)},
            f"Expected randomized [2, 1, 1]* variants in {observed_4}",
        )
        self.assertTrue(
            observed_4.issubset({(2, 2), (2, 1, 1), (1, 2, 1), (1, 1, 2)})
        )

        observed_3 = {
            tuple(resolve_block_durations(3, Subject.SplitStrategy.AUTO, rng=rng))
            for _ in range(30)
        }
        self.assertEqual(observed_3, {(2, 1), (1, 2)})
        self.assertEqual(resolve_block_durations(2, Subject.SplitStrategy.AUTO), [2])
        self.assertEqual(resolve_block_durations(1, Subject.SplitStrategy.AUTO), [1])

    # ------------------------------------------------------------------
    # 5. Upgraded V2 Generator: PDF Constraints + Advisory Preferences
    # ------------------------------------------------------------------

    def test_v2_generator_enforces_pdf_constraints_and_advisory_preferences(self):
        """
        End-to-end test of `GeneticTimetableGeneratorV2` verifying:
        1. 4/3/2/1 credit-hour allocations (no 5-slot weekly schedule):
           - 4 slots -> `[2, 2]` or `[2, 1, 1]*`
           - 3 slots -> `[2, 1]*`
           - 2 slots -> `[2]`
           - 1 slot  -> `[1]`
        2. School-wide ReservedPeriods (`WORSHIP` on Wed 1ST, `PLC/VLC` on Tue 4TH-5TH)
           vs. Form-3-only ReservedPeriod (`RESEARCH` on Wed 2ND for `SHS3` only).
        3. Intra-class Parallel Electives (`FRENCH` / `HIST` in `2AS` via `ParallelSubjectGroup`).
        4. Inter-class Combined / Joint Sessions (`3B` and `3A3` taught `ICT` together by `tr_patrick`).
        5. Advisory Teacher Preferences & Bottleneck Resolution Log.
        """
        timetable = TimeTable.objects.create(
            academic_year=self.academic_year,
            lessons_start_time=time(7, 0),
            lessons_end_time=time(16, 0),
            period_duration_minutes=60,
            include_bookends=True,
        )
        slots = configure_yearly_bell_schedule(timetable, include_bookends=True)
        slot_by_label = {s.label: s for s in slots}

        cg_2as = ClassGroup.objects.create(name="2AS", programme=self.prog_agric)
        cg_3b = ClassGroup.objects.create(name="3B", programme=self.prog_business)
        cg_3a3 = ClassGroup.objects.create(name="3A3", programme=self.prog_arts)

        # Reserved Periods:
        # - WORSHIP: Wednesday 1ST for ALL forms
        # - PLC/VLC: Tuesday 4TH & 5TH for ALL forms
        # - RESEARCH: Wednesday 2ND for SHS3 (Form 3) ONLY
        ReservedPeriod.objects.create(
            timetable=timetable,
            name="WORSHIP",
            short_code="WORSHIP",
            day=Period.Day.WEDNESDAY,
            timeslot=slot_by_label["1ST"],
            applies_to_level=ReservedPeriod.LevelScope.ALL,
        )
        ReservedPeriod.objects.create(
            timetable=timetable,
            name="PLC/VLC",
            short_code="PLC/VLC",
            day=Period.Day.TUESDAY,
            timeslot=slot_by_label["4TH"],
            applies_to_level=ReservedPeriod.LevelScope.ALL,
        )
        ReservedPeriod.objects.create(
            timetable=timetable,
            name="PLC/VLC",
            short_code="PLC/VLC",
            day=Period.Day.TUESDAY,
            timeslot=slot_by_label["5TH"],
            applies_to_level=ReservedPeriod.LevelScope.ALL,
        )
        ReservedPeriod.objects.create(
            timetable=timetable,
            name="RESEARCH",
            short_code="R",
            day=Period.Day.WEDNESDAY,
            timeslot=slot_by_label["2ND"],
            applies_to_level=ReservedPeriod.LevelScope.SHS3,
        )

        # Additional subjects to test 4, 3, 2, 1 slot splits (zero 5-slot subjects)
        sub_eng = Subject.objects.create(
            name="English Language",
            short_name="ENG",
            code="ENG",
            category=Subject.Category.CORE,
            department=self.dept_langs,
            default_weekly_slots=4,
        )
        sub_pe = Subject.objects.create(
            name="Physical Education",
            short_name="PE",
            code="PE",
            category=Subject.Category.CORE,
            department=self.dept_maths,
            default_weekly_slots=3,
        )

        # Allocations (only 4, 3, 2 slots/week — no 5-period subjects)
        for form_code in ("2", "3"):
            SubjectAllocation.objects.create(
                academic_year=self.academic_year,
                subject=self.sub_cmaths,
                form=form_code,
                required_slots=4,
            )
            SubjectAllocation.objects.create(
                academic_year=self.academic_year,
                subject=sub_eng,
                form=form_code,
                required_slots=4,
            )
            SubjectAllocation.objects.create(
                academic_year=self.academic_year,
                subject=sub_pe,
                form=form_code,
                required_slots=3,
            )
            SubjectAllocation.objects.create(
                academic_year=self.academic_year,
                subject=self.sub_ict,
                form=form_code,
                required_slots=2,
            )
        SubjectAllocation.objects.create(
            academic_year=self.academic_year,
            subject=self.sub_french,
            form="2",
            required_slots=4,
        )
        SubjectAllocation.objects.create(
            academic_year=self.academic_year,
            subject=self.sub_history,
            form="2",
            required_slots=4,
        )

        # Intra-class Parallel Subject Group in 2AS: FRENCH and HIST taught at the same time
        pg = ParallelSubjectGroup.objects.create(
            academic_year=self.academic_year,
            class_group=cg_2as,
            name="Elective Pair A",
        )
        pg.subjects.set([self.sub_french, self.sub_history])

        # Teacher Classifications:
        # 1. 2AS: C-MATHS (tr_patrick, 4), ENG (tr_french, 4), PE (tr_francis, 3), FRENCH/HIST parallel (tr_french / tr_francis, 4)
        assign_teacher_to_subject_class(
            self.academic_year, self.teacher1_profile, self.sub_cmaths, cg_2as
        )
        assign_teacher_to_subject_class(
            self.academic_year, self.teacher3_profile, sub_eng, cg_2as
        )
        assign_teacher_to_subject_class(
            self.academic_year, self.teacher2_profile, sub_pe, cg_2as
        )
        assign_teacher_to_subject_class(
            self.academic_year, self.teacher3_profile, self.sub_french, cg_2as
        )
        assign_teacher_to_subject_class(
            self.academic_year, self.teacher2_profile, self.sub_history, cg_2as
        )

        # 2. 3B & 3A3: Joint/Combined ICT class taught together by tr_patrick (`3B/3A3`, 2 slots)
        assign_teacher_to_subject_class(
            self.academic_year,
            self.teacher1_profile,
            self.sub_ict,
            cg_3b,
            joint_group="ICT-3B-3A3",
        )
        assign_teacher_to_subject_class(
            self.academic_year,
            self.teacher1_profile,
            self.sub_ict,
            cg_3a3,
            joint_group="ICT-3B-3A3",
        )
        # 3. 3B: C-MATHS (4 slots) taught by tr_patrick, PE (3 slots) taught by tr_francis
        assign_teacher_to_subject_class(
            self.academic_year, self.teacher1_profile, self.sub_cmaths, cg_3b
        )
        assign_teacher_to_subject_class(
            self.academic_year, self.teacher2_profile, sub_pe, cg_3b
        )

        capacity = validate_timetable_capacity(timetable)
        self.assertTrue(capacity["is_valid"])
        self.assertEqual(capacity["total_weekly_lesson_periods"], 40)
        self.assertEqual(capacity["classes"]["2AS"]["reserved_periods"], 3)
        self.assertEqual(capacity["classes"]["3B"]["reserved_periods"], 4)

        # Advisory Teacher Preferences:
        # - tr_francis prefers Monday, Wednesday, Thursday, Friday (feasible for his 10 slots)
        submit_teacher_slot_preferences(
            academic_year=self.academic_year,
            teacher=self.teacher2_profile,
            preferred_days=["Mon", "Wed", "Thu", "Fri"],
        )
        # - tr_patrick submits an impossible-to-fully-satisfy preference (only Monday 1ST = 1 slot,
        #   whereas tr_patrick teaches 4 + 4 + 2 = 10 slots!). System must override without failing.
        submit_teacher_slot_preferences(
            academic_year=self.academic_year,
            teacher=self.teacher1_profile,
            preferred_days=["Mon"],
            preferred_timeslots=[slot_by_label["1ST"]],
        )

        generator = GeneticTimetableGeneratorV2(
            academic_year=self.academic_year,
            population_size=14,
            generations=25,
            random_seed=42,
        )
        result = generator.generate(triggered_by=self.academic_head_user)

        self.assertTrue(result["success"], f"Unexpected conflicts: {result['conflicts']}")
        self.assertEqual(result["stats"]["remaining_conflicts"], 0)
        self.assertEqual(result["stats"]["high_severity_issues"], 0)

        # Check saved TimetableGenerationReport
        report = TimetableGenerationReport.objects.get(pk=result["report_id"])
        self.assertEqual(report.status, TimetableGenerationReport.Status.SUCCESS)
        self.assertGreater(report.preferences_evaluated, 0)
        self.assertGreater(report.preferences_satisfied, 0)
        self.assertGreater(report.preferences_overridden, 0)

        # tr_francis preferences should be completely satisfied
        francis_pref_report = report.preference_report_json["teachers"][
            str(self.teacher2_profile.pk)
        ]
        self.assertEqual(francis_pref_report["overridden_slots"], 0)
        self.assertEqual(
            francis_pref_report["system_decision"], "COMPLETELY_SATISFIED"
        )

        # tr_patrick's 1-slot preference was partially satisfied / overridden by system decision
        patrick_pref_report = report.preference_report_json["teachers"][
            str(self.teacher1_profile.pk)
        ]
        self.assertGreater(patrick_pref_report["overridden_slots"], 0)

        # Check Level-Scoped Reserved Periods:
        # Wed 2ND is reserved as 'R' (RESEARCH) in 3B and 3A3 (SHS3), but NOT reserved in 2AS (SHS2)
        wed_2nd_period = Period.objects.get(
            timetable=timetable,
            day=Period.Day.WEDNESDAY,
            timeslot=slot_by_label["2ND"],
        )
        self.assertTrue(
            Schedule.objects.filter(
                timetable=timetable,
                class_group=cg_3b,
                period=wed_2nd_period,
                reserved_label="R",
            ).exists()
        )
        self.assertFalse(
            Schedule.objects.filter(
                timetable=timetable,
                class_group=cg_2as,
                period=wed_2nd_period,
                reserved_label="R",
            ).exists()
        )

        # Check Joint Multi-Class Sessions (`3B` and `3A3` for `ICT`):
        ict_3b_periods = set(
            Schedule.objects.filter(
                timetable=timetable,
                class_group=cg_3b,
                subject=self.sub_ict,
            ).values_list("period_id", flat=True)
        )
        ict_3a3_periods = set(
            Schedule.objects.filter(
                timetable=timetable,
                class_group=cg_3a3,
                subject=self.sub_ict,
            ).values_list("period_id", flat=True)
        )
        self.assertEqual(len(ict_3b_periods), 2)
        self.assertEqual(ict_3b_periods, ict_3a3_periods)

        # Check Intra-Class Parallel Electives (`FRENCH` and `HIST` in `2AS`):
        french_2as_periods = set(
            Schedule.objects.filter(
                timetable=timetable,
                class_group=cg_2as,
                subject=self.sub_french,
            ).values_list("period_id", flat=True)
        )
        hist_2as_periods = set(
            Schedule.objects.filter(
                timetable=timetable,
                class_group=cg_2as,
                subject=self.sub_history,
            ).values_list("period_id", flat=True)
        )
        self.assertEqual(len(french_2as_periods), 4)
        self.assertEqual(french_2as_periods, hist_2as_periods)

        # Check 4-credit subject (`C-MATHS` in `3B`) has 4 slots split into either [2, 2] (2 days) or [2, 1, 1]* (3 days)
        cmath_3b_days = list(
            Schedule.objects.filter(
                timetable=timetable,
                class_group=cg_3b,
                subject=self.sub_cmaths,
            ).values_list("period__day", flat=True)
        )
        self.assertEqual(len(cmath_3b_days), 4)
        self.assertIn(len(set(cmath_3b_days)), {2, 3})

        # Check 3-credit subject (`PE` in `3B`) has 3 slots across 2 distinct days ([2, 1]*)
        pe_3b_days = list(
            Schedule.objects.filter(
                timetable=timetable,
                class_group=cg_3b,
                subject=sub_pe,
            ).values_list("period__day", flat=True)
        )
        self.assertEqual(len(pe_3b_days), 3)
        self.assertEqual(len(set(pe_3b_days)), 2)

        # Check Matrix Builders for Class & Teacher Print Grids
        class_matrix = build_classroom_timetable_matrix(timetable, cg_2as)
        self.assertEqual(len(class_matrix["rows"]), 5)
        parallel_cells = [
            cell
            for row in class_matrix["rows"]
            for cell in row["cells"]
            if cell.get("is_parallel")
        ]
        self.assertEqual(sum(c["colspan"] for c in parallel_cells), 4)

        teacher_matrix = build_teacher_timetable_matrix(
            timetable, self.teacher1_profile
        )
        joint_cells = [
            cell
            for row in teacher_matrix["rows"]
            for cell in row["cells"]
            if cell.get("is_joint")
        ]
        self.assertEqual(len(joint_cells), 1)
        self.assertEqual(joint_cells[0]["class_label"], "3A3/3B")
        self.assertEqual(joint_cells[0]["colspan"], 2)

    # ------------------------------------------------------------------
    # 6. Teaching & Learning: Lesson Attendance, SBA + Exam & Overviews
    # ------------------------------------------------------------------

    def test_lesson_attendance_and_continuous_assessment_sba_grading(self):
        cg_2as = ClassGroup.objects.create(name="2AS", programme=self.prog_agric)
        house = House.objects.create(name="Kwame Nkrumah House")
        guardian = Guardian.objects.create(
            full_name="Mr. Mensah",
            phone_number="+233240000001",
        )

        student1 = Student.objects.create(
            admission_no="SHS-2026-001",
            index_number="1020304001",
            full_name="Abena Boateng",
            gender=Student.Gender.FEMALE,
            programme=self.prog_agric,
            class_group=cg_2as,
            house=house,
            residency=Student.ResidencyStatus.DAY,
            guardian=guardian,
        )
        student2 = Student.objects.create(
            admission_no="SHS-2026-002",
            index_number="1020304002",
            full_name="Kwesi Appiah",
            gender=Student.Gender.MALE,
            programme=self.prog_agric,
            class_group=cg_2as,
            house=house,
            residency=Student.ResidencyStatus.DAY,
            guardian=guardian,
        )

        assign_or_reassign_form_master(
            academic_year=self.academic_year,
            class_group=cg_2as,
            teacher=self.teacher1_profile,
            actor=self.academic_head_user,
        )
        assign_teacher_to_subject_class(
            academic_year=self.academic_year,
            teacher=self.teacher1_profile,
            subject=self.sub_cmaths,
            class_group=cg_2as,
            assigned_by=self.hod_maths_user,
        )

        # 1. Record Lesson Attendance
        session = record_lesson_attendance(
            academic_year=self.academic_year,
            academic_term=self.term,
            class_group=cg_2as,
            subject=self.sub_cmaths,
            teacher=self.teacher1_profile,
            status_by_student_id={
                student1.pk: LessonAttendanceRecord.Status.PRESENT,
                student2.pk: LessonAttendanceRecord.Status.ABSENT,
            },
            topic_taught="Quadratic Equations",
        )
        self.assertEqual(session.records.count(), 2)

        # 2. Continuous Assessment (30% SBA / 70% Exam)
        bad_form = AssessmentConfigForm(
            data={
                "classwork_percentage": "40.00",
                "exam_percentage": "70.00",
                "is_locked": False,
            }
        )
        self.assertFalse(bad_form.is_valid())

        assessment = Assessment.objects.create(
            academic_year=self.academic_year,
            academic_term=self.term,
            class_group=cg_2as,
            subject=self.sub_cmaths,
            teacher=self.teacher1_profile,
            classwork_percentage=Decimal("30.00"),
            exam_percentage=Decimal("70.00"),
        )
        cw1 = ClassWork.objects.create(
            assessment=assessment,
            title="Quiz 1",
            max_score=Decimal("20.00"),
        )
        cw2 = ClassWork.objects.create(
            assessment=assessment,
            title="Mid-Term Test",
            max_score=Decimal("20.00"),
        )
        exam = Examination.objects.create(
            assessment=assessment,
            title="End of First Semester Exam",
            max_score=Decimal("100.00"),
        )

        # Student 1: 18/20 + 18/20 = 36/40 SBA (90% of 30 = 27.00) + 80/100 Exam (80% of 70 = 56.00) -> 83.00% (A1, Rank 1)
        # Student 2: 10/20 + 10/20 = 20/40 SBA (50% of 30 = 15.00) + 50/100 Exam (50% of 70 = 35.00) -> 50.00% (C6, Rank 2)
        record_classwork_marks(
            cw1,
            {student1.pk: Decimal("18.00"), student2.pk: Decimal("10.00")},
            recalculate=False,
        )
        record_classwork_marks(
            cw2,
            {student1.pk: Decimal("18.00"), student2.pk: Decimal("10.00")},
            recalculate=False,
        )
        record_exam_marks(
            exam,
            {student1.pk: Decimal("80.00"), student2.pk: Decimal("50.00")},
            recalculate=True,
        )

        tot1 = TotalAssessment.objects.get(assessment=assessment, student=student1)
        tot2 = TotalAssessment.objects.get(assessment=assessment, student=student2)

        self.assertEqual(tot1.scaled_classwork_score, Decimal("27.00"))
        self.assertEqual(tot1.scaled_exam_score, Decimal("56.00"))
        self.assertEqual(tot1.total_score, Decimal("83.00"))
        self.assertEqual(tot1.grade, "A1")
        self.assertEqual(tot1.remarks, "Excellent")
        self.assertEqual(tot1.position, 1)

        self.assertEqual(tot2.scaled_classwork_score, Decimal("15.00"))
        self.assertEqual(tot2.scaled_exam_score, Decimal("35.00"))
        self.assertEqual(tot2.total_score, Decimal("50.00"))
        self.assertEqual(tot2.grade, "C6")
        self.assertEqual(tot2.remarks, "Credit")
        self.assertEqual(tot2.position, 2)

        # 3. Form Master & Academic Head Overviews
        fm_overview = get_form_master_class_overview(
            academic_year=self.academic_year,
            class_group=cg_2as,
            actor=self.teacher1_user,
        )
        self.assertEqual(fm_overview["students_count"], 2)
        self.assertEqual(fm_overview["student_summaries"][0]["average_score"], Decimal("83.00"))
        self.assertEqual(fm_overview["student_summaries"][0]["attendance_rate"], 100.0)
        self.assertEqual(fm_overview["student_summaries"][1]["attendance_rate"], 0.0)

        ah_overview = get_academic_head_overview(self.academic_year)
        self.assertEqual(ah_overview["form_masters_assigned"], 1)
        self.assertEqual(ah_overview["total_teacher_allocations"], 1)
        self.assertEqual(ah_overview["lesson_attendance_sessions"], 1)
        self.assertEqual(ah_overview["assessments_count"], 1)

    # ------------------------------------------------------------------
    # 7. Full-Capacity 36/37-Period Multi-Class Stress Test & Sample Dump
    # ------------------------------------------------------------------

    def test_full_capacity_multi_class_simulation_and_repair(self):
        """
        Stress-test a densely packed 36-lesson-period/week curriculum across
        4 classes (`2AS`, `2A1`, `3B`, `3A3`) with 10 subjects per class
        (8 subjects @ 4 periods + 2 subjects @ 2 periods = 36 periods/week,
        plus 3–4 reserved periods = 39–40 out of 40 total weekly slots!),
        shared teachers across classes, parallel electives, joint classes,
        and competing teacher preferences.
        """
        timetable = TimeTable.objects.create(
            academic_year=self.academic_year,
            lessons_start_time=time(7, 0),
            lessons_end_time=time(16, 0),
            period_duration_minutes=60,
            include_bookends=True,
        )
        slots = configure_yearly_bell_schedule(timetable, include_bookends=True)
        slot_by_label = {s.label: s for s in slots}

        # Classes: 2AS (Single-div Agric), 2A1 (Multi-div Arts), 3B (Single-div Business), 3A3 (Multi-div Arts)
        cg_2as = ClassGroup.objects.create(name="2AS", programme=self.prog_agric)
        cg_2a1 = ClassGroup.objects.create(name="2A1", programme=self.prog_arts)
        cg_3b = ClassGroup.objects.create(name="3B", programme=self.prog_business)
        cg_3a3 = ClassGroup.objects.create(name="3A3", programme=self.prog_arts)

        # Reserved Periods:
        # - WORSHIP: Wed 1ST (ALL)
        # - PLC/VLC: Tue 4TH-5TH (ALL)
        # - RESEARCH: Wed 2ND (SHS3 only -> 3B and 3A3 have 36 net periods; 2AS and 2A1 have 37 net periods!)
        ReservedPeriod.objects.create(
            timetable=timetable,
            name="WORSHIP",
            short_code="WORSHIP",
            day=Period.Day.WEDNESDAY,
            timeslot=slot_by_label["1ST"],
            applies_to_level=ReservedPeriod.LevelScope.ALL,
        )
        ReservedPeriod.objects.create(
            timetable=timetable,
            name="PLC/VLC",
            short_code="PLC/VLC",
            day=Period.Day.TUESDAY,
            timeslot=slot_by_label["4TH"],
            applies_to_level=ReservedPeriod.LevelScope.ALL,
        )
        ReservedPeriod.objects.create(
            timetable=timetable,
            name="PLC/VLC",
            short_code="PLC/VLC",
            day=Period.Day.TUESDAY,
            timeslot=slot_by_label["5TH"],
            applies_to_level=ReservedPeriod.LevelScope.ALL,
        )
        ReservedPeriod.objects.create(
            timetable=timetable,
            name="RESEARCH",
            short_code="R",
            day=Period.Day.WEDNESDAY,
            timeslot=slot_by_label["2ND"],
            applies_to_level=ReservedPeriod.LevelScope.SHS3,
        )

        # Create additional teachers and subjects for a full 10-subject curriculum per class
        extra_teachers = {}
        for code, fname, lname in [
            ("eng", "Samuel", "Owusu"),
            ("sci", "Grace", "Mensah"),
            ("soc", "Daniel", "Koomson"),
            ("pe", "Emmanuel", "Tetteh"),
            ("e1", "comfort", "Asare"),
            ("e2", "Richard", "Antwi"),
            ("e3", "millicent", "Boadu"),
            ("e4", "joseph", "Quaye"),
            ("e5", "patience", "Appiah"),
            ("e6", "isaac", "Ofori"),
        ]:
            u = User.objects.create_user(
                username=f"tr_{code}",
                password="password123",
                first_name=fname.title(),
                last_name=lname.title(),
                is_staff=True,
            )
            p, _ = UserProfile.objects.update_or_create(
                user=u, defaults={"role": StaffRole.TEACHER}
            )
            extra_teachers[code] = p

        sub_eng = Subject.objects.create(
            name="English Language", short_name="ENG", code="ENG", category=Subject.Category.CORE, department=self.dept_langs, default_weekly_slots=4
        )
        sub_sci = Subject.objects.create(
            name="Integrated Science", short_name="INT. SCI", code="ISCI", category=Subject.Category.CORE, department=self.dept_maths, default_weekly_slots=4
        )
        sub_soc = Subject.objects.create(
            name="Social Studies", short_name="SOC", code="SOC", category=Subject.Category.CORE, department=self.dept_langs, default_weekly_slots=4
        )
        sub_pe = Subject.objects.create(
            name="Physical Education", short_name="PE", code="PE", category=Subject.Category.CORE, department=self.dept_maths, default_weekly_slots=2
        )
        sub_emaths = Subject.objects.create(
            name="Elective Mathematics", short_name="E-MATHS", code="EMATH", category=Subject.Category.ELECTIVE, department=self.dept_maths, default_weekly_slots=4
        )
        sub_gen_ag = Subject.objects.create(
            name="General Agriculture", short_name="GEN. AG", code="GAG", category=Subject.Category.ELECTIVE, department=self.dept_maths, default_weekly_slots=4
        )
        sub_animal = Subject.objects.create(
            name="Animal Husbandry", short_name="ANIMAL H.", code="ANIM", category=Subject.Category.ELECTIVE, department=self.dept_maths, default_weekly_slots=4
        )
        sub_chem = Subject.objects.create(
            name="Chemistry", short_name="CHEM", code="CHEM", category=Subject.Category.ELECTIVE, department=self.dept_maths, default_weekly_slots=4
        )
        sub_econ = Subject.objects.create(
            name="Economics", short_name="ECONS", code="ECON", category=Subject.Category.ELECTIVE, department=self.dept_langs, default_weekly_slots=4
        )
        sub_gov = Subject.objects.create(
            name="Government", short_name="GOVT", code="GOV", category=Subject.Category.ELECTIVE, department=self.dept_langs, default_weekly_slots=4
        )
        sub_crs = Subject.objects.create(
            name="Christian Religious Studies", short_name="CRS", code="CRS", category=Subject.Category.ELECTIVE, department=self.dept_langs, default_weekly_slots=3
        )
        sub_bman = Subject.objects.create(
            name="Business Management", short_name="B. MGT", code="BMGT", category=Subject.Category.ELECTIVE, department=self.dept_langs, default_weekly_slots=4
        )
        sub_acc = Subject.objects.create(
            name="Financial Accounting", short_name="F. ACC", code="FACC", category=Subject.Category.ELECTIVE, department=self.dept_langs, default_weekly_slots=4
        )

        # Assign full 36-period curriculum to 2AS (4*8 + 2 + 2 = 36 periods)
        for sub, tr in [
            (self.sub_cmaths, self.teacher1_profile),
            (sub_eng, extra_teachers["eng"]),
            (sub_sci, extra_teachers["sci"]),
            (sub_soc, extra_teachers["soc"]),
            (sub_pe, extra_teachers["pe"]),
            (self.sub_ict, self.teacher2_profile),
            (sub_emaths, extra_teachers["e1"]),
            (sub_gen_ag, extra_teachers["e2"]),
            (sub_animal, extra_teachers["e3"]),
            (sub_chem, extra_teachers["e4"]),
        ]:
            assign_teacher_to_subject_class(self.academic_year, tr, sub, cg_2as)

        # Assign full 35-period curriculum to 2A1 with Parallel Electives (FRENCH / HIST = 4 slots) + CRS (3 slots)
        pg_2a1 = ParallelSubjectGroup.objects.create(
            academic_year=self.academic_year,
            class_group=cg_2a1,
            name="French / History Option",
        )
        pg_2a1.subjects.set([self.sub_french, self.sub_history])
        for sub, tr in [
            (self.sub_cmaths, extra_teachers["e1"]),
            (sub_eng, extra_teachers["eng"]),
            (sub_sci, extra_teachers["sci"]),
            (sub_soc, extra_teachers["soc"]),
            (sub_pe, extra_teachers["pe"]),
            (self.sub_ict, self.teacher2_profile),
            (sub_econ, extra_teachers["e5"]),
            (sub_gov, extra_teachers["e6"]),
            (sub_crs, self.teacher3_profile),
            (self.sub_french, self.teacher3_profile),
            (self.sub_history, self.teacher2_profile),
        ]:
            assign_teacher_to_subject_class(self.academic_year, tr, sub, cg_2a1)

        # Assign full 36-period curriculum to 3B and 3A3 with Joint ICT (`3B/3A3` taught together by tr_patrick)
        assign_teacher_to_subject_class(
            self.academic_year, self.teacher1_profile, self.sub_ict, cg_3b, joint_group="ICT-3B-3A3"
        )
        assign_teacher_to_subject_class(
            self.academic_year, self.teacher1_profile, self.sub_ict, cg_3a3, joint_group="ICT-3B-3A3"
        )
        for sub, tr in [
            (self.sub_cmaths, self.teacher1_profile),
            (sub_eng, extra_teachers["eng"]),
            (sub_sci, extra_teachers["sci"]),
            (sub_soc, extra_teachers["soc"]),
            (sub_pe, extra_teachers["pe"]),
            (sub_bman, extra_teachers["e2"]),
            (sub_acc, extra_teachers["e3"]),
            (sub_econ, extra_teachers["e5"]),
            (sub_emaths, extra_teachers["e1"]),
        ]:
            assign_teacher_to_subject_class(self.academic_year, tr, sub, cg_3b)

        for sub, tr in [
            (self.sub_cmaths, extra_teachers["e4"]),
            (sub_eng, self.teacher3_profile),
            (sub_sci, extra_teachers["e2"]),
            (sub_soc, extra_teachers["e6"]),
            (sub_pe, extra_teachers["pe"]),
            (sub_econ, extra_teachers["e5"]),
            (sub_gov, extra_teachers["e6"]),
            (sub_crs, self.teacher3_profile),
            (self.sub_history, self.teacher2_profile),
        ]:
            assign_teacher_to_subject_class(self.academic_year, tr, sub, cg_3a3)

        # Competing Advisory Teacher Preferences:
        submit_teacher_slot_preferences(
            self.academic_year,
            self.teacher1_profile,
            preferred_days=["Mon", "Tue", "Thu"],
            preferred_timeslots=[slot_by_label["1ST"], slot_by_label["2ND"], slot_by_label["3RD"], slot_by_label["4TH"]],
        )
        submit_teacher_slot_preferences(
            self.academic_year,
            self.teacher2_profile,
            preferred_days=["Mon", "Wed", "Fri"],
        )
        submit_teacher_slot_preferences(
            self.academic_year,
            extra_teachers["eng"],
            preferred_days=["Mon", "Tue"],  # Only 2 days preferred, but teaches 12 slots across 3 classes -> must override some!
        )

        generator = GeneticTimetableGeneratorV2(
            academic_year=self.academic_year,
            population_size=16,
            generations=30,
            random_seed=77,
        )
        result = generator.generate(triggered_by=self.academic_head_user)

        self.assertTrue(result["success"], f"Unexpected conflicts: {result['conflicts']}")
        self.assertEqual(result["stats"]["remaining_conflicts"], 0)
        self.assertEqual(result["stats"]["high_severity_issues"], 0)


class TimetableAndTeachingViewsTests(TestCase):
    def setUp(self):
        self.academic_year = AcademicYear.objects.create(
            name="2026/2027",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 7, 31),
            is_current=True,
        )
        self.term = AcademicTerm.objects.create(
            academic_year=self.academic_year,
            term=AcademicTerm.TermChoice.SEM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=date(2026, 9, 1),
            end_date=date(2026, 12, 18),
            is_current=True,
        )
        self.programme = Programme.objects.create(name="Agriculture", code="AS")
        self.cg_2as = ClassGroup.objects.create(name="2AS", programme=self.programme)
        self.house = House.objects.create(name="Guggisberg House")
        self.guardian = Guardian.objects.create(
            full_name="Mrs. Mensah",
            phone_number="+233240000101",
        )
        self.student = Student.objects.create(
            admission_no="SHS-VIEW-001",
            index_number="2026000001",
            full_name="Kofi Boateng",
            gender=Student.Gender.MALE,
            programme=self.programme,
            class_group=self.cg_2as,
            house=self.house,
            residency=Student.ResidencyStatus.DAY,
            guardian=self.guardian,
        )

        self.acad_head_user = User.objects.create_user(
            username="view_acad_head",
            password="password123",
            first_name="Akua",
            last_name="Mensah",
            is_staff=True,
        )
        self.acad_head_profile, _ = UserProfile.objects.update_or_create(
            user=self.acad_head_user,
            defaults={"role": StaffRole.ACADEMIC_HEAD},
        )

        self.hod_user = User.objects.create_user(
            username="view_hod",
            password="password123",
            first_name="Yaw",
            last_name="Owusu",
            is_staff=True,
        )
        self.hod_profile, _ = UserProfile.objects.update_or_create(
            user=self.hod_user,
            defaults={"role": StaffRole.HOD},
        )

        self.teacher_user = User.objects.create_user(
            username="view_teacher",
            password="password123",
            first_name="Esi",
            last_name="Tetteh",
            is_staff=True,
        )
        self.teacher_profile, _ = UserProfile.objects.update_or_create(
            user=self.teacher_user,
            defaults={"role": StaffRole.TEACHER},
        )

        self.dept = Department.objects.create(
            name="Mathematics",
            code="MATH",
            head=self.hod_profile,
        )
        self.subject = Subject.objects.create(
            name="Core Mathematics",
            short_name="C-MATHS",
            code="CMATH",
            category=Subject.Category.CORE,
            department=self.dept,
            default_weekly_slots=4,
        )

    def _assert_clean_html(self, response, expected_status=200):
        self.assertEqual(response.status_code, expected_status)
        body = response.content.decode("utf-8")
        self.assertNotIn("{{", body, "Unrendered Django variable tag found in template output.")
        self.assertNotIn("{%", body, "Unrendered Django block tag found in template output.")
        return body

    def test_form_master_dashboard_tabs_and_conduct_dialog(self):
        additional_students = []
        for index in range(2, 12):
            additional_students.append(
                Student.objects.create(
                    admission_no=f"SHS-PAGE-{index:03d}",
                    index_number=f"2026000{index:03d}",
                    full_name=f"Pagination Student {index:02d}",
                    gender=Student.Gender.MALE,
                    programme=self.programme,
                    class_group=self.cg_2as,
                    house=self.house,
                    residency=Student.ResidencyStatus.DAY,
                    guardian=self.guardian,
                )
            )
        assign_or_reassign_form_master(
            academic_year=self.academic_year,
            class_group=self.cg_2as,
            teacher=self.teacher_profile,
            actor=self.acad_head_user,
        )
        self.client.force_login(self.teacher_user)
        switch_response = self.client.post(
            reverse("core:switch_workspace"),
            {"workspace": "form_master"},
        )
        self.assertRedirects(switch_response, reverse("core:form_master_dashboard"))

        body = self._assert_clean_html(
            self.client.get(reverse("core:form_master_dashboard"))
        )
        self.assertIn('role="tablist"', body)
        self.assertIn('id="form-master-tab-attendance"', body)
        self.assertIn('id="form-master-panel-attendance"', body)
        self.assertIn('x-show="activeTab === \'attendance\'"', body)
        self.assertIn('id="form-master-tab-students"', body)
        self.assertIn('id="form-master-panel-students"', body)
        self.assertIn('x-show="activeTab === \'students\'"', body)
        self.assertIn('data-modal-open="form-master-conduct-dialog"', body)
        self.assertIn('id="form-master-conduct-dialog"', body)
        self.assertIn('aria-labelledby="form-master-conduct-title"', body)
        self.assertIn('id="form-master-student-search"', body)
        self.assertIn("tablePagination(11)", body)
        self.assertIn('aria-label="Table pagination"', body)
        self.assertIn("max-h-56 w-full overflow-y-auto", body)
        self.assertIn('style="max-height: 14rem"', body)
        self.assertIn(
            f'role="radiogroup" aria-label="Attendance status for {self.student.full_name}"',
            body,
        )
        self.assertNotIn(f'<select name="status_{self.student.pk}"', body)
        for status in ("Present", "Absent", "Late", "Excused", "OnExeat", "Infirmary"):
            self.assertIn(f'name="status_{self.student.pk}" value="{status}"', body)
        self.assertIn("No active exception", body)
        for index, student in enumerate([self.student, *additional_students]):
            self.assertIn(f'data-table-pagination-index="{index}"', body)
            self.assertIn(f'name="status_{student.pk}"', body)

        attendance_body = self._assert_clean_html(
            self.client.post(
                reverse("core:form_master_dashboard"),
                {
                    "action": "save_class_attendance",
                    "class_group": str(self.cg_2as.pk),
                    "attendance_date": timezone.localdate().isoformat(),
                    f"status_{self.student.pk}": ClassAttendanceRecord.Status.PRESENT,
                },
                follow=True,
            )
        )
        self.assertIn("Daily class attendance saved", attendance_body)

    def test_student_report_card_counts_class_attendance(self):
        for offset, status in enumerate(
            (
                ClassAttendanceRecord.Status.PRESENT,
                ClassAttendanceRecord.Status.LATE,
                ClassAttendanceRecord.Status.ABSENT,
            )
        ):
            register = ClassAttendance.objects.create(
                academic_year=self.academic_year,
                academic_term=self.term,
                class_group=self.cg_2as,
                date=date(2026, 10, 5) + timedelta(days=offset),
            )
            ClassAttendanceRecord.objects.create(
                attendance=register, student=self.student, status=status
            )
        self.client.force_login(self.acad_head_user)
        url = reverse("core:student_report_card", args=[self.student.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["report_card"]["attendance_present"], 2)
        self.assertEqual(response.context["report_card"]["attendance_total"], 3)
        pdf = self.client.get(url, {"format": "pdf"})
        self.assertEqual(pdf["Content-Type"], "application/pdf")

    def test_the_gradebook_no_longer_calls_term_results_wassce(self):
        self.client.force_login(self.acad_head_user)
        body = self._assert_clean_html(
            self.client.get(
                reverse(
                    "core:subject_assessment", args=[self.cg_2as.pk, self.subject.pk]
                )
            )
        )
        self.assertNotIn("WASSCE", body)
        self.assertIn("Computed Results", body)

    def test_academic_head_cannot_access_hod_operations_but_can_review_summary(self):
        self.client.force_login(self.acad_head_user)
        hod_url = reverse("core:hod_dashboard")

        denied_get = self.client.get(hod_url)
        self.assertEqual(denied_get.status_code, 302)
        self.assertEqual(denied_get["Location"], reverse("core:dashboard"))

        denied_post = self.client.post(hod_url, {"action": "assign_teacher"})
        self.assertEqual(denied_post.status_code, 302)
        self.assertEqual(denied_post["Location"], reverse("core:dashboard"))
        self.assertFalse(
            TeacherClassification.objects.filter(
                academic_year=self.academic_year,
                class_group=self.cg_2as,
                subject=self.subject,
            ).exists()
        )

        summary_body = self._assert_clean_html(
            self.client.get(reverse("core:academic_head_dashboard"))
        )
        self.assertIn("HOD Work Summary by Department", summary_body)
        self.assertIn("Read-only report of subject coverage", summary_body)
        self.assertIn("Yaw Owusu", summary_body)
        self.assertNotIn(hod_url, summary_body)

        self.client.force_login(self.hod_user)
        hod_response = self.client.get(hod_url)
        self._assert_clean_html(hod_response)

    @override_settings(BACKGROUND_JOBS_ENABLED=True, CELERY_TASK_ALWAYS_EAGER=True)
    def test_academic_head_and_timetable_studio_ui_workflow(self):
        # Plain teacher cannot access Academic Head or Timetable Studio
        self.client.force_login(self.teacher_user)
        resp_denied_tt = self.client.get(reverse("core:timetable_dashboard"))
        self.assertEqual(resp_denied_tt.status_code, 302)
        resp_denied_ah = self.client.get(reverse("core:academic_head_dashboard"))
        self.assertEqual(resp_denied_ah.status_code, 302)

        # Academic Head lands on academic_head_dashboard from core:dashboard
        self.client.force_login(self.acad_head_user)
        home_resp = self.client.get(reverse("core:dashboard"))
        self.assertRedirects(home_resp, reverse("core:academic_head_dashboard"))

        ah_resp = self.client.get(reverse("core:academic_head_dashboard"))
        self._assert_clean_html(ah_resp)

        # Assign Form Master yearly via UI POST
        fm_post = self.client.post(
            reverse("core:academic_head_dashboard"),
            {
                "action": "assign_form_master",
                "class_group": str(self.cg_2as.pk),
                "teacher": str(self.teacher_profile.pk),
                "notes": "2AS Oversight",
            },
            follow=True,
        )
        self._assert_clean_html(fm_post)
        self.cg_2as.refresh_from_db()
        self.assertEqual(self.cg_2as.form_master, self.teacher_profile)

        # Open Curriculum Setup & generate 2 divisions for Business (`2B1`, `2B2`)
        prog_bus = Programme.objects.create(name="Business", code="B")
        curr_get = self.client.get(reverse("core:timetable_curriculum"))
        self._assert_clean_html(curr_get)
        curr_post = self.client.post(
            reverse("core:timetable_curriculum"),
            {
                "action": "bulk_generate_classes",
                "programme": str(prog_bus.pk),
                "form_levels": ["2"],
                "divisions_count": "2",
            },
            follow=True,
        )
        self._assert_clean_html(curr_post)
        self.assertTrue(ClassGroup.objects.filter(name="2B1").exists())
        self.assertTrue(ClassGroup.objects.filter(name="2B2").exists())

        # Open Bell Settings & configure 3:00 PM (15:00) vs 4:00 PM (16:00)
        settings_get = self.client.get(reverse("core:timetable_settings"))
        self._assert_clean_html(settings_get)
        settings_post = self.client.post(
            reverse("core:timetable_settings"),
            {
                "action": "save_timetable_settings",
                "lessons_start_time": "07:00",
                "lessons_end_time": "16:00",
                "period_duration_minutes": "60",
                "breakfast_label": "BREAK FAST",
                "breakfast_start": "09:00",
                "breakfast_end": "09:30",
                "lunch_label": "LUNCH",
                "lunch_start": "12:30",
                "lunch_end": "13:00",
                "include_bookends": "1",
                "morning_prep_start": "06:00",
                "closing_duration_minutes": "60",
                "preference_window_open": "1",
                "title": "Provisional Teaching Timetable",
                "signatory_label": "Timetable Committee",
            },
            follow=True,
        )
        self._assert_clean_html(settings_post)
        tt = TimeTable.objects.get(academic_year=self.academic_year)
        self.assertEqual(tt.timeslots.filter(type=TimeSlot.SlotType.LESSON).count(), 8)

        # Assign teacher via HOD dashboard and generate timetable via UI
        self.client.force_login(self.hod_user)
        hod_home = self.client.get(reverse("core:dashboard"))
        self.assertRedirects(hod_home, reverse("core:hod_dashboard"))
        hod_get = self.client.get(reverse("core:hod_dashboard"))
        self._assert_clean_html(hod_get)
        hod_post = self.client.post(
            reverse("core:hod_dashboard"),
            {
                "action": "assign_teacher",
                "subject": str(self.subject.pk),
                "class_group": str(self.cg_2as.pk),
                "teacher": str(self.teacher_profile.pk),
                "notify_now": "1",
            },
            follow=True,
        )
        self._assert_clean_html(hod_post)

        self.client.force_login(self.acad_head_user)
        tt_dash = self.client.get(reverse("core:timetable_dashboard"))
        self._assert_clean_html(tt_dash)
        gen_post = self.client.post(
            reverse("core:timetable_generate"),
            follow=True,
        )
        body = self._assert_clean_html(gen_post)
        self.assertIn("2AS", body)

        # Render Class, Teacher, and Print Sheets
        self._assert_clean_html(
            self.client.get(reverse("core:classroom_timetable", args=[self.cg_2as.pk]))
        )
        self._assert_clean_html(
            self.client.get(reverse("core:teacher_timetable", args=[self.teacher_profile.pk]))
        )
        print_class = self._assert_clean_html(
            self.client.get(reverse("core:print_classroom_timetable", args=[self.cg_2as.pk]))
        )
        self.assertIn("C-MATHS", print_class)
        self._assert_clean_html(
            self.client.get(reverse("core:print_teacher_timetable", args=[self.teacher_profile.pk]))
        )
        self._assert_clean_html(
            self.client.get(reverse("core:print_all_timetables"))
        )

    def test_teacher_preferences_attendance_assessment_and_form_master_views(self):
        timetable = TimeTable.objects.create(
            academic_year=self.academic_year,
            preference_window_open=True,
        )
        slots = initialize_standard_bell_schedule(timetable, include_bookends=True)
        morning_slot = next(s for s in slots if s.label == "1ST")

        assign_teacher_to_subject_class(
            academic_year=self.academic_year,
            teacher=self.teacher_profile,
            subject=self.subject,
            class_group=self.cg_2as,
            assigned_by=self.hod_user,
            notify=True,
        )
        assign_or_reassign_form_master(
            academic_year=self.academic_year,
            class_group=self.cg_2as,
            teacher=self.teacher_profile,
            actor=self.acad_head_user,
        )

        self.client.force_login(self.teacher_user)

        # 1. Teacher dashboard & Teaching Hub (multi-role teacher with teaching first lands on Teaching Hub)
        teacher_dash = self.client.get(reverse("core:dashboard"))
        self.assertRedirects(teacher_dash, reverse("core:teaching_hub"))
        hub_body = self._assert_clean_html(self.client.get(reverse("core:teaching_hub")))
        self.assertIn("2AS", hub_body)
        self.assertIn("Core Mathematics", hub_body)

        # 2. Submit Advisory Slot Preferences
        pref_get = self._assert_clean_html(self.client.get(reverse("core:teacher_preferences")))
        self.assertIn("Advisory Decision Notice", pref_get)
        pref_post = self.client.post(
            reverse("core:teacher_preferences"),
            {
                "preferred_days": ["Mon", "Thu"],
                "preferred_timeslots": [str(morning_slot.pk)],
                "notes": "Morning preference",
            },
            follow=True,
        )
        self._assert_clean_html(pref_post)
        self.assertEqual(
            TeacherPreference.objects.get(
                academic_year=self.academic_year, teacher=self.teacher_profile
            ).preferred_days,
            ["Mon", "Thu"],
        )

        # 3. Record Lesson Attendance via UI POST
        att_url = reverse("core:lesson_attendance", args=[self.cg_2as.pk, self.subject.pk])
        self._assert_clean_html(self.client.get(att_url))
        att_post = self.client.post(
            att_url,
            {
                "attendance_date": "2026-10-12",
                "topic_taught": "Indices & Logarithms",
                f"status_{self.student.pk}": LessonAttendanceRecord.Status.PRESENT,
            },
            follow=True,
        )
        att_body = self._assert_clean_html(att_post)
        self.assertIn("Indices &amp; Logarithms", att_body)

        # 4. Add SBA ClassWork & Save Marks via UI POST
        assess_url = reverse("core:subject_assessment", args=[self.cg_2as.pk, self.subject.pk])
        self._assert_clean_html(self.client.get(assess_url))
        self.client.post(
            assess_url,
            {
                "action": "add_classwork",
                "title": "Mid-Term Test",
                "max_score": "20.00",
                "date_conducted": "2026-10-15",
            },
            follow=True,
        )
        cw = ClassWork.objects.get(assessment__class_group=self.cg_2as, title="Mid-Term Test")
        marks_post = self.client.post(
            assess_url,
            {
                "action": "save_marks",
                f"cw_{cw.pk}_{self.student.pk}": "18.00",
                f"exam_{self.student.pk}": "80.00",
            },
            follow=True,
        )
        marks_body = self._assert_clean_html(marks_post)
        self.assertIn("83.00%", marks_body)
        self.assertIn("A1", marks_body)

        # 5. Form Master Class Affairs View
        switch_response = self.client.post(
            reverse("core:switch_workspace"),
            {"workspace": "form_master"},
        )
        self.assertRedirects(switch_response, reverse("core:form_master_dashboard"))
        fm_url = reverse("core:form_master_detail", args=[self.cg_2as.pk])
        fm_body = self._assert_clean_html(self.client.get(fm_url))
        self.assertIn("Kofi Boateng", fm_body)
        self.assertIn("83.00%", fm_body)

    def test_phase2_ui_edge_cases_and_bug_regressions(self):
        # Create second class and second year for multi-class clash + year-scoping checks
        cg_3as = ClassGroup.objects.create(name="3AS", programme=self.programme)
        prior_year = AcademicYear.objects.create(
            name="2025/2026",
            start_date=date(2025, 9, 1),
            end_date=date(2026, 7, 31),
            is_current=False,
        )

        # 1. Academic Head: Subject flags, Allocation update_or_create, Custom Breaks, Reserved update, Slot HTMX
        self.client.force_login(self.acad_head_user)

        subj_post = self.client.post(
            reverse("core:timetable_curriculum"),
            {
                "action": "create_subject",
                "name": "Elective Chemistry",
                "short_name": "CHEM",
                "code": "ECHEM",
                "category": Subject.Category.ELECTIVE,
                "department": str(self.dept.pk),
                "default_weekly_slots": "4",
                "split_strategy": Subject.SplitStrategy.AUTO,
                "is_double_period_preferred": "1",
                "is_examinable": "1",
            },
            follow=True,
        )
        self._assert_clean_html(subj_post)
        chem = Subject.objects.get(code="ECHEM")
        self.assertTrue(chem.is_double_period_preferred)
        self.assertTrue(chem.is_examinable)

        # Save allocation twice for the same (academic_year, subject, form) -> should update cleanly
        for slots_count in ("3", "5"):
            alloc_post = self.client.post(
                reverse("core:timetable_curriculum"),
                {
                    "action": "save_allocation",
                    "academic_year": str(self.academic_year.pk),
                    "subject": str(chem.pk),
                    "form": ClassYear.SHS_2,
                    "required_slots": slots_count,
                },
                follow=True,
            )
            alloc_body = self._assert_clean_html(alloc_post)
            self.assertIn("Saved SHS 2 weekly periods", alloc_body)
        self.assertEqual(
            SubjectAllocation.objects.get(
                academic_year=self.academic_year,
                subject=chem,
                form=ClassYear.SHS_2,
            ).required_slots,
            5,
        )

        # Custom break labels persist cleanly on GET and ReservedPeriod update succeeds twice
        settings_post = self.client.post(
            reverse("core:timetable_settings"),
            {
                "action": "save_timetable_settings",
                "lessons_start_time": "07:00",
                "lessons_end_time": "15:00",
                "period_duration_minutes": "60",
                "breakfast_label": "MORNING RECESS",
                "breakfast_start": "09:00",
                "breakfast_end": "09:30",
                "lunch_label": "MIDDAY REST",
                "lunch_start": "12:30",
                "lunch_end": "13:00",
                "title": "Provisional Teaching Timetable",
                "signatory_label": "Timetable Committee",
            },
            follow=True,
        )
        settings_body = self._assert_clean_html(settings_post)
        self.assertIn("MORNING RECESS", settings_body)
        self.assertIn("MIDDAY REST", settings_body)

        tt = TimeTable.objects.get(academic_year=self.academic_year)
        first_lesson_slot = tt.timeslots.filter(type=TimeSlot.SlotType.LESSON).order_by("order").first()
        first_period = Period.objects.filter(
            timetable=tt, day=Period.Day.MONDAY, timeslot=first_lesson_slot
        ).first()
        self.assertIsNotNone(first_period)

        for event_name, event_code in (("General Assembly", "ASM"), ("Staff Assembly", "S-ASM")):
            rp_post = self.client.post(
                reverse("core:timetable_settings"),
                {
                    "action": "add_reserved_period",
                    "name": event_name,
                    "short_code": event_code,
                    "day": Period.Day.MONDAY,
                    "timeslot": str(first_lesson_slot.pk),
                    "applies_to_level": ReservedPeriod.LevelScope.ALL,
                },
                follow=True,
            )
            self._assert_clean_html(rp_post)
        rp = ReservedPeriod.objects.get(
            timetable=tt,
            day=Period.Day.MONDAY,
            timeslot=first_lesson_slot,
            applies_to_level=ReservedPeriod.LevelScope.ALL,
        )
        self.assertEqual(rp.name, "Staff Assembly")

        # Classroom timetable GET renders non-empty Period UUID options; HTMX assigns & surfaces clash feedback
        class_get = self._assert_clean_html(
            self.client.get(reverse("core:classroom_timetable", args=[self.cg_2as.pk]))
        )
        self.assertIn(f'value="{first_period.pk}"', class_get)

        second_period = (
            Period.objects.filter(timetable=tt, timeslot__type=TimeSlot.SlotType.LESSON)
            .exclude(pk=first_period.pk)
            .first()
        )
        htmx_ok = self.client.post(
            reverse("core:timetable_update_slot", args=[self.cg_2as.pk]),
            {
                "period_id": str(second_period.pk),
                "subject_id": str(self.subject.pk),
                "teacher_id": str(self.teacher_profile.pk),
            },
            HTTP_HX_REQUEST="true",
        )
        htmx_ok_body = self._assert_clean_html(htmx_ok)
        self.assertNotIn("Assigned C-MATHS to 2AS", htmx_ok_body)
        ok_trigger = json.loads(htmx_ok["HX-Trigger"])
        self.assertEqual(ok_trigger["showToast"]["level"], "success")
        self.assertIn("Assigned C-MATHS to 2AS", ok_trigger["showToast"]["message"])

        htmx_clash = self.client.post(
            reverse("core:timetable_update_slot", args=[cg_3as.pk]),
            {
                "period_id": str(second_period.pk),
                "subject_id": str(chem.pk),
                "teacher_id": str(self.teacher_profile.pk),
            },
            HTTP_HX_REQUEST="true",
        )
        htmx_clash_body = self._assert_clean_html(htmx_clash)
        self.assertNotIn("Teacher clash:", htmx_clash_body)
        clash_trigger = json.loads(htmx_clash["HX-Trigger"])
        self.assertEqual(clash_trigger["showToast"]["level"], "error")
        self.assertIn("Teacher clash:", clash_trigger["showToast"]["message"])
        self.assertIn("2AS", clash_trigger["showToast"]["message"])

        # Resolution log in summary_json renders on Timetable Studio dashboard
        TimetableGenerationReport.objects.create(
            academic_year=self.academic_year,
            timetable=tt,
            status=TimetableGenerationReport.Status.SUCCESS,
            fitness_score=9950.0,
            summary_json={
                "resolution_log": [
                    {
                        "action": "advisory_preference_override",
                        "block": "2AS C-MATHS (2p)",
                        "teacher": "Esi Tetteh",
                        "reason": "Preferred slot occupied by another class.",
                    }
                ]
            },
        )
        dash_body = self._assert_clean_html(self.client.get(reverse("core:timetable_dashboard")))
        self.assertIn("advisory_preference_override", dash_body)
        self.assertIn("2AS C-MATHS (2p)", dash_body)

        # 2. Year-scoped TeacherClassification check: prior-year assignment cannot access current year views
        prior_only_user = User.objects.create_user(
            username="prior_year_teacher",
            password="password123",
            first_name="Kwame",
            last_name="Boadu",
            is_staff=True,
        )
        prior_only_profile, _ = UserProfile.objects.update_or_create(
            user=prior_only_user,
            defaults={"role": StaffRole.TEACHER},
        )
        TeacherClassification.objects.create(
            academic_year=prior_year,
            teacher=prior_only_profile,
            subject=self.subject,
            class_group=self.cg_2as,
        )
        self.client.force_login(prior_only_user)
        att_denied = self.client.get(
            reverse("core:lesson_attendance", args=[self.cg_2as.pk, self.subject.pk])
        )
        self.assertEqual(att_denied.status_code, 403)
        assess_denied = self.client.get(
            reverse("core:subject_assessment", args=[self.cg_2as.pk, self.subject.pk])
        )
        self.assertEqual(assess_denied.status_code, 403)

    def test_curriculum_modals_crud_and_timetable_hub_links(self):
        self.client.force_login(self.acad_head_user)
        arts = Programme.objects.create(name="General Arts", code="A")
        cg_1a10 = ClassGroup.objects.create(name="1A10", programme=arts)
        cg_1a2 = ClassGroup.objects.create(name="1A2", programme=arts)

        # 1. Timetable Dashboard links all timetable views, omits teaching links for non-teacher Academic Head, and uses natural class sort (`1A2` before `1A10`)
        dash_body = self._assert_clean_html(self.client.get(reverse("core:timetable_dashboard")))
        for route_name in (
            "core:timetable_curriculum",
            "core:timetable_settings",
            "core:hod_dashboard",
            "core:academic_head_dashboard",
            "core:print_all_timetables",
        ):
            self.assertIn(reverse(route_name), dash_body)
        self.assertNotIn(reverse("core:teacher_preferences"), dash_body)
        self.assertNotIn("Teaching &amp; Learning Hub", dash_body)
        self.assertLess(dash_body.index("1A2"), dash_body.index("1A10"))

        # 2. Curriculum Setup renders lists + all 7 <dialog> modals and edit/delete triggers
        curr_url = reverse("core:timetable_curriculum")
        curr_body = self._assert_clean_html(self.client.get(curr_url))
        for modal_id in (
            "modal-bulk-classes",
            "modal-classgroup",
            "modal-department",
            "modal-subject",
            "modal-allocation",
            "modal-parallel-group",
            "curriculum-delete-modal",
        ):
            self.assertIn(f'id="{modal_id}"', curr_body)
        self.assertIn('data-edit-curriculum="classgroup"', curr_body)
        self.assertIn('data-delete-curriculum="delete_class_group"', curr_body)
        self.assertIn('data-edit-curriculum="department"', curr_body)
        self.assertIn('data-edit-curriculum="subject"', curr_body)

        # 3. ClassGroup modal Create -> Edit -> Validation -> Guarded Delete
        # Creating with Form + Programme + Division builds `{form}{programme_code}{division}`
        create_cg_resp = self._assert_clean_html(
            self.client.post(
                curr_url,
                {
                    "action": "save_class_group",
                    "form_level": "1",
                    "programme": str(arts.pk),
                    "division": "3",
                },
                follow=True,
            )
        )
        self.assertIn("1A3", create_cg_resp)
        cg_1a3 = ClassGroup.objects.get(name="1A3")
        self.assertEqual(cg_1a3.form_level, 1)
        self.assertEqual(cg_1a3.division_number, 3)

        # Edit prefill check on curriculum setup page + updating to 2A4
        refreshed_curr = self._assert_clean_html(self.client.get(curr_url))
        self.assertIn('data-school_level="SHS" data-grade_number="1"', refreshed_curr)
        self.assertIn('data-stream="3"', refreshed_curr)
        self.client.post(
            curr_url,
            {
                "action": "save_class_group",
                "record_id": str(cg_1a3.pk),
                "form_level": "2",
                "programme": str(arts.pk),
                "division": "4",
            },
            follow=True,
        )
        cg_1a3.refresh_from_db()
        self.assertEqual(cg_1a3.name, "2A4")
        self.assertEqual(cg_1a3.form_level, 2)
        self.assertEqual(cg_1a3.division_number, 4)

        # Single-stream ClassGroup with blank division -> `{form}{programme_code}` (3AS)
        single_resp = self._assert_clean_html(
            self.client.post(
                curr_url,
                {
                    "action": "save_class_group",
                    "form_level": "3",
                    "programme": str(self.programme.pk),
                    "division": "",
                },
                follow=True,
            )
        )
        self.assertIn("3AS", single_resp)
        cg_3as_single = ClassGroup.objects.get(name="3AS")
        self.assertIsNone(cg_3as_single.division_number)

        # Validation rejects invalid division (0 / 35), duplicate name (2AS), and programme without code
        bad_div = self._assert_clean_html(
            self.client.post(
                curr_url,
                {
                    "action": "save_class_group",
                    "form_level": "1",
                    "programme": str(arts.pk),
                    "division": "0",
                },
                follow=True,
            )
        )
        self.assertIn("Division must be between 1 and 30", bad_div)
        self.assertFalse(ClassGroup.objects.filter(name="1A0").exists())

        dup_resp = self._assert_clean_html(
            self.client.post(
                curr_url,
                {
                    "action": "save_class_group",
                    "form_level": "2",
                    "programme": str(self.programme.pk),
                    "division": "",
                },
                follow=True,
            )
        )
        self.assertIn("already exists", dup_resp)

        no_code_prog = Programme.objects.create(name="Music", code="")
        no_code_resp = self._assert_clean_html(
            self.client.post(
                curr_url,
                {
                    "action": "save_class_group",
                    "form_level": "1",
                    "programme": str(no_code_prog.pk),
                    "division": "1",
                },
                follow=True,
            )
        )
        self.assertIn("has no short code configured", no_code_resp)
        self.assertFalse(ClassGroup.objects.filter(programme=no_code_prog).exists())

        # Deleting self.cg_2as must fail because Kofi Boateng is enrolled there
        blocked_cg = self.client.post(
            curr_url,
            {"action": "delete_class_group", "record_id": str(self.cg_2as.pk)},
            follow=True,
        )
        blocked_cg_body = self._assert_clean_html(blocked_cg)
        self.assertIn("Cannot delete class", blocked_cg_body)
        self.assertTrue(ClassGroup.objects.filter(pk=self.cg_2as.pk).exists())

        # Deleting empty class succeeds
        self.client.post(
            curr_url,
            {"action": "delete_class_group", "record_id": str(cg_1a3.pk)},
            follow=True,
        )
        self.assertFalse(ClassGroup.objects.filter(pk=cg_1a3.pk).exists())
        ClassGroup.objects.filter(pk=cg_3as_single.pk).delete()

        # 4. Department modal Create -> Edit -> Guarded Delete
        self.client.post(
            curr_url,
            {
                "action": "save_department",
                "name": "Science",
                "code": "SCI",
                "head": str(self.hod_profile.pk),
            },
            follow=True,
        )
        sci_dept = Department.objects.get(code="SCI")
        self.client.post(
            curr_url,
            {
                "action": "save_department",
                "record_id": str(sci_dept.pk),
                "name": "Natural Science",
                "code": "SCI",
                "head": str(self.hod_profile.pk),
            },
            follow=True,
        )
        sci_dept.refresh_from_db()
        self.assertEqual(sci_dept.name, "Natural Science")

        # Department with subjects (self.dept -> Core Mathematics) cannot be deleted
        blocked_dept = self.client.post(
            curr_url,
            {"action": "delete_department", "record_id": str(self.dept.pk)},
            follow=True,
        )
        self.assertIn("Cannot delete department", self._assert_clean_html(blocked_dept))
        self.assertTrue(Department.objects.filter(pk=self.dept.pk).exists())

        # Empty department deletes cleanly
        self.client.post(
            curr_url,
            {"action": "delete_department", "record_id": str(sci_dept.pk)},
            follow=True,
        )
        self.assertFalse(Department.objects.filter(pk=sci_dept.pk).exists())

        # 5. Subject modal Create -> Edit -> Delete
        self.client.post(
            curr_url,
            {
                "action": "save_subject",
                "name": "Elective Physics",
                "short_name": "PHY",
                "code": "EPHY",
                "category": Subject.Category.ELECTIVE,
                "department": str(self.dept.pk),
                "default_weekly_slots": "4",
                "split_strategy": Subject.SplitStrategy.AUTO,
                "is_double_period_preferred": "1",
                "is_examinable": "1",
            },
            follow=True,
        )
        phy = Subject.objects.get(code="EPHY")
        self.client.post(
            curr_url,
            {
                "action": "save_subject",
                "record_id": str(phy.pk),
                "name": "Applied Physics",
                "short_name": "APHY",
                "code": "EPHY",
                "category": Subject.Category.ELECTIVE,
                "department": str(self.dept.pk),
                "default_weekly_slots": "3",
                "split_strategy": Subject.SplitStrategy.TWO_ONE,
                "is_double_period_preferred": "1",
                "is_examinable": "1",
            },
            follow=True,
        )
        phy.refresh_from_db()
        self.assertEqual(phy.name, "Applied Physics")
        self.assertEqual(phy.default_weekly_slots, 3)

        # 6. Allocation modal Create -> Edit via record_id -> Delete
        self.client.post(
            curr_url,
            {
                "action": "save_allocation",
                "academic_year": str(self.academic_year.pk),
                "subject": str(phy.pk),
                "form": ClassYear.SHS_1,
                "required_slots": "3",
            },
            follow=True,
        )
        alloc = SubjectAllocation.objects.get(
            academic_year=self.academic_year,
            subject=phy,
            form=ClassYear.SHS_1,
        )
        self.client.post(
            curr_url,
            {
                "action": "save_allocation",
                "record_id": str(alloc.pk),
                "academic_year": str(self.academic_year.pk),
                "subject": str(phy.pk),
                "form": ClassYear.SHS_1,
                "required_slots": "4",
            },
            follow=True,
        )
        alloc.refresh_from_db()
        self.assertEqual(alloc.required_slots, 4)
        self.client.post(
            curr_url,
            {"action": "delete_allocation", "record_id": str(alloc.pk)},
            follow=True,
        )
        self.assertFalse(SubjectAllocation.objects.filter(pk=alloc.pk).exists())

        # 7. Parallel group modal Create -> Edit -> Delete, and delete empty Subject
        self.client.post(
            curr_url,
            {
                "action": "save_parallel_group",
                "academic_year": str(self.academic_year.pk),
                "class_group": str(cg_1a2.pk),
                "name": "Science Option",
                "subjects": [str(self.subject.pk), str(phy.pk)],
            },
            follow=True,
        )
        pg = ParallelSubjectGroup.objects.get(
            academic_year=self.academic_year, class_group=cg_1a2
        )
        self.client.post(
            curr_url,
            {
                "action": "save_parallel_group",
                "record_id": str(pg.pk),
                "academic_year": str(self.academic_year.pk),
                "class_group": str(cg_1a2.pk),
                "name": "Science Split A",
                "subjects": [str(self.subject.pk), str(phy.pk)],
            },
            follow=True,
        )
        pg.refresh_from_db()
        self.assertEqual(pg.name, "Science Split A")
        self.client.post(
            curr_url,
            {"action": "delete_parallel_group", "record_id": str(pg.pk)},
            follow=True,
        )
        self.assertFalse(ParallelSubjectGroup.objects.filter(pk=pg.pk).exists())

        self.client.post(
            curr_url,
            {"action": "delete_subject", "record_id": str(phy.pk)},
            follow=True,
        )
        self.assertFalse(Subject.objects.filter(pk=phy.pk).exists())

        # 8. Invalid modal submission surfaces validation errors via floating toasts
        invalid_resp = self._assert_clean_html(
            self.client.post(
                curr_url,
                {"action": "save_department", "name": "", "code": ""},
                follow=True,
            )
        )
        self.assertIn('id="toast-container"', invalid_resp)
        self.assertIn("Name: This field is required.", invalid_resp)
        # Keep cg_1a10 / cg_1a2 variables exercised
        self.assertIsNotNone(cg_1a10.pk)

    def test_save_and_rebuild_bell_schedule_preserves_reserved_events(self):
        tt = TimeTable.objects.create(academic_year=self.academic_year)
        slots = configure_yearly_bell_schedule(
            tt,
            lessons_start_time=time(7, 0),
            lessons_end_time=time(16, 0),
            period_duration_minutes=60,
            include_bookends=False,
        )
        by_label = {s.label: s for s in slots}
        slot_1st = by_label["1ST"]
        slot_7th = by_label["7TH"]
        slot_8th = by_label["8TH"]
        self.assertEqual(slot_1st.order, 1)

        rp_worship = ReservedPeriod.objects.create(
            timetable=tt,
            name="Worship",
            short_code="WORSHIP",
            day=Period.Day.MONDAY,
            timeslot=slot_1st,
            applies_to_level=ReservedPeriod.LevelScope.ALL,
        )
        rp_plc = ReservedPeriod.objects.create(
            timetable=tt,
            name="PLC Session",
            short_code="PLC",
            day=Period.Day.WEDNESDAY,
            timeslot=slot_7th,
            applies_to_level=ReservedPeriod.LevelScope.ALL,
        )
        rp_research = ReservedPeriod.objects.create(
            timetable=tt,
            name="Form 3 Research",
            short_code="RESEARCH",
            day=Period.Day.FRIDAY,
            timeslot=slot_8th,
            applies_to_level=ReservedPeriod.LevelScope.SHS3,
        )

        pref = TeacherPreference.objects.create(
            academic_year=self.academic_year,
            timetable=tt,
            teacher=self.teacher_profile,
        )
        pref.preferred_timeslots.add(slot_1st)
        tue_1st = Period.objects.get(
            timetable=tt, day=Period.Day.TUESDAY, timeslot=slot_1st
        )
        sched = Schedule.objects.create(
            timetable=tt,
            class_group=self.cg_2as,
            period=tue_1st,
            subject=self.subject,
            teacher=self.teacher_profile,
        )

        self.client.force_login(self.acad_head_user)
        settings_url = reverse("core:timetable_settings")

        # 1. Enable bookends + update break/governance/print metadata -> all reserved events survive
        resp1 = self._assert_clean_html(
            self.client.post(
                settings_url,
                {
                    "action": "save_timetable_settings",
                    "lessons_start_time": "07:00",
                    "lessons_end_time": "16:00",
                    "period_duration_minutes": "60",
                    "breakfast_label": "MORNING BREAK",
                    "breakfast_start": "09:00",
                    "breakfast_end": "09:30",
                    "lunch_label": "LUNCH BREAK",
                    "lunch_start": "12:30",
                    "lunch_end": "13:00",
                    "include_bookends": "1",
                    "morning_prep_start": "06:00",
                    "closing_duration_minutes": "60",
                    "preference_window_open": "1",
                    "title": "Updated Teaching Timetable",
                    "signatory_label": "Academic Committee",
                    "footer_note": "Term 1 Schedule",
                },
                follow=True,
            )
        )
        self.assertIn("WORSHIP", resp1)
        self.assertIn("PLC", resp1)
        self.assertIn("RESEARCH", resp1)

        self.assertEqual(ReservedPeriod.objects.filter(timetable=tt).count(), 3)
        rp_worship.refresh_from_db()
        rp_plc.refresh_from_db()
        rp_research.refresh_from_db()
        self.assertEqual(rp_worship.timeslot_id, slot_1st.pk)
        self.assertEqual(rp_plc.timeslot_id, slot_7th.pk)
        self.assertEqual(rp_research.timeslot_id, slot_8th.pk)

        slot_1st.refresh_from_db()
        self.assertEqual(slot_1st.order, 2)
        self.assertEqual(
            list(pref.preferred_timeslots.values_list("pk", flat=True)),
            [slot_1st.pk],
        )
        self.assertTrue(Schedule.objects.filter(pk=sched.pk).exists())

        # 2. Disable bookends + shift start/end times -> all 3 reserved events still survive
        self._assert_clean_html(
            self.client.post(
                settings_url,
                {
                    "action": "save_timetable_settings",
                    "lessons_start_time": "07:30",
                    "lessons_end_time": "16:30",
                    "period_duration_minutes": "60",
                    "breakfast_label": "MORNING BREAK",
                    "breakfast_start": "09:30",
                    "breakfast_end": "10:00",
                    "lunch_label": "LUNCH BREAK",
                    "lunch_start": "13:00",
                    "lunch_end": "13:30",
                    "title": "Updated Teaching Timetable",
                    "signatory_label": "Academic Committee",
                },
                follow=True,
            )
        )
        self.assertEqual(ReservedPeriod.objects.filter(timetable=tt).count(), 3)
        slot_1st.refresh_from_db()
        self.assertEqual(slot_1st.order, 1)
        self.assertEqual(slot_1st.start, time(7, 30))
        self.assertEqual(slot_1st.end, time(8, 30))

        # 3. Shorten closing time (16:30 -> 15:00, dropping 8TH) -> 1ST & 7TH survive, 8TH warns
        resp3 = self._assert_clean_html(
            self.client.post(
                settings_url,
                {
                    "action": "save_timetable_settings",
                    "lessons_start_time": "07:00",
                    "lessons_end_time": "15:00",
                    "period_duration_minutes": "60",
                    "breakfast_label": "BREAK FAST",
                    "breakfast_start": "09:00",
                    "breakfast_end": "09:30",
                    "lunch_label": "LUNCH",
                    "lunch_start": "12:30",
                    "lunch_end": "13:00",
                    "title": "Updated Teaching Timetable",
                    "signatory_label": "Academic Committee",
                },
                follow=True,
            )
        )
        remaining_ids = set(
            ReservedPeriod.objects.filter(timetable=tt).values_list("pk", flat=True)
        )
        self.assertEqual(remaining_ids, {rp_worship.pk, rp_plc.pk})
        self.assertIn(
            "Cleared 1 reserved event(s) on removed lesson slot(s): RESEARCH (Friday 8TH).",
            resp3,
        )

    def test_multi_role_workspace_switching_and_role_dashboards(self):
        from django.test import RequestFactory

        # 1. Create a Counsellor (non-teaching) and a Senior Housemaster (teaching-eligible + department)
        counsellor_user = User.objects.create_user(
            username="school_counsellor",
            password="password123",
            first_name="Abena",
            last_name="Serwaa",
            is_staff=True,
        )
        counsellor_profile, _ = UserProfile.objects.update_or_create(
            user=counsellor_user,
            defaults={"role": StaffRole.COUNSELLOR},
        )
        self.assertFalse(counsellor_profile.is_teaching_staff)
        self.assertNotIn(
            counsellor_profile, list(get_teaching_eligible_profiles_queryset())
        )

        self.client.force_login(counsellor_user)
        counsellor_dash = self._assert_clean_html(self.client.get(reverse("core:dashboard")))
        self.assertIn("School Counsellor Dashboard", counsellor_dash)

        admin_user = User.objects.create_superuser("multi_admin", "ma@school.com", "password123")
        rf = RequestFactory()
        staff_req = rf.post("/configuration/save/staff/")
        staff_req.user = admin_user
        senior_user = _save_staff_account(
            staff_req,
            {
                "username": "senior_hm_teacher",
                "first_name": "Kwabena",
                "last_name": "Osei",
                "email": "kosei@school.com",
                "phone_number": "+233240009988",
                "role": StaffRole.SENIOR_HOUSEMASTER,
                "is_teacher": True,
                "department": self.dept,
                "house": self.house,
                "roll_call_dormitories": [],
                "password": "MultiRoleTeacher!2026",
                "is_active": True,
            },
        )
        senior_profile = senior_user.profile
        senior_profile.refresh_from_db()
        self.assertEqual(senior_profile.department, self.dept)
        self.assertTrue(senior_profile.is_teaching_staff)
        self.assertIn(senior_profile, list(get_teaching_eligible_profiles_queryset()))

        # Appoint Senior Housemaster as Form Master and Subject Teacher (HOD appointment follows step 2)
        assign_or_reassign_form_master(
            academic_year=self.academic_year,
            class_group=self.cg_2as,
            teacher=senior_profile,
            actor=self.acad_head_user,
        )
        tt = TimeTable.objects.create(
            academic_year=self.academic_year,
            preference_window_open=True,
        )
        slots = initialize_standard_bell_schedule(tt, include_bookends=False)
        slot_1st = next(s for s in slots if s.label == "1ST")

        # 2. HOD allocates Senior Housemaster to teach Core Maths in 2AS via UI POST, logs teacher attendance & reminder
        self.client.force_login(self.hod_user)
        hod_alloc_resp = self._assert_clean_html(
            self.client.post(
                reverse("core:hod_dashboard"),
                {
                    "action": "assign_teacher",
                    "department": str(self.dept.pk),
                    "subject": str(self.subject.pk),
                    "class_group": str(self.cg_2as.pk),
                    "teacher": str(senior_profile.pk),
                    "notify_now": "1",
                },
                follow=True,
            )
        )
        self.assertIn("Kwabena Osei", hod_alloc_resp)

        today_iso = timezone.localdate().isoformat()
        hod_att_resp = self._assert_clean_html(
            self.client.post(
                reverse("core:hod_dashboard"),
                {
                    "action": "record_teacher_attendance",
                    "department": str(self.dept.pk),
                    "attendance_date": today_iso,
                    f"status_{senior_profile.pk}": TeacherAttendance.Status.PRESENT,
                    f"remarks_{senior_profile.pk}": "On time for 1st lesson",
                },
                follow=True,
            )
        )
        self.assertIn("Saved teacher attendance", hod_att_resp)
        self.assertTrue(
            TeacherAttendance.objects.filter(
                academic_year=self.academic_year,
                teacher=senior_profile,
                status=TeacherAttendance.Status.PRESENT,
            ).exists()
        )

        hod_rem_resp = self._assert_clean_html(
            self.client.post(
                reverse("core:hod_dashboard"),
                {
                    "action": "send_assessment_reminder",
                    "department": str(self.dept.pk),
                    "teacher": str(senior_profile.pk),
                    "subject": str(self.subject.pk),
                    "title": "Submit Term 1 SBA",
                    "due_date": today_iso,
                    "notes": "Upload classwork marks before Friday",
                },
                follow=True,
            )
        )
        self.assertIn("Submit Term 1 SBA", hod_rem_resp)
        self.assertTrue(
            StaffNotification.objects.filter(
                user=senior_user,
                kind=StaffNotification.Kind.ASSESSMENT_REMINDER,
            ).exists()
        )

        # 3. Appoint Senior Housemaster as HOD & verify all 4 hats + smooth workspace switching without logout
        self.dept.head = senior_profile
        self.dept.save(update_fields=["head", "updated_at"])
        self.assertEqual(
            [w["key"] for w in get_available_workspaces(senior_user)],
            ["boarding", "hod", "form_master", "teaching"],
        )
        self.client.force_login(senior_user)
        boarding_home = self._assert_clean_html(self.client.get(reverse("core:dashboard")))
        self.assertIn("Switch Active Workspace", boarding_home)
        self.assertNotIn('aria-label="Teaching Hub"', boarding_home)
        self.assertNotIn('aria-label="HOD Allocations"', boarding_home)
        self.assertNotIn('aria-label="Form Master"', boarding_home)

        for target_ws, expected_url, expected_marker in (
            ("hod", "core:hod_dashboard", "Department Allocations &amp; Teacher Oversight"),
            ("form_master", "core:form_master_dashboard", "Daily Class Attendance Register"),
            ("teaching", "core:teaching_hub", "My Assessment Reminders"),
            ("boarding", "core:dashboard", "Switch Active Workspace"),
        ):
            sw = self.client.post(
                reverse("core:switch_workspace"),
                {"workspace": target_ws},
                follow=True,
            )
            sw_body = self._assert_clean_html(sw)
            self.assertIn(expected_marker, sw_body)
            self.assertRedirects(sw, reverse(expected_url))
            for workspace, route_name in (
                ("teaching", "core:teaching_hub"),
                ("hod", "core:hod_dashboard"),
                ("form_master", "core:form_master_dashboard"),
            ):
                dashboard_link = (
                    f'href="{reverse(route_name)}" aria-label="Dashboard" '
                    'title="Dashboard"'
                )
                if target_ws == workspace:
                    self.assertIn(dashboard_link, sw_body)
                else:
                    self.assertNotIn(dashboard_link, sw_body)

        # Session remembers active workspace (`form_master`) when visiting core:dashboard
        self.client.post(reverse("core:switch_workspace"), {"workspace": "form_master"})
        dash_redirect = self.client.get(reverse("core:dashboard"))
        self.assertRedirects(dash_redirect, reverse("core:form_master_dashboard"))

        # Senior Housemaster can submit slot preferences on teaching_hub/preferences
        self.client.post(
            reverse("core:switch_workspace"),
            {"workspace": "teaching"},
        )
        pref_resp = self._assert_clean_html(
            self.client.post(
                reverse("core:teacher_preferences"),
                {
                    "preferred_days": ["Mon", "Wed"],
                    "preferred_timeslots": [str(slot_1st.pk)],
                    "notes": "Morning periods preferred",
                },
                follow=True,
            )
        )
        self.assertIn("advisory teaching slot preferences have been saved", pref_resp)

        # 4. Form Master daily class attendance (auto-flagging Sick Bay) & inline student conduct reporting
        self.client.post(
            reverse("core:switch_workspace"),
            {"workspace": "form_master"},
        )
        girls_dorm = Dormitory.objects.create(
            house=self.house,
            name="Girls Block A",
            gender=Dormitory.GenderBlock.FEMALE,
            capacity=60,
        )
        student2 = Student.objects.create(
            admission_no="SHS-VIEW-002",
            index_number="2026000002",
            full_name="Ama Adjei",
            gender=Student.Gender.FEMALE,
            programme=self.programme,
            class_group=self.cg_2as,
            house=self.house,
            dormitory=girls_dorm,
            residency=Student.ResidencyStatus.BOARDING,
            guardian=self.guardian,
        )
        SickBayVisit.objects.create(
            student=student2,
            checked_in_by=admin_user,
            notes="Fever observation",
        )
        minor_code = DisciplinaryCode.objects.create(
            name="Noise making in class",
            code="noise",
            severity=DisciplinaryCode.Severity.MINOR,
            default_action="Verbal warning",
            is_active=True,
        )

        fm_get = self._assert_clean_html(self.client.get(reverse("core:form_master_dashboard")))
        self.assertIn("In Sick Bay", fm_get)
        self.assertIn('id="form-master-student-search"', fm_get)
        self.assertIn('role="combobox"', fm_get)
        self.assertIn('role="listbox"', fm_get)
        self.assertIn(f'data-student-id="{self.student.pk}"', fm_get)

        fm_att = self._assert_clean_html(
            self.client.post(
                reverse("core:form_master_dashboard"),
                {
                    "action": "save_class_attendance",
                    "class_group": str(self.cg_2as.pk),
                    "attendance_date": today_iso,
                    f"status_{self.student.pk}": ClassAttendanceRecord.Status.PRESENT,
                    f"status_{student2.pk}": ClassAttendanceRecord.Status.INFIRMARY,
                    "notes": "Morning form check",
                },
                follow=True,
            )
        )
        self.assertIn("Daily class attendance saved", fm_att)
        self.assertEqual(
            ClassAttendanceRecord.objects.get(
                attendance__class_group=self.cg_2as,
                student=student2,
            ).status,
            ClassAttendanceRecord.Status.INFIRMARY,
        )

        self.assertTrue(can_submit_classroom_conduct(senior_user))
        fm_conduct = self._assert_clean_html(
            self.client.post(
                reverse("core:form_master_dashboard"),
                {
                    "action": "report_student_conduct",
                    "class_group": str(self.cg_2as.pk),
                    "attendance_date": today_iso,
                    "student": str(self.student.pk),
                    "code": str(minor_code.pk),
                    "description": "Disrupted prep study",
                    "immediate_action": "Counselled student",
                },
                follow=True,
            )
        )
        self.assertIn("Conduct report for Kofi Boateng", fm_conduct)
        self.assertTrue(
            TeacherIncidentReport.objects.filter(
                student=self.student,
                reported_by=senior_user,
            ).exists()
        )

        # 5. Teacher creates & toggles personal AssessmentReminder on teaching_hub
        self.client.post(
            reverse("core:switch_workspace"),
            {"workspace": "teaching"},
        )
        hub_add = self._assert_clean_html(
            self.client.post(
                reverse("core:teaching_hub"),
                {
                    "action": "add_reminder",
                    "title": "Mark Quiz 2 Scripts",
                    "due_date": today_iso,
                    "class_group": str(self.cg_2as.pk),
                    "subject": str(self.subject.pk),
                },
                follow=True,
            )
        )
        self.assertIn("Mark Quiz 2 Scripts", hub_add)
        rem = AssessmentReminder.objects.get(
            teacher=senior_profile, title="Mark Quiz 2 Scripts"
        )
        self._assert_clean_html(
            self.client.post(
                reverse("core:teaching_hub"),
                {"action": "toggle_reminder", "reminder_id": str(rem.pk)},
                follow=True,
            )
        )
        rem.refresh_from_db()
        self.assertTrue(rem.is_completed)

        # 6. Academic Head sees teacher attendance, student class/lesson rates, and conduct reports
        self.client.force_login(self.acad_head_user)
        ah_body = self._assert_clean_html(
            self.client.get(reverse("core:academic_head_dashboard"))
        )
        self.assertIn("School-Wide Teacher Attendance", ah_body)
        self.assertIn("Student Attendance &amp; Class Academic Health", ah_body)
        self.assertIn("Noise making in class", ah_body)

        ah_att_post = self._assert_clean_html(
            self.client.post(
                reverse("core:academic_head_dashboard"),
                {
                    "action": "record_teacher_attendance",
                    "attendance_date": today_iso,
                    f"status_{self.teacher_profile.pk}": TeacherAttendance.Status.LATE,
                    f"remarks_{self.teacher_profile.pk}": "Arrived 10 mins after bell",
                },
                follow=True,
            )
        )
        self.assertIn("Saved attendance", ah_att_post)
        self.assertTrue(
            TeacherAttendance.objects.filter(
                academic_year=self.academic_year,
                teacher=self.teacher_profile,
                status=TeacherAttendance.Status.LATE,
            ).exists()
        )

    def test_create_multi_role_teacher_and_seamless_workspace_switching(self):
        from core.permissions import (
            get_form_master_eligible_profiles_queryset,
            is_subject_teacher_user,
        )

        cfg_admin = User.objects.create_superuser(
            "multi_cfg_admin", "mca@school.com", "password123"
        )
        boys_dorm = Dormitory.objects.create(
            house=self.house,
            name="Boys Block B",
            gender=Dormitory.GenderBlock.MALE,
            capacity=60,
        )

        # 1. Admin opens Configuration Hub -> single `is_teacher` checkbox + official `role`, spaced flex gap layout
        self.client.force_login(cfg_admin)
        cfg_get = self._assert_clean_html(self.client.get(reverse("core:configuration")))
        self.assertIn('name="academic_duties_submitted"', cfg_get)
        self.assertIn('name="is_teacher"', cfg_get)
        self.assertNotIn('name="secondary_roles"', cfg_get)
        self.assertIn('name="headed_departments"', cfg_get)
        self.assertIn('name="form_master_classes"', cfg_get)
        self.assertIn("flex flex-col gap-5", cfg_get)

        # 2. All 6 dual-hat official positions can combine with Classroom Teacher (`is_teacher=True`) -> 2 workspaces each
        for idx, (official_role, official_ws, extra_fields, expected_title) in enumerate(
            (
                (
                    StaffRole.ACADEMIC_HEAD,
                    "academic_head",
                    {},
                    "Assistant Headmaster (Academics)",
                ),
                (StaffRole.SENIOR_HOUSEMASTER, "boarding", {"house": str(self.house.pk)}, "Boarding &amp; House"),
                (StaffRole.HOUSEMASTER, "boarding", {"house": str(self.house.pk), "roll_call_dormitories": [str(boys_dorm.pk)]}, "Boarding &amp; House"),
                (StaffRole.HOD, "hod", {"department": str(self.dept.pk), "headed_departments": [str(self.dept.pk)]}, "HOD Department"),
                (StaffRole.FORM_MASTER, "form_master", {"form_master_classes": [str(self.cg_2as.pk)]}, "Form Master"),
                (StaffRole.HOUSE_TUTOR, "boarding", {"house": str(self.house.pk), "roll_call_dormitories": [str(boys_dorm.pk)]}, "Boarding &amp; House"),
            ),
            start=1,
        ):
            uname = f"dual_{official_role.lower()}_{idx}"
            payload = {
                "username": uname,
                "first_name": "Kojo",
                "last_name": f"Dual{idx}",
                "email": f"{uname}@school.com",
                "phone_number": f"+2332400077{idx:02d}",
                "role": official_role,
                "is_teacher": "true",
                "department": str(self.dept.pk),
                "academic_duties_submitted": "1",
                "password": "MultiRoleTeacher!2026",
                "is_active": "true",
                **extra_fields,
            }
            resp = self._assert_clean_html(
                self.client.post(
                    reverse("core:configuration_entity_create", args=["staff"]),
                    payload,
                    follow=True,
                )
            )
            self.assertIn("Staff account saved.", resp)
            dual_user = User.objects.get(username=uname)
            dual_profile = dual_user.profile
            self.assertEqual(dual_profile.role, official_role)
            self.assertTrue(dual_profile.is_teacher)
            self.assertTrue(is_subject_teacher_user(dual_user))
            self.assertEqual(
                [w["key"] for w in get_available_workspaces(dual_user)],
                [official_ws, "teaching"],
            )

        # 3. Form Master created WITHOUT assigning classes upfront (optional!) -> Academic Head assigns later
        self.client.force_login(cfg_admin)
        fm_no_class_resp = self._assert_clean_html(
            self.client.post(
                reverse("core:configuration_entity_create", args=["staff"]),
                {
                    "username": "fm_later_only",
                    "first_name": "Esi",
                    "last_name": "FormOnly",
                    "email": "fm_later@school.com",
                    "role": StaffRole.FORM_MASTER,
                    "academic_duties_submitted": "1",
                    "password": "FmLaterOnly!2026",
                    "is_active": "true",
                },
                follow=True,
            )
        )
        self.assertIn("Staff account saved.", fm_no_class_resp)
        fm_user = User.objects.get(username="fm_later_only")
        fm_profile = fm_user.profile
        self.assertEqual(fm_profile.role, StaffRole.FORM_MASTER)
        self.assertFalse(fm_profile.is_teacher)
        self.assertIn(fm_profile, list(get_form_master_eligible_profiles_queryset()))
        self.assertNotIn(fm_profile, list(get_teaching_eligible_profiles_queryset()))
        self.assertEqual(
            [w["key"] for w in get_available_workspaces(fm_user)],
            ["form_master"],
        )

        # Form Master lands cleanly on empty Form Master workspace before class assignment
        self.client.force_login(fm_user)
        fm_home = self.client.get(reverse("core:dashboard"))
        self.assertRedirects(fm_home, reverse("core:form_master_dashboard"))
        fm_empty = self._assert_clean_html(self.client.get(reverse("core:form_master_dashboard")))
        self.assertIn("No Form Master class group is currently assigned", fm_empty)
        self.assertNotIn(reverse("core:teaching_hub"), fm_empty)

        # Academic Head assigns 2AS later via /teaching/academic-head/ -> Form Master manages 2AS only
        self.client.force_login(self.acad_head_user)
        ah_page = self._assert_clean_html(self.client.get(reverse("core:academic_head_dashboard")))
        self.assertIn("Esi FormOnly", ah_page)
        self.client.post(
            reverse("core:academic_head_dashboard"),
            {
                "action": "assign_form_master",
                "class_group": str(self.cg_2as.pk),
                "teacher": str(fm_profile.pk),
                "notes": "Assigned after onboarding",
            },
            follow=True,
        )
        additional_group = ClassGroup.objects.create(name="3AS", programme=self.programme)
        assign_or_reassign_form_master(
            academic_year=self.academic_year,
            class_group=additional_group,
            teacher=fm_profile,
            actor=self.acad_head_user,
        )
        self.client.force_login(fm_user)
        fm_assigned = self._assert_clean_html(self.client.get(reverse("core:form_master_dashboard")))
        self.assertIn("Daily Class Attendance Register (2AS)", fm_assigned)
        self.assertIn('id="form-master-class-group"', fm_assigned)
        self.assertIn(f'value="{additional_group.pk}"', fm_assigned)
        self.assertNotIn(f'href="?class_group={self.cg_2as.pk}', fm_assigned)
        self.assertIn('aria-labelledby="daily-attendance-title"', fm_assigned)

        # 4. Validation rejects invalid role combinations in StaffAccountForm
        self.client.force_login(cfg_admin)
        for bad_payload, expected_msg in (
            (
                {
                    "username": "bad_medic_teacher",
                    "first_name": "Nurse",
                    "last_name": "Bad",
                    "role": StaffRole.MEDICAL,
                    "is_teacher": "true",
                    "academic_duties_submitted": "1",
                    "password": "password123",
                    "is_active": "true",
                },
                "cannot be marked as classroom teachers",
            ),
            (
                {
                    "username": "bad_hm_with_fm_classes",
                    "first_name": "House",
                    "last_name": "Wrong",
                    "role": StaffRole.HOUSEMASTER,
                    "house": str(self.house.pk),
                    "roll_call_dormitories": [str(boys_dorm.pk)],
                    "form_master_classes": [str(self.cg_2as.pk)],
                    "academic_duties_submitted": "1",
                    "password": "password123",
                    "is_active": "true",
                },
                "when the Form Master role is chosen",
            ),
            (
                {
                    "username": "bad_tutor_with_hod",
                    "first_name": "Tutor",
                    "last_name": "Wrong",
                    "role": StaffRole.HOUSE_TUTOR,
                    "house": str(self.house.pk),
                    "roll_call_dormitories": [str(boys_dorm.pk)],
                    "headed_departments": [str(self.dept.pk)],
                    "academic_duties_submitted": "1",
                    "password": "password123",
                    "is_active": "true",
                },
                "when the Head of Department (HOD) role is selected",
            ),
        ):
            bad_resp = self._assert_clean_html(
                self.client.post(
                    reverse("core:configuration_entity_create", args=["staff"]),
                    bad_payload,
                    follow=True,
                )
            )
            self.assertIn(expected_msg, bad_resp)
            self.assertFalse(User.objects.filter(username=bad_payload["username"]).exists())

    def test_non_teacher_isolation_and_zero_view_leakage_matrix(self):
        from core.services.teaching_learning import (
            create_assessment_reminder,
            record_teacher_attendance,
        )

        other_dept = Department.objects.create(name="Science", code="SCI")
        other_subject = Subject.objects.create(
            name="Integrated Science",
            short_name="INT-SCI",
            code="ISCI",
            category=Subject.Category.CORE,
            department=other_dept,
        )
        cg_other = ClassGroup.objects.create(name="1A9", programme=self.programme)
        dorm = Dormitory.objects.create(
            house=self.house,
            name="Dorm Z",
            gender=Dormitory.GenderBlock.MALE,
            capacity=40,
        )

        # Assign self.teacher_profile ONLY to (self.cg_2as, self.subject)
        assign_teacher_to_subject_class(
            academic_year=self.academic_year,
            teacher=self.teacher_profile,
            subject=self.subject,
            class_group=self.cg_2as,
            assigned_by=self.acad_head_user,
        )
        other_teacher_user = User.objects.create_user(
            username="other_tr", password="password123", is_staff=True
        )
        other_teacher_profile, _ = UserProfile.objects.update_or_create(
            user=other_teacher_user,
            defaults={"role": StaffRole.TEACHER, "is_teacher": True, "department": other_dept},
        )
        assign_teacher_to_subject_class(
            academic_year=self.academic_year,
            teacher=other_teacher_profile,
            subject=other_subject,
            class_group=cg_other,
            assigned_by=self.acad_head_user,
        )

        # Non-teacher accounts across ALL institutional positions
        non_teacher_users = []
        for uname, role_val in (
            ("nt_admin", StaffRole.ADMIN),
            ("nt_acad_head", StaffRole.ACADEMIC_HEAD),
            ("nt_hod", StaffRole.HOD),
            ("nt_form_master", StaffRole.FORM_MASTER),
            ("nt_senior_hm", StaffRole.SENIOR_HOUSEMASTER),
            ("nt_hm", StaffRole.HOUSEMASTER),
            ("nt_tutor", StaffRole.HOUSE_TUTOR),
            ("nt_gate", StaffRole.GATE_OFFICER),
            ("nt_med", StaffRole.MEDICAL),
            ("nt_counsellor", StaffRole.COUNSELLOR),
        ):
            u = User.objects.create_user(username=uname, password="password123", is_staff=True)
            prof, _ = UserProfile.objects.update_or_create(
                user=u,
                defaults={"role": role_val, "is_teacher": False},
            )
            if role_val in (StaffRole.HOUSEMASTER, StaffRole.HOUSE_TUTOR):
                prof.roll_call_dormitories.add(dorm)
                HouseMaster.objects.create(
                    user=u,
                    house=self.house,
                    full_name=uname,
                    staff_id=uname,
                    phone_number="+233200000000",
                    is_senior_housemaster=False,
                    assigned_dormitory=dorm,
                )
            elif role_val == StaffRole.HOD:
                Department.objects.filter(pk=other_dept.pk).update(head=prof)
            elif role_val == StaffRole.FORM_MASTER:
                assign_or_reassign_form_master(
                    academic_year=self.academic_year,
                    class_group=self.cg_2as,
                    teacher=prof,
                    actor=self.acad_head_user,
                )
            non_teacher_users.append((u, prof))

        # 1. Zero teaching eligibility & zero access to Subject Teacher / Teaching & Learning views
        teaching_urls = (
            reverse("core:teaching_hub"),
            reverse("core:teachers_dashboard_alias"),
            reverse("core:teacher_preferences"),
            reverse("core:lesson_attendance", args=[self.cg_2as.pk, self.subject.pk]),
            reverse("core:subject_assessment", args=[self.cg_2as.pk, self.subject.pk]),
        )
        eligible_list = list(get_teaching_eligible_profiles_queryset())
        for u, prof in non_teacher_users:
            if prof.role in (
                StaffRole.ADMIN,
                StaffRole.ACADEMIC_HEAD,
                StaffRole.HOD,
                StaffRole.FORM_MASTER,
            ):
                continue
            self.assertNotIn(prof, eligible_list)
            self.assertFalse(can_access_teaching_workspace(u))
            self.assertNotIn("teaching", [w["key"] for w in get_available_workspaces(u)])
            with self.assertRaises(ValidationError):
                assign_teacher_to_subject_class(
                    academic_year=self.academic_year,
                    teacher=prof,
                    subject=self.subject,
                    class_group=self.cg_2as,
                    assigned_by=self.acad_head_user,
                )
            with self.assertRaises(ValidationError):
                record_teacher_attendance(
                    academic_year=self.academic_year,
                    teacher=prof,
                    status=TeacherAttendance.Status.PRESENT,
                    recorded_by=self.acad_head_user,
                )
            with self.assertRaises(ValidationError):
                create_assessment_reminder(
                    academic_year=self.academic_year,
                    teacher=prof,
                    title="Invalid non-teacher reminder",
                    due_date=timezone.localdate(),
                    actor=self.acad_head_user,
                )
            self.client.force_login(u)
            for t_url in teaching_urls:
                r = self.client.get(t_url)
                self.assertIn(r.status_code, (302, 403), f"{u.username} accessed {t_url}")

        # 2. Horizontal leakage checks:
        # 2a. Unassigned teacher cannot access another teacher's class attendance or assessment URL
        self.client.force_login(other_teacher_user)
        self.assertEqual(
            self.client.get(reverse("core:lesson_attendance", args=[self.cg_2as.pk, self.subject.pk])).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("core:subject_assessment", args=[self.cg_2as.pk, self.subject.pk])).status_code,
            403,
        )

        # 2b. Form Master of cg_2as cannot view/edit cg_other (neither URL arg nor ?class_group= query)
        fm_user = dict((u.username, u) for u, _ in non_teacher_users)["nt_form_master"]
        self.client.force_login(fm_user)
        self.assertEqual(
            self.client.get(reverse("core:form_master_detail", args=[cg_other.pk])).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                f"{reverse('core:form_master_dashboard')}?class_group={cg_other.pk}"
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("core:classroom_timetable", args=[cg_other.pk])).status_code,
            403,
        )
        # Can view own assigned class 2AS timetable
        self.assertEqual(
            self.client.get(reverse("core:classroom_timetable", args=[self.cg_2as.pk])).status_code,
            200,
        )

        # 2c. HOD of Science (other_dept) cannot view Maths teacher timetable, Maths HOD dept tab, or Maths teacher attendance
        sci_hod = dict((u.username, u) for u, _ in non_teacher_users)["nt_hod"]
        self.client.force_login(sci_hod)
        self.assertEqual(
            self.client.get(reverse("core:teacher_timetable", args=[self.teacher_profile.pk])).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("core:print_teacher_timetable", args=[self.teacher_profile.pk])).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(f"{reverse('core:hod_dashboard')}?department={self.dept.pk}").status_code,
            403,
        )
        with self.assertRaises(PermissionDenied):
            create_assessment_reminder(
                academic_year=self.academic_year,
                teacher=self.teacher_profile,
                subject=self.subject,
                title="Cross-dept attempt",
                due_date=timezone.localdate(),
                actor=sci_hod,
            )

        # 2d. Non-teaching Gate / Medical / Counsellor / Housemaster cannot view class or teacher timetables or conduct lookup
        for uname in ("nt_gate", "nt_med", "nt_counsellor", "nt_hm"):
            usr = dict((u.username, u) for u, _ in non_teacher_users)[uname]
            self.client.force_login(usr)
            self.assertEqual(
                self.client.get(reverse("core:classroom_timetable", args=[self.cg_2as.pk])).status_code,
                403,
            )
            self.assertEqual(
                self.client.get(reverse("core:teacher_timetable", args=[self.teacher_profile.pk])).status_code,
                403,
            )
            self.assertEqual(
                self.client.get(reverse("core:teacher_student_lookup")).status_code,
                302,
            )
            self.assertEqual(
                self.client.get(reverse("core:teacher_incident_create")).status_code,
                302,
            )
            self.assertEqual(
                self.client.get(reverse("core:hod_dashboard")).status_code,
                302,
            )
            self.assertEqual(
                self.client.get(reverse("core:academic_head_dashboard")).status_code,
                302,
            )

    def test_academic_head_readonly_summary_exception_autofill_and_period_reports(self):
        from core.models import (
            House,
            RollCallEntry,
            RollCallSession,
            SickBayVisit,
        )
        from core.services.teaching_learning import (
            get_lesson_attendance_sheet,
            get_teacher_workspace_overview,
        )

        # 1. Academic Head cannot access full Form Master dashboard or detail views
        self.client.force_login(self.acad_head_user)
        self.assertIn(
            self.client.get(reverse("core:form_master_dashboard")).status_code,
            (302, 403),
        )
        self.assertIn(
            self.client.get(
                reverse("core:form_master_detail", args=[self.cg_2as.pk])
            ).status_code,
            (302, 403),
        )
        ah_resp = self._assert_clean_html(
            self.client.get(reverse("core:academic_head_dashboard"))
        )
        self.assertIn("Teacher Subject-Classgroups Summary", ah_resp)
        self.assertIn("Read-only", ah_resp)
        self.assertNotIn(
            reverse("core:form_master_detail", args=[self.cg_2as.pk]), ah_resp
        )

        # 2. Exception auto-fill in Lesson Attendance (Sick Bay + Official Activity)
        SickBayVisit.objects.create(
            student=self.student,
            checked_in_by=self.acad_head_user,
            notes="Fever",
        )
        house = House.objects.create(name="Test House A")
        rc_session = RollCallSession.objects.create(
            house=house,
            date=timezone.localdate(),
            status=RollCallSession.Status.IN_PROGRESS,
        )
        student_two = Student.objects.create(
            admission_no="ATS-EX-2",
            index_number="IDX-EX-2",
            full_name="Ama Serwaa",
            gender=Student.Gender.FEMALE,
            programme=self.programme,
            residency="Day",
            class_group=self.cg_2as,
            house=house,
            status=Student.EnrollmentStatus.ENROLLED,
        )
        RollCallEntry.objects.create(
            session=rc_session,
            student=student_two,
            status=RollCallEntry.Status.OFFICIAL_ACTIVITY,
        )
        sheet = get_lesson_attendance_sheet(
            academic_year=self.academic_year,
            class_group=self.cg_2as,
            subject=self.subject,
            teacher=self.teacher_profile,
        )
        by_id = {r["student"].pk: r for r in sheet["rows"]}
        self.assertEqual(by_id[self.student.pk]["status"], "Excused")
        self.assertEqual(by_id[self.student.pk]["remarks"], "In Sick Bay")
        self.assertEqual(by_id[student_two.pk]["status"], "Excused")
        self.assertEqual(by_id[student_two.pk]["remarks"], "Official Activity")

        # 3. Period reports across daily, weekly, monthly, termly, yearly
        assign_or_reassign_form_master(
            academic_year=self.academic_year,
            class_group=self.cg_2as,
            teacher=self.teacher_profile,
            actor=self.acad_head_user,
        )
        for pkey in ("daily", "weekly", "monthly", "termly", "yearly"):
            t_ov = get_teacher_workspace_overview(
                self.academic_year,
                None,
                self.teacher_profile,
                report_period=pkey,
            )
            self.assertEqual(t_ov["period_report"]["key"], pkey)
            fm_ov = get_form_master_class_overview(
                self.academic_year,
                self.cg_2as,
                actor=self.teacher_user,
                report_period=pkey,
            )
            self.assertEqual(fm_ov["period_report"]["key"], pkey)

    def test_hod_cannot_record_attendance_for_other_department_teacher_using_own_dept_id(self):
        from core.services.teaching_learning import record_teacher_attendance

        other_dept = Department.objects.create(name="Languages", code="LANG")
        other_teacher_user = User.objects.create_user(
            username="lang_teacher", password="password123", is_staff=True
        )
        other_teacher_profile, _ = UserProfile.objects.update_or_create(
            user=other_teacher_user,
            defaults={
                "role": StaffRole.TEACHER,
                "is_teacher": True,
                "department": other_dept,
            },
        )

        with self.assertRaises(PermissionDenied):
            record_teacher_attendance(
                academic_year=self.academic_year,
                teacher=other_teacher_profile,
                status=TeacherAttendance.Status.PRESENT,
                recorded_by=self.hod_user,
                department=self.dept,
            )

        self.client.force_login(self.hod_user)
        resp = self.client.post(
            reverse("core:hod_dashboard"),
            {
                "action": "record_teacher_attendance",
                "department": str(self.dept.pk),
                "teacher": str(other_teacher_profile.pk),
                "status": TeacherAttendance.Status.PRESENT,
            },
            follow=True,
        )
        body = self._assert_clean_html(resp)
        self.assertIn("only record attendance for teachers in your department", body)
        self.assertFalse(
            TeacherAttendance.objects.filter(teacher=other_teacher_profile).exists()
        )

    def test_dual_role_academic_head_teacher_can_view_timetables_from_teaching_workspace(self):
        dual_user = User.objects.create_user(
            username="dual_acad_teacher", password="password123", is_staff=True
        )
        dual_profile, _ = UserProfile.objects.update_or_create(
            user=dual_user,
            defaults={
                "role": StaffRole.ACADEMIC_HEAD,
                "is_teacher": True,
                "department": self.dept,
            },
        )
        self.client.force_login(dual_user)
        switch_resp = self.client.post(
            reverse("core:switch_workspace"),
            {"workspace": "teaching"},
        )
        self.assertRedirects(switch_resp, reverse("core:teaching_hub"))

        self.assertEqual(
            self.client.get(
                reverse("core:teacher_timetable", args=[dual_profile.pk])
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                reverse("core:classroom_timetable", args=[self.cg_2as.pk])
            ).status_code,
            200,
        )
        self.assertRedirects(
            self.client.get(reverse("core:timetable_dashboard")),
            reverse("core:dashboard"),
            fetch_redirect_response=False,
        )

    def test_zero_weight_assessment_math_mark_clearing_and_leadership_only_locking(self):
        from core.models import Assessment, ClassWork, ClassWorkMark, Examination, ExamMark
        from core.services.teaching_learning import (
            create_classwork_exercise,
            recalculate_total_assessments,
            record_classwork_marks,
            record_exam_marks,
            set_assessment_lock_state,
        )

        assign_teacher_to_subject_class(
            academic_year=self.academic_year,
            teacher=self.teacher_profile,
            subject=self.subject,
            class_group=self.cg_2as,
            assigned_by=self.hod_user,
        )

        # 1. Invalid ClassWork max_score=0 raises ValidationError via full_clean()
        assessment = Assessment.objects.create(
            academic_year=self.academic_year,
            academic_term=self.term,
            class_group=self.cg_2as,
            subject=self.subject,
            teacher=self.teacher_profile,
            classwork_percentage=Decimal("0.00"),
            exam_percentage=Decimal("100.00"),
        )
        with self.assertRaises(ValidationError):
            ClassWork.objects.create(
                assessment=assessment, title="Invalid Zero Max", max_score=Decimal("0.00")
            )

        cw = create_classwork_exercise(
            assessment,
            title="Quiz 1",
            max_score=Decimal("20.00"),
            date_conducted=date(2026, 10, 5),
        )
        exam = Examination.objects.create(
            assessment=assessment, title="End Term Exam", max_score=Decimal("100.00")
        )
        record_classwork_marks(cw, {self.student.pk: Decimal("20.00")}, recalculate=False)
        record_exam_marks(exam, {self.student.pk: Decimal("80.00")}, recalculate=False)

        # 0% SBA / 100% Exam must yield 80.00% (never 110.00% / 130.00%)
        totals = recalculate_total_assessments(assessment)
        self.assertEqual(totals[0].total_score, Decimal("80.00"))

        # 100% SBA / 0% Exam must yield 100.00% (never 156.00% / 170.00%)
        assessment.classwork_percentage = Decimal("100.00")
        assessment.exam_percentage = Decimal("0.00")
        assessment.save()
        totals = recalculate_total_assessments(assessment)
        self.assertEqual(totals[0].total_score, Decimal("100.00"))

        # 2. Subject Teacher CANNOT lock gradebook; HOD & Academic Head CAN lock/unlock
        with self.assertRaises(PermissionDenied):
            set_assessment_lock_state(assessment, locked=True, actor=self.teacher_user)

        self.client.force_login(self.teacher_user)
        url = reverse(
            "core:subject_assessment", args=[self.cg_2as.pk, self.subject.pk]
        )
        # Clearing an existing mark via blank input deletes the mark row
        clear_resp = self.client.post(
            url,
            {
                "action": "save_marks",
                f"cw_{cw.pk}_{self.student.pk}": "",
                f"exam_{self.student.pk}": "75.00",
            },
        )
        self.assertEqual(clear_resp.status_code, 302)
        self.assertFalse(
            ClassWorkMark.objects.filter(classwork=cw, student=self.student).exists()
        )
        self.assertTrue(
            ExamMark.objects.filter(examination=exam, student=self.student).exists()
        )

        # HOD locks the gradebook via HOD dashboard
        self.client.force_login(self.hod_user)
        lock_resp = self.client.post(
            reverse("core:hod_dashboard"),
            {
                "action": "toggle_assessment_lock",
                "department": str(self.dept.pk),
                "class_group_id": str(self.cg_2as.pk),
                "subject_id": str(self.subject.pk),
                "locked": "1",
            },
        )
        self.assertEqual(lock_resp.status_code, 302)
        assessment.refresh_from_db()
        self.assertTrue(assessment.is_locked)

        # Locked gradebook blocks teacher weight & classwork mutations
        self.client.force_login(self.teacher_user)
        self.client.post(
            url,
            {
                "action": "update_weights",
                "classwork_percentage": "40.00",
                "exam_percentage": "60.00",
            },
        )
        assessment.refresh_from_db()
        self.assertEqual(assessment.classwork_percentage, Decimal("100.00"))

        # Academic Head unlocks the gradebook via Academic Head dashboard
        self.client.force_login(self.acad_head_user)
        unlock_resp = self.client.post(
            reverse("core:academic_head_dashboard"),
            {
                "action": "toggle_assessment_lock",
                "class_group_id": str(self.cg_2as.pk),
                "subject_id": str(self.subject.pk),
                "locked": "0",
            },
        )
        self.assertEqual(unlock_resp.status_code, 302)
        assessment.refresh_from_db()
        self.assertFalse(assessment.is_locked)

    def test_academic_head_locks_a_gradebook_that_has_no_teacher(self):
        self.client.force_login(self.acad_head_user)
        response = self.client.post(
            reverse("core:academic_head_dashboard"),
            {
                "action": "toggle_assessment_lock",
                "class_group_id": str(self.cg_2as.pk),
                "subject_id": str(self.subject.pk),
                "locked": "1",
            },
        )
        self.assertEqual(response.status_code, 302)
        assessment = Assessment.objects.get(class_group=self.cg_2as, subject=self.subject)
        self.assertTrue(assessment.is_locked)
        # The academic head is not the class's teacher.
        self.assertIsNone(assessment.teacher)

    def test_dashboard_shows_every_kind_of_solver_repair(self):
        timetable = TimeTable.objects.create(academic_year=self.academic_year)
        TimetableGenerationReport.objects.create(
            timetable=timetable,
            academic_year=self.academic_year,
            summary_json={
                "resolution_log": [
                    {"action": "block_relocation_repair", "block": "A", "details": "Moved B"},
                    {"action": "advisory_preference_override", "block": "C", "reason": "Slot taken"},
                    {
                        "action": "free_slot_relocation",
                        "block": "D",
                        "from": "Monday P1",
                        "to": "Friday P2",
                    },
                    {"action": "unknown_repair", "block": "E"},
                ]
            },
        )
        self.client.force_login(self.acad_head_user)
        response = self.client.get(reverse("core:timetable_dashboard"))
        for text in ("Moved B", "Slot taken", "Monday P1", "Friday P2", "unknown_repair"):
            self.assertContains(response, text)

    def test_future_year_form_master_does_not_overwrite_live_class_and_remarks_persist(self):
        from core.models import ClassAttendanceRecord
        from core.services.teaching_learning import sync_current_year_form_masters

        self.academic_year.is_current = True
        self.academic_year.save()

        assign_or_reassign_form_master(
            academic_year=self.academic_year,
            class_group=self.cg_2as,
            teacher=self.teacher_profile,
            actor=self.acad_head_user,
        )
        self.cg_2as.refresh_from_db()
        self.assertEqual(self.cg_2as.form_master_id, self.teacher_profile.pk)

        future_year = AcademicYear.objects.create(
            name="2027/2028",
            start_date=date(2027, 9, 1),
            end_date=date(2028, 7, 31),
            is_current=False,
        )
        future_fm_user = User.objects.create_user(
            username="future_fm_t", password="password123", is_staff=True
        )
        future_fm_profile, _ = UserProfile.objects.update_or_create(
            user=future_fm_user,
            defaults={"role": StaffRole.TEACHER, "is_teacher": True},
        )
        assign_or_reassign_form_master(
            academic_year=future_year,
            class_group=self.cg_2as,
            teacher=future_fm_profile,
            actor=self.acad_head_user,
        )

        # Live ClassGroup.form_master stays with current year's teacher!
        self.cg_2as.refresh_from_db()
        self.assertEqual(self.cg_2as.form_master_id, self.teacher_profile.pk)
        self.assertFalse(future_fm_profile.is_form_master)

        # Daily attendance remarks submitted from Form Master dashboard persist cleanly
        self.client.force_login(self.teacher_user)
        self.client.post(reverse("core:switch_workspace"), {"workspace": "form_master"})
        dash_get = self.client.get(reverse("core:form_master_dashboard"))
        self.assertEqual(dash_get.status_code, 200)
        self.assertEqual(
            dash_get.content.decode("utf-8").count(f'name="remarks_{self.student.pk}"'),
            1,
        )
        att_post = self.client.post(
            reverse("core:form_master_dashboard"),
            {
                "action": "save_class_attendance",
                "class_group": str(self.cg_2as.pk),
                "attendance_date": date.today().isoformat(),
                f"status_{self.student.pk}": ClassAttendanceRecord.Status.LATE,
                f"remarks_{self.student.pk}": "Arrived 15 mins after assembly",
            },
        )
        self.assertEqual(att_post.status_code, 302)
        rec = ClassAttendanceRecord.objects.get(student=self.student)
        self.assertEqual(rec.remarks, "Arrived 15 mins after assembly")

        # Rolling over active year syncs ClassGroup.form_master to future_fm_profile
        future_year.is_current = True
        future_year.save()
        sync_current_year_form_masters(future_year)
        self.cg_2as.refresh_from_db()
        self.assertEqual(self.cg_2as.form_master_id, future_fm_profile.pk)

    def test_lazy_period_solver_and_manual_slot_update_constraints(self):
        from core.models import ReservedPeriod, Schedule, SubjectAllocation, TimeSlot
        from core.services.timetable import (
            GeneticTimetableGeneratorV2,
            configure_yearly_bell_schedule,
            update_timetable_slot,
        )

        fresh_tt, _ = TimeTable.objects.get_or_create(
            academic_year=self.academic_year,
            defaults={
                "title": "Lazy Init Timetable",
                "status": TimeTable.Status.DRAFT,
            },
        )
        fresh_tt.status = TimeTable.Status.DRAFT
        fresh_tt.save(update_fields=["status", "updated_at"])
        assign_teacher_to_subject_class(
            academic_year=self.academic_year,
            teacher=self.teacher_profile,
            subject=self.subject,
            class_group=self.cg_2as,
            assigned_by=self.hod_user,
        )
        Period.objects.filter(timetable=fresh_tt).delete()
        TimeSlot.objects.filter(timetable=fresh_tt).delete()
        SubjectAllocation.objects.update_or_create(
            academic_year=self.academic_year,
            subject=self.subject,
            form=2,
            defaults={"required_slots": 2},
        )
        TeacherPreference.objects.update_or_create(
            academic_year=self.academic_year,
            teacher=self.teacher_profile,
            defaults={"preferred_days": ["Mon"]},
        )
        gen = GeneticTimetableGeneratorV2(
            self.academic_year, population_size=6, generations=4
        )
        result = gen.generate(triggered_by=self.acad_head_user)
        self.assertGreaterEqual(result["stats"]["preferences_evaluated"], 1)

        # Manual slot constraint checks: Break slot & ReservedPeriod & non-teaching staff blocked
        configure_yearly_bell_schedule(fresh_tt)
        break_period = Period.objects.filter(
            timetable=fresh_tt, timeslot__type=TimeSlot.SlotType.BREAK
        ).select_related("timeslot").first()
        self.assertEqual(
            update_timetable_slot(
                fresh_tt, self.cg_2as, break_period, subject=self.subject, teacher=self.teacher_profile
            )["level"],
            "error",
        )

        lesson_periods = list(
            Period.objects.filter(
                timetable=fresh_tt, day="Tue", timeslot__type=TimeSlot.SlotType.LESSON
            )
            .select_related("timeslot")
            .order_by("timeslot__order")[:2]
        )
        ReservedPeriod.objects.create(
            timetable=fresh_tt,
            name="Morning Worship",
            day="Tue",
            timeslot=lesson_periods[0].timeslot,
            applies_to_level="ALL",
        )
        self.assertEqual(
            update_timetable_slot(
                fresh_tt,
                self.cg_2as,
                lesson_periods[0],
                subject=self.subject,
                teacher=self.teacher_profile,
            )["level"],
            "error",
        )

        gate_user = User.objects.create_user(
            username="gate_slot_test", password="password123", is_staff=True
        )
        gate_profile, _ = UserProfile.objects.update_or_create(
            user=gate_user, defaults={"role": StaffRole.GATE_OFFICER}
        )
        self.assertEqual(
            update_timetable_slot(
                fresh_tt,
                self.cg_2as,
                lesson_periods[1],
                subject=self.subject,
                teacher=gate_profile,
            )["level"],
            "error",
        )

        # Clearing one half of a double-period block detaches partner block_id cleanly
        Schedule.objects.filter(timetable=fresh_tt, class_group=self.cg_2as).delete()
        p_wed = list(
            Period.objects.filter(
                timetable=fresh_tt, day="Wed", timeslot__type=TimeSlot.SlotType.LESSON
            )
            .select_related("timeslot")
            .order_by("timeslot__order")[:2]
        )
        s1 = Schedule.objects.create(
            timetable=fresh_tt,
            class_group=self.cg_2as,
            period=p_wed[0],
            subject=self.subject,
            teacher=self.teacher_profile,
            block_id="DBL-1",
        )
        s2 = Schedule.objects.create(
            timetable=fresh_tt,
            class_group=self.cg_2as,
            period=p_wed[1],
            subject=self.subject,
            teacher=self.teacher_profile,
            block_id="DBL-1",
        )
        clear_res = update_timetable_slot(
            fresh_tt, self.cg_2as, p_wed[0], clear=True
        )
        self.assertEqual(clear_res["level"], "success")
        self.assertFalse(Schedule.objects.filter(pk=s1.pk).exists())
        s2.refresh_from_db()
        self.assertEqual(s2.block_id, "")

    def test_batch2_audit_medium_and_low_regressions(self):
        """
        Regression coverage for Batch 2 audit findings:
        - M3: Curriculum Department & Subject modals persist `programmes` M2M.
        - M4: Dynamic `TimeTable.max_weekly_slots_per_subject` configured by Admin/Academic Head.
        - M5: `GeneticTimetableGeneratorV2` rejects 0-allocation generation, single-class/mismatched `joint_group`, and joint+parallel subject overlap.
        - M6: `timetable_settings_view` preserves `subtitle`, clears breaks with `breaks_submitted=1`, and reverts `PUBLISHED` -> `DRAFT` when bell rebuild breaks double blocks.
        - M7: Horizontal scoping on `toggle_assessment_reminder`, teacher self-reminders, `lesson_attendance_view` `period_id`, and cross-year `curriculum_setup_view` edits.
        - M8 & L2: Future-date / inactive-year operational locks on attendance & SBA saves, plus `check_in_time` persistence.
        - M11 & L1: Print header uses `school_configuration.name` and headless HOD sees empty-state banner.
        """
        from datetime import timedelta
        from core.models import SchoolConfiguration
        from core.services.teaching_learning import (
            create_assessment_reminder,
            toggle_assessment_reminder,
        )

        sc = SchoolConfiguration.get_solo()
        sc.name = "Atebubu Senior High School"
        sc.save()

        # 1. M3 + M4 + M6: Curriculum programmes M2M & dynamic max_weekly_slots_per_subject + breaks_submitted
        self.client.force_login(self.acad_head_user)
        tt = TimeTable.objects.create(
            academic_year=self.academic_year,
            subtitle="Semester 1 Provisional",
            max_weekly_slots_per_subject=6,
            status=TimeTable.Status.PUBLISHED,
        )
        configure_yearly_bell_schedule(tt)

        # Save settings without `subtitle` in POST and with `breaks_submitted=1` + empty breaks + custom cap=6
        settings_resp = self.client.post(
            reverse("core:timetable_settings"),
            {
                "action": "save_timetable_settings",
                "breaks_submitted": "1",
                "lessons_start_time": "07:00",
                "lessons_end_time": "14:00",
                "period_duration_minutes": "60",
                "max_weekly_slots_per_subject": "6",
                "breakfast_label": "BREAK",
                "breakfast_start": "",
                "breakfast_end": "",
                "lunch_label": "LUNCH",
                "lunch_start": "",
                "lunch_end": "",
            },
            follow=True,
        )
        self._assert_clean_html(settings_resp)
        tt.refresh_from_db()
        self.assertEqual(tt.subtitle, "Semester 1 Provisional")
        self.assertEqual(tt.breaks_config, [])
        self.assertEqual(tt.max_weekly_slots_per_subject, 6)

        # Subject with 6 weekly slots & programme M2M persists cleanly, while 7 slots is rejected
        prog_sci = Programme.objects.create(name="Science", code="SCI")
        sub_ok = self.client.post(
            reverse("core:timetable_curriculum"),
            {
                "action": "save_subject",
                "programmes_submitted": "1",
                "name": "Elective Mathematics",
                "short_name": "E-MATH",
                "code": "EMATH",
                "category": Subject.Category.ELECTIVE,
                "department": str(self.dept.pk),
                "programmes": [str(prog_sci.pk)],
                "default_weekly_slots": "6",
                "split_strategy": Subject.SplitStrategy.AUTO,
                "is_double_period_preferred": "on",
                "is_examinable": "on",
            },
            follow=True,
        )
        self._assert_clean_html(sub_ok)
        emath = Subject.objects.get(code="EMATH")
        self.assertEqual(emath.default_weekly_slots, 6)
        self.assertEqual(list(emath.programmes.values_list("pk", flat=True)), [prog_sci.pk])

        sub_over = self.client.post(
            reverse("core:timetable_curriculum"),
            {
                "action": "save_subject",
                "programmes_submitted": "1",
                "name": "Too Many Slots",
                "short_name": "OVER",
                "code": "OVER7",
                "category": Subject.Category.ELECTIVE,
                "department": str(self.dept.pk),
                "default_weekly_slots": "7",
                "split_strategy": Subject.SplitStrategy.AUTO,
            },
            follow=True,
        )
        self.assertFalse(Subject.objects.filter(code="OVER7").exists())
        self.assertIn("cannot exceed the configured maximum of 6", sub_over.content.decode("utf-8"))

        # M6: Breaking a scheduled double period via new break reverts PUBLISHED -> DRAFT
        mon_periods = list(
            Period.objects.filter(
                timetable=tt, day="Mon", timeslot__type=TimeSlot.SlotType.LESSON
            )
            .select_related("timeslot")
            .order_by("timeslot__order")[:2]
        )
        Schedule.objects.create(
            timetable=tt,
            class_group=self.cg_2as,
            period=mon_periods[0],
            subject=self.subject,
            teacher=self.teacher_profile,
            block_id="PUB-DBL",
        )
        Schedule.objects.create(
            timetable=tt,
            class_group=self.cg_2as,
            period=mon_periods[1],
            subject=self.subject,
            teacher=self.teacher_profile,
            block_id="PUB-DBL",
        )
        tt.status = TimeTable.Status.PUBLISHED
        tt.save(update_fields=["status"])
        self.client.post(
            reverse("core:timetable_settings"),
            {
                "action": "save_timetable_settings",
                "breaks_submitted": "1",
                "lessons_start_time": "07:00",
                "lessons_end_time": "14:00",
                "period_duration_minutes": "60",
                "breakfast_label": "SPLIT BREAK",
                "breakfast_start": "08:00",
                "breakfast_end": "08:30",
            },
        )
        tt.refresh_from_db()
        self.assertEqual(tt.status, TimeTable.Status.DRAFT)

        # M11: Print sheet displays configured school name
        print_html = self._assert_clean_html(
            self.client.get(reverse("core:print_classroom_timetable", args=[self.cg_2as.pk]))
        )
        self.assertIn("Atebubu Senior High School", print_html)

        # 2. M5: Solver rejects 0 allocations and orphan joint_group tags
        Schedule.objects.filter(timetable=tt).delete()
        TeacherClassification.objects.filter(academic_year=self.academic_year).delete()
        with self.assertRaises(ValidationError):
            GeneticTimetableGeneratorV2(academic_year=self.academic_year).generate()

        assign_teacher_to_subject_class(
            academic_year=self.academic_year,
            teacher=self.teacher_profile,
            subject=self.subject,
            class_group=self.cg_2as,
            joint_group="ORPHAN-JOINT",
        )
        with self.assertRaises(ValidationError):
            GeneticTimetableGeneratorV2(academic_year=self.academic_year).generate()

        # Clear orphan joint_group so assignment stays valid
        TeacherClassification.objects.filter(academic_year=self.academic_year).update(joint_group="")

        # 3. M7 + L1: Reminder horizontal scoping & headless HOD empty-state
        other_hod_user = User.objects.create_user(
            username="other_hod_b2", password="password123", is_staff=True
        )
        other_hod_profile, _ = UserProfile.objects.update_or_create(
            user=other_hod_user, defaults={"role": StaffRole.HOD}
        )
        self.client.force_login(other_hod_user)
        headless_html = self._assert_clean_html(
            self.client.get(reverse("core:hod_dashboard"))
        )
        self.assertIn("No Department Assigned", headless_html)

        other_dept = Department.objects.create(
            name="Languages", code="LANG2", head=other_hod_profile
        )
        other_sub = Subject.objects.create(
            name="French", short_name="FRE", code="FRE2", department=other_dept
        )
        # Teacher cannot attach unassigned other_sub to self-reminder
        with self.assertRaises(PermissionDenied):
            create_assessment_reminder(
                academic_year=self.academic_year,
                teacher=self.teacher_profile,
                title="Cross-dept reminder",
                due_date=timezone.localdate(),
                actor=self.teacher_user,
                subject=other_sub,
            )
        math_rem = create_assessment_reminder(
            academic_year=self.academic_year,
            teacher=self.teacher_profile,
            title="Math SBA",
            due_date=timezone.localdate(),
            actor=self.hod_user,
            subject=self.subject,
        )
        with self.assertRaises(PermissionDenied):
            toggle_assessment_reminder(math_rem, actor=other_hod_user)

        # 4. M8 + L2: Future date attendance rejected; valid date + check_in_time saved
        self.client.force_login(self.hod_user)
        future_iso = (timezone.localdate() + timedelta(days=5)).isoformat()
        self.client.post(
            reverse("core:hod_dashboard"),
            {
                "action": "record_teacher_attendance",
                "attendance_date": future_iso,
                f"status_{self.teacher_profile.pk}": TeacherAttendance.Status.PRESENT,
            },
        )
        self.assertFalse(
            TeacherAttendance.objects.filter(
                teacher=self.teacher_profile, date=future_iso
            ).exists()
        )

        today_iso = timezone.localdate().isoformat()
        self.client.post(
            reverse("core:hod_dashboard"),
            {
                "action": "record_teacher_attendance",
                "attendance_date": today_iso,
                f"status_{self.teacher_profile.pk}": TeacherAttendance.Status.PRESENT,
                f"check_in_time_{self.teacher_profile.pk}": "07:15",
            },
        )
        saved_att = TeacherAttendance.objects.get(
            teacher=self.teacher_profile, date=today_iso
        )
        self.assertEqual(saved_att.check_in_time.strftime("%H:%M"), "07:15")








from datetime import date
from io import StringIO
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from core.forms import ExeatRequestForm
from core.models import (
    AcademicTerm,
    AcademicYear,
    ClassGroup,
    DisciplinaryRecord,
    Dormitory,
    Exeat,
    Guardian,
    House,
    HouseMaster,
    ParentConversation,
    Programme,
    RollCallSession,
    SMSConfiguration,
    SMSDelivery,
    Student,
    StudentProgressionRecord,
)
from core.services.sms import enqueue_exeat_event_sms
from core.services.student_progression import execute_academic_year_rollover


class CalendarFixtureMixin:
    def create_calendar(self, *, start=date(2026, 1, 1), end=date(2026, 12, 31)):
        year = AcademicYear.objects.create(
            start_date=start,
            end_date=end,
            is_current=True,
        )
        term = AcademicTerm.objects.create(
            academic_year=year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=start,
            end_date=end,
            is_current=True,
        )
        return year, term

    def create_school_fixture(self):
        self.programme = Programme.objects.create(name="Calendar Science", code="CAL")
        self.house = House.objects.create(name="Calendar House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Calendar Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=30,
        )
        self.guardian = Guardian.objects.create(
            full_name="Calendar Guardian",
            phone_number="+233240000001",
            alt_phone_number="+233240000002",
        )
        self.class_group = ClassGroup.objects.create(
            name="BASECAL",
            programme=self.programme,
        )
        self.student = Student.objects.create(
            admission_no="CAL-001",
            index_number="CAL-IDX-001",
            full_name="Calendar Student",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dormitory,
            class_group=self.class_group,
            guardian=self.guardian,
        )

    def create_exeat(self, **overrides):
        now = timezone.now()
        values = {
            "student": self.student,
            "exeat_type": Exeat.ExeatType.TOWN,
            "reason": "Calendar fixture",
            "destination": "Town",
            "expected_departure": now + timezone.timedelta(hours=1),
            "expected_return": now + timezone.timedelta(hours=4),
        }
        values.update(overrides)
        return Exeat.objects.create(**values)


class OperationalCalendarGuardTests(CalendarFixtureMixin, TestCase):
    def setUp(self):
        self.create_school_fixture()

    def test_exeat_form_requires_an_active_academic_year_and_term(self):
        departure = timezone.now() + timezone.timedelta(hours=1)
        form = ExeatRequestForm(
            data={
                "student": self.student.pk,
                "exeat_type": Exeat.ExeatType.TOWN,
                "expected_departure": departure.strftime("%Y-%m-%dT%H:%M"),
                "expected_return": (
                    departure + timezone.timedelta(hours=3)
                ).strftime("%Y-%m-%dT%H:%M"),
                "destination": "Town",
                "reason": "Calendar setup required",
            }
        )

        self.assertFalse(form.is_valid())
        self.assertIn("active academic year and term", form.errors["student"][0])

    def test_operational_records_require_an_active_academic_year(self):
        with self.assertRaisesMessage(
            ValidationError,
            "No Academic Year is currently active",
        ):
            self.create_exeat()

        with self.assertRaisesMessage(
            ValidationError,
            "No Academic Year is currently active",
        ):
            RollCallSession.objects.create(house=self.house)

        with self.assertRaisesMessage(
            ValidationError,
            "No Academic Year is currently active",
        ):
            DisciplinaryRecord.objects.create(
                student=self.student,
                offense="Late to class",
                action_taken="Warning",
            )

        with self.assertRaisesMessage(
            ValidationError,
            "No Academic Year is currently active",
        ):
            ParentConversation.objects.create(
                student=self.student,
                summary="No calendar",
                notes="This must not be saved without an active term.",
            )

    def test_new_records_bind_the_active_term(self):
        year, term = self.create_calendar()

        exeat = self.create_exeat()
        session = RollCallSession.objects.create(house=self.house)
        record = DisciplinaryRecord.objects.create(
            student=self.student,
            offense="Late to class",
            action_taken="Warning",
        )
        conversation = ParentConversation.objects.create(
            student=self.student,
            summary="Parent check-in",
            notes="Discussed attendance and study plan.",
        )

        self.assertEqual(exeat.academic_term, term)
        self.assertEqual(session.academic_term, term)
        self.assertEqual(record.academic_term, term)
        self.assertEqual(conversation.academic_term, term)
        self.assertEqual(conversation.student, self.student)
        self.assertTrue(year.is_current)

    def test_records_reject_an_inactive_explicit_term(self):
        self.create_calendar()
        past_year = AcademicYear.objects.create(
            start_date=date(2025, 1, 1),
            end_date=date(2025, 12, 31),
            is_current=False,
        )
        past_term = AcademicTerm.objects.create(
            academic_year=past_year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=date(2025, 1, 1),
            end_date=date(2025, 12, 31),
            is_current=False,
        )

        with self.assertRaisesMessage(
            ValidationError,
            "inactive or closed academic term/year",
        ):
            self.create_exeat(academic_term=past_term)

        with self.assertRaisesMessage(
            ValidationError,
            "inactive or closed academic term/year",
        ):
            DisciplinaryRecord.objects.create(
                student=self.student,
                academic_term=past_term,
                offense="Late to class",
                action_taken="Warning",
            )

    def test_active_year_without_a_term_is_rejected(self):
        AcademicYear.objects.create(
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
            is_current=True,
        )

        with self.assertRaisesMessage(
            ValidationError,
            "no active Academic Term was found",
        ):
            self.create_exeat()


class ParentConversationSMSTests(CalendarFixtureMixin, TestCase):
    def setUp(self):
        self.create_school_fixture()
        self.year, self.term = self.create_calendar()
        self.housemaster = HouseMaster.objects.create(
            full_name="Calendar Housemaster",
            staff_id="CAL-HM-001",
            phone_number="+233240000003",
            house=self.house,
        )
        self.exeat = self.create_exeat(
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})

    @patch("core.services.sms.sms_quota_allows", return_value=True)
    def test_guardian_sms_is_linked_to_one_parent_conversation(self, _quota):
        deliveries = enqueue_exeat_event_sms(
            self.exeat,
            SMSDelivery.EventType.APPROVED,
        )

        conversation = ParentConversation.objects.get(
            student=self.student,
            academic_term=self.term,
            channel=ParentConversation.Channel.SMS,
        )
        guardian_deliveries = [
            delivery
            for delivery in deliveries
            if "Guardian" in delivery.recipient_name
        ]
        housemaster_deliveries = [
            delivery
            for delivery in deliveries
            if "Guardian" not in delivery.recipient_name
        ]

        self.assertEqual(len(guardian_deliveries), 2)
        self.assertTrue(guardian_deliveries)
        self.assertTrue(housemaster_deliveries)
        self.assertTrue(
            all(
                delivery.conversation_id == conversation.pk
                for delivery in guardian_deliveries
            )
        )
        self.assertTrue(
            all(
                delivery.conversation_id is None
                for delivery in housemaster_deliveries
            )
        )
        self.assertEqual(conversation.guardian, self.guardian)
        self.assertEqual(conversation.sms_messages.count(), 2)


class AcademicYearRolloverTests(CalendarFixtureMixin, TestCase):
    def setUp(self):
        self.create_school_fixture()
        self.current_year, self.current_term = self.create_calendar()
        self.next_year = AcademicYear.objects.create(
            start_date=date(2027, 1, 1),
            end_date=date(2027, 12, 31),
            is_current=False,
        )

    def create_student(self, admission_no, class_group):
        return Student.objects.create(
            admission_no=admission_no,
            index_number=f"IDX-{admission_no}",
            full_name=f"Student {admission_no}",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dormitory,
            class_group=class_group,
        )

    def test_rollover_promotes_and_phases_out_without_manual_class_names(self):
        form_one_class = ClassGroup.objects.create(
            name="1AS1",
            programme=self.programme,
        )
        form_two_class = ClassGroup.objects.create(
            name="2SCIENCE1",
            programme=self.programme,
        )
        form_three_class = ClassGroup.objects.create(
            name="3ARTS2",
            programme=self.programme,
        )
        form_one_student = self.create_student("ROLL-001", form_one_class)
        form_two_student = self.create_student("ROLL-002", form_two_class)
        form_three_student = self.create_student("ROLL-003", form_three_class)

        report = execute_academic_year_rollover(
            self.current_year,
            self.next_year,
            dry_run=False,
        )

        self.assertEqual(report["completed"], {"SHS 3": 1})
        self.assertEqual(
            report["promoted"], {"SHS 1 to SHS 2": 1, "SHS 2 to SHS 3": 1}
        )
        self.assertIn("2AS1", report["classes_created"])
        self.assertIn("3SCIENCE1", report["classes_created"])

        form_one_student.refresh_from_db()
        form_two_student.refresh_from_db()
        form_three_student.refresh_from_db()

        self.assertEqual(form_one_student.class_group.name, "2AS1")
        self.assertEqual(form_one_student.class_group.programme, self.programme)
        self.assertIsNone(form_one_student.expected_completion_year)
        self.assertEqual(form_two_student.class_group.name, "3SCIENCE1")
        self.assertEqual(form_two_student.class_group.programme, self.programme)
        self.assertEqual(form_two_student.expected_completion_year, self.next_year)
        self.assertEqual(
            form_three_student.status,
            Student.EnrollmentStatus.COMPLETED,
        )
        self.assertEqual(form_three_student.completed_on, self.current_year.end_date)
        self.assertEqual(
            form_three_student.completion_academic_year,
            self.current_year,
        )
        self.assertEqual(form_three_student.class_group, form_three_class)
        self.assertTrue(
            StudentProgressionRecord.objects.filter(
                student=form_three_student,
                academic_year=self.current_year,
                event=StudentProgressionRecord.Event.PHASED_OUT,
            ).exists()
        )
        self.current_year.refresh_from_db()
        self.assertIsNotNone(self.current_year.students_phased_out_at)

    def test_dry_run_rolls_back_every_change(self):
        form_one_class = ClassGroup.objects.create(
            name="1DRY1",
            programme=self.programme,
        )
        student = self.create_student("DRY-001", form_one_class)

        report = execute_academic_year_rollover(
            self.current_year,
            self.next_year,
            dry_run=True,
        )

        self.assertEqual(report["promoted"], {"SHS 1 to SHS 2": 1})
        self.assertIn("2DRY1", report["classes_created"])
        student.refresh_from_db()
        self.current_year.refresh_from_db()
        self.assertEqual(student.class_group, form_one_class)
        self.assertFalse(ClassGroup.objects.filter(name="2DRY1").exists())
        self.assertFalse(
            StudentProgressionRecord.objects.filter(student=student).exists()
        )
        self.assertIsNone(self.current_year.students_phased_out_at)

    def test_rollover_cannot_run_twice_for_the_same_year(self):
        form_one_class = ClassGroup.objects.create(
            name="1ONCE1",
            programme=self.programme,
        )
        self.create_student("ONCE-001", form_one_class)
        execute_academic_year_rollover(self.current_year, self.next_year)

        with self.assertRaisesMessage(
            ValueError,
            "already completed its student progression",
        ):
            execute_academic_year_rollover(self.current_year, self.next_year)

    def test_command_supports_dry_run_and_commit(self):
        form_one_class = ClassGroup.objects.create(
            name="1CMD1",
            programme=self.programme,
        )
        student = self.create_student("CMD-001", form_one_class)

        call_command(
            "progress_academic_year",
            f"--target-year={self.next_year.name}",
            "--dry-run",
            stdout=StringIO(),
        )
        student.refresh_from_db()
        self.assertEqual(student.class_group, form_one_class)

        call_command(
            "progress_academic_year",
            f"--target-year={self.next_year.name}",
            "--commit",
            stdout=StringIO(),
        )
        student.refresh_from_db()
        self.next_year.refresh_from_db()
        self.current_year.refresh_from_db()
        self.assertEqual(student.class_group.name, "2CMD1")
        self.assertTrue(self.next_year.is_current)
        self.assertFalse(self.current_year.is_current)
        self.assertIsNotNone(self.current_year.students_phased_out_at)

    def test_rollover_validates_academic_year_inputs(self):
        with self.assertRaisesMessage(
            ValueError,
            "current and target academic years must be different",
        ):
            execute_academic_year_rollover(self.current_year, self.current_year)

        earlier_year = AcademicYear.objects.create(
            start_date=date(2025, 1, 1),
            end_date=date(2025, 12, 31),
            is_current=False,
        )
        with self.assertRaisesMessage(
            ValueError,
            "target academic year must start after the current academic year",
        ):
            execute_academic_year_rollover(self.current_year, earlier_year)

    def test_rollover_reports_unmatched_enrolled_students(self):
        # self.student from create_school_fixture() has class 'BASECAL' (not 1/2/3).
        # Adding an unassigned student results in 2 unmatched enrolled students.
        unassigned_student = self.create_student("UNASSIGNED-001", class_group=None)
        report = execute_academic_year_rollover(
            self.current_year,
            self.next_year,
            dry_run=True,
        )
        self.assertEqual(report["unmatched_enrolled"], 2)
        unassigned_student.refresh_from_db()
        self.assertIsNone(unassigned_student.class_group)


class CompletedStudentManagerTests(CalendarFixtureMixin, TestCase):
    def setUp(self):
        self.create_school_fixture()
        self.year, self.term = self.create_calendar()
        self.completed_student = Student.objects.create(
            admission_no="COMP-001",
            index_number="IDX-COMP-001",
            full_name="Graduated Student",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dormitory,
            class_group=self.class_group,
        )
        # Create audited phase-out record to satisfy Student.clean()
        StudentProgressionRecord.objects.create(
            student=self.completed_student,
            academic_year=self.year,
            event=StudentProgressionRecord.Event.PHASED_OUT,
            from_class_group=self.class_group,
            effective_on=self.year.end_date,
        )
        self.completed_student.status = Student.EnrollmentStatus.COMPLETED
        self.completed_student.completed_on = self.year.end_date
        self.completed_student.completion_academic_year = self.year
        self.completed_student.save()

    def test_default_manager_excludes_completed_students_system_wide(self):
        # Student.objects.all() excludes completed students
        all_active = list(Student.objects.all())
        self.assertNotIn(self.completed_student, all_active)
        self.assertIn(self.student, all_active)

        # Filtering directly via Student.objects excludes completed students
        filtered = Student.objects.filter(pk=self.completed_student.pk)
        self.assertFalse(filtered.exists())

    def test_all_objects_manager_includes_completed_students(self):
        all_records = list(Student.all_objects.all())
        self.assertIn(self.completed_student, all_records)
        self.assertIn(self.student, all_records)

        # all_with_completed() convenience method
        from_helper = list(Student.objects.all_with_completed())
        self.assertIn(self.completed_student, from_helper)

    def test_related_lookups_resolve_completed_students_without_error(self):
        # A progression record or historical link can resolve .student
        progression_record = StudentProgressionRecord.objects.get(
            student_id=self.completed_student.pk,
            event=StudentProgressionRecord.Event.PHASED_OUT,
        )
        self.assertEqual(progression_record.student, self.completed_student)
        self.assertEqual(progression_record.student.full_name, "Graduated Student")

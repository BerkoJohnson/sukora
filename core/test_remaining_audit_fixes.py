"""The medium and small bugs from the audit of 27 December 2026."""

import csv
import io
import re
from datetime import timedelta
from importlib import import_module

from celery.schedules import crontab
from django.apps import apps
from django.conf import settings
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import (
    create_guardian,
    create_house,
    create_school,
    create_staff,
    create_student,
)
from core.forms import (
    AdmissionApplicationForm,
    ReservedPeriodForm,
    StudentRegistrationForm,
)
from core.models import (
    AcademicPeriod,
    Campus,
    Department,
    DisciplinaryCode,
    DisciplinaryRecord,
    Dormitory,
    DormitoryRoom,
    Exeat,
    ExeatCategory,
    ExeatMovement,
    FormMasterAssignment,
    Guardian,
    LateReturnIncident,
    Programme,
    SMSConfiguration,
    SMSDelivery,
    StaffNotification,
    StaffRole,
    Student,
    WhatsAppConfiguration,
    WhatsAppConversation,
    WhatsAppDelivery,
)
from core.services.daily_digest import generate_daily_boarding_digest
from core.services.exeat_workflow import reschedule_exeat
from core.services.guardian_decisions import _notify_staff_of_guardian_decision
from core.services.late_returns import (
    open_late_return_incident,
    resolve_late_return_incident,
)
from core.services.student_import import import_student_roster
from core.services.whatsapp import process_webhook_messages, school_help_topics
from core.test_role_flows import RoleFlowFixture
from core.test_school_type_views import BASIC, SHS, SchoolTypeFixture
from core.testing import ensure_active_calendar

WHATSAPP_ON = {
    "WHATSAPP_ENABLED": True,
    "WHATSAPP_ACCESS_TOKEN": "test-token",
    "WHATSAPP_PHONE_NUMBER_ID": "111",
}


def noon(days):
    """Midday a number of days from now, inside the allowed exeat hours."""
    day = timezone.localtime() + timedelta(days=days)
    return day.replace(hour=12, minute=0, second=0, microsecond=0)


class MovedPassTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        create_school()
        self.year, self.term = ensure_active_calendar()
        self.house = create_house("Unity House")
        self.senior = create_staff(
            "senior", role=StaffRole.SENIOR_HOUSEMASTER, senior=True
        )
        self.guardian = create_guardian("Ama Mensah", "+233200000101")
        self.category, _ = ExeatCategory.objects.update_or_create(
            code="town",
            defaults={
                "name": "Town",
                "legacy_exeat_type": Exeat.ExeatType.TOWN,
                "maximum_duration_hours": 72,
                "allows_restricted_override": False,
            },
        )
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        self.exams = self.period("Exams", 10, 14)

    def period(self, name, start, end):
        return AcademicPeriod.objects.create(
            academic_year=self.year,
            name=name,
            period_type=AcademicPeriod.PeriodType.EXAMINATION,
            start_date=timezone.localdate() + timedelta(days=start),
            end_date=timezone.localdate() + timedelta(days=end),
        )

    def make_pass(self, **values):
        return Exeat.objects.create(
            student=create_student("MOVE-1", house=self.house, guardian=self.guardian),
            category=self.category,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=noon(2),
            expected_return=noon(3),
            reason="Family visit",
            destination="Kumasi",
            **{
                "status": Exeat.Status.APPROVED,
                "approved_by": self.senior.housemaster,
                **values,
            },
        )

    def move(self, exeat, start, end):
        return reschedule_exeat(
            exeat,
            new_departure=noon(start),
            new_return=noon(end),
            reason="Bus moved",
            actor=self.senior,
        )

    def moved_messages(self):
        return SMSDelivery.objects.filter(
            event_type=SMSDelivery.EventType.RESCHEDULED,
            phone_number="+233200000101",
        )

    def test_approved_pass_cannot_move_into_exams(self):
        exeat = self.make_pass()
        with self.assertRaisesMessage(ValueError, "cannot move to these dates"):
            self.move(exeat, 11, 12)
        exeat.refresh_from_db()
        self.assertEqual(exeat.expected_departure, noon(2))
        self.assertFalse(exeat.schedule_changes.exists())
        self.assertFalse(self.moved_messages().exists())

    def test_approved_pass_cannot_move_past_the_longest_stay(self):
        with self.assertRaisesMessage(ValueError, "maximum duration of 72 hours"):
            self.move(self.make_pass(), 2, 6)

    def test_website_says_why_the_dates_are_refused(self):
        exeat = self.make_pass()
        self.client.force_login(self.senior)
        response = self.client.post(
            reverse("core:exeat_reschedule", args=[exeat.pk]),
            {
                "expected_departure": noon(11).strftime("%Y-%m-%dT%H:%M"),
                "expected_return": noon(12).strftime("%Y-%m-%dT%H:%M"),
                "reason": "Bus moved",
            },
        )
        self.assertContains(response, "This approved pass cannot move to these dates")

    def test_emergency_pass_and_pending_request_can_still_move(self):
        exeat = self.make_pass(is_emergency_override=True)
        self.move(exeat, 11, 12)
        Exeat.objects.filter(pk=exeat.pk).update(
            is_emergency_override=False, status=Exeat.Status.PENDING
        )
        self.move(exeat, 12, 13)
        exeat.refresh_from_db()
        self.assertEqual(exeat.expected_departure, noon(12))
        self.assertEqual(exeat.policy_evaluation["status"], "blocked")

    def test_an_exception_covers_only_the_period_it_was_given_for(self):
        self.period("Mock exams", 20, 24)
        self.category.allows_restricted_override = True
        self.category.save()
        exeat = self.make_pass(
            policy_override_reason="Sister's wedding",
            policy_evaluation={"conflicts": [{"id": str(self.exams.pk)}]},
        )
        self.move(exeat, 11, 12)
        with self.assertRaisesMessage(ValueError, "another restricted period"):
            self.move(exeat, 21, 22)

    def test_parent_is_told_the_new_dates_every_time(self):
        exeat = self.make_pass()
        self.move(exeat, 4, 5)
        self.move(exeat, 5, 6)
        messages = list(
            self.moved_messages().order_by("created_at").values_list("message", flat=True)
        )
        self.assertEqual(len(messages), 2)
        self.assertIn("approved leave has new dates", messages[1])
        self.assertIn(noon(5).strftime("Leaves %d %b %Y 12:00"), messages[1])
        self.assertIn(noon(6).strftime("Return by %d %b %Y 12:00"), messages[1])

    @override_settings(**WHATSAPP_ON)
    def test_parent_on_whatsapp_is_told_too(self):
        WhatsAppConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        Guardian.objects.update(whatsapp_opt_in=True)
        self.move(self.make_pass(), 4, 5)
        delivery = WhatsAppDelivery.objects.get(
            event_type=WhatsAppDelivery.EventType.RESCHEDULED,
            phone_number="+233200000101",
        )
        self.assertIn("moved to new dates", delivery.template_parameters)


@override_settings(**WHATSAPP_ON)
class WhatsAppStopTests(TestCase):
    def setUp(self):
        create_school()
        self.guardian = create_guardian("Ama Mensah", "+233200000101")
        Guardian.objects.update(whatsapp_opt_in=True)

    def send(self, text, *, enabled=True, two_way=False):
        WhatsAppConfiguration.objects.update_or_create(
            pk=1, defaults={"enabled": enabled, "two_way_help_enabled": two_way}
        )
        process_webhook_messages(
            {
                "entry": [
                    {
                        "changes": [
                            {
                                "value": {
                                    "messages": [
                                        {
                                            "id": f"wamid.{text}",
                                            "from": "233200000101",
                                            "type": "text",
                                            "text": {"body": text},
                                        }
                                    ]
                                }
                            }
                        ]
                    }
                ]
            }
        )
        self.guardian.refresh_from_db()
        return self.guardian.whatsapp_opt_in

    def test_stop_is_obeyed_while_automatic_replies_are_off(self):
        self.assertFalse(self.send(" Stop "))
        self.assertTrue(WhatsAppConversation.objects.get().needs_staff_reply)

    def test_stop_is_obeyed_while_whatsapp_is_off(self):
        self.assertFalse(self.send("STOP", enabled=False))
        self.assertFalse(WhatsAppConversation.objects.exists())

    def test_other_messages_do_not_opt_anyone_out(self):
        self.assertTrue(self.send("Please stop the bus"))
        self.assertTrue(self.send("Good morning", enabled=False))


class CampusAlertTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        create_school()
        self.north = Campus.objects.create(name="North", code="N")
        self.south = Campus.objects.create(name="South", code="S")
        self.approver = create_staff(
            "former", role=StaffRole.SENIOR_HOUSEMASTER, senior=True, is_active=False
        ).housemaster
        self.staff = {}
        for name, campus in (
            ("north", self.north),
            ("south", self.south),
            ("everywhere", None),
        ):
            user = create_staff(name, role=StaffRole.DOMESTIC_HEAD)
            user.profile.campus = campus
            user.profile.save()
            self.staff[name] = user
        house = create_house("North House")
        house.campus = self.north
        house.save()
        now = timezone.now()
        self.exeat = Exeat.objects.create(
            student=create_student("NORTH-1", house=house, guardian=create_guardian()),
            expected_departure=now - timedelta(days=2),
            expected_return=now - timedelta(hours=1),
            reason="Family visit",
            destination="Kumasi",
            status=Exeat.Status.APPROVED,
            approved_by=self.approver,
        )
        ExeatMovement.objects.create(
            exeat=self.exeat, actual_departure=now - timedelta(days=2)
        )

    def test_guardian_answer_is_told_only_to_the_students_campus(self):
        _notify_staff_of_guardian_decision(
            self.exeat, Exeat.GuardianDecision.APPROVED
        )
        told = StaffNotification.objects.filter(
            kind=StaffNotification.Kind.GUARDIAN_DECISION
        ).values_list("user__username", flat=True)
        self.assertCountEqual(told, ["north", "everywhere"])

    def test_morning_digest_counts_only_the_readers_campus(self):
        generate_daily_boarding_digest()
        for name, expected in (("north", 1), ("south", 0), ("everywhere", 1)):
            with self.subTest(name=name):
                digest = StaffNotification.objects.get(
                    user=self.staff[name], kind=StaffNotification.Kind.DAILY_DIGEST
                )
                self.assertIn(
                    f"{expected} boarders out ({expected} overdue)", digest.message
                )
                self.assertIn(
                    f"{expected} boarders awaiting bed/room placement", digest.message
                )


class FixedTimeJobTests(SimpleTestCase):
    def test_digest_and_backup_run_at_fixed_times(self):
        for job, hour, minute in (
            ("send-daily-boarding-digest", 5, 30),
            ("backup-active-tenants", 2, 0),
        ):
            with self.subTest(job=job):
                self.assertEqual(
                    settings.PERIODIC_TASK_SCHEDULE[job]["schedule"],
                    crontab(hour=hour, minute=minute),
                )


class BulkRoomTests(TestCase):
    def test_saving_with_nobody_chosen_explains_what_to_do(self):
        cache.clear()
        create_school()
        house = create_house("Unity House")
        self.client.force_login(
            create_staff("house", role=StaffRole.HOUSEMASTER, house=house)
        )
        for data in ({"save_bulk": "1"}, {}):
            with self.subTest(data=data):
                response = self.client.post(
                    reverse("core:house_bulk_room_assignment", args=[house.pk]), data
                )
                self.assertContains(response, "Select at least one active boarder")


class WorkspaceAccessTests(RoleFlowFixture):
    def test_hod_who_teaches_can_report_and_refer_without_switching(self):
        hod = self.staff("hod", StaffRole.HOD, teaches=True)
        Department.objects.filter(name="Languages").update(head=hod.profile)
        client = self.signed_in(hod, "hod")
        page = client.get(reverse("core:teacher_incident_list"))
        self.assertContains(page, reverse("core:teacher_incident_create"))
        for url in (
            reverse("core:teacher_incident_create"),
            reverse("core:guidance_refer_search"),
            reverse("core:guidance_refer", args=[self.boarder.pk]),
            reverse("core:guidance_referrals"),
        ):
            with self.subTest(url=url):
                self.assertEqual(client.get(url).status_code, 200)
        self.assertEqual(client.session["active_workspace"], "hod")

    def test_extra_beds_link_shows_only_to_those_who_can_open_it(self):
        extra_beds = f'href="{reverse("core:dormitory_capacity_exceptions")}"'
        home = reverse("core:domestic_head_dashboard")
        domestic = self.signed_in(self.staff("domestic", StaffRole.DOMESTIC_HEAD))
        self.assertContains(domestic.get(home), extra_beds)
        admin = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        self.assertContains(admin.get(home), extra_beds)
        self.staff("headmaster", StaffRole.HEADMASTER)
        cache.clear()
        page = admin.get(home)
        self.assertContains(page, "Active Cap. Exceptions")
        self.assertNotContains(page, extra_beds)

    def test_form_master_sees_the_exeats_of_their_own_class_only(self):
        master = self.staff("master", StaffRole.FORM_MASTER)
        assignment = FormMasterAssignment.objects.create(
            academic_year=self.year,
            class_group=self.class_group,
            teacher=master.profile,
        )
        exeat = self.make_exeat(self.staff("requester", StaffRole.HOUSEMASTER))
        exeat.confirmations.all().delete()
        elsewhere = self.make_exeat(
            None,
            student=create_student(
                "OTHER-1", full_name="Yaw Elsewhere", house=self.other_house
            ),
        )
        client = self.signed_in(master, "form_master")

        page = client.get(reverse("core:exeat_list"))
        self.assertContains(page, "Kofi Boarder")
        self.assertNotContains(page, "Yaw Elsewhere")
        detail = client.get(reverse("core:exeat_detail", args=[exeat.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertFalse(detail.context["can_approve_exeat"])
        self.assertEqual(
            client.get(
                reverse("core:exeat_detail", args=[elsewhere.pk])
            ).status_code,
            404,
        )

        assignment.delete()
        cache.clear()
        self.assertNotContains(
            self.signed_in(master).get(reverse("core:exeat_list")), "Kofi Boarder"
        )

    def test_every_box_on_the_main_forms_has_a_name(self):
        self.make_exeat(self.staff("requester", StaffRole.HOUSEMASTER))
        head = self.staff("head", StaffRole.ACADEMIC_HEAD)
        hod = self.staff("hod", StaffRole.HOD, teaches=True)
        Department.objects.filter(name="Languages").update(head=hod.profile)
        admin = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        pages = (
            (admin, "incident_create", False),
            (admin, "incident_create", True),
            (admin, "exeat_create", False),
            (admin, "exeat_list", False),
            (admin, "exeat_approvals", False),
            (self.signed_in(head), "academic_head_dashboard", False),
            (self.signed_in(hod, "hod"), "hod_dashboard", False),
        )
        for client, name, popup in pages:
            headers = {"HX-Request": "true"} if popup else {}
            response = client.get(reverse(f"core:{name}"), headers=headers)
            self.assertEqual(response.status_code, 200, name)
            page = re.sub(
                r"(?s)<!--.*?-->|<script.*?</script>", "", response.content.decode()
            )
            named = set(re.findall(r'<label[^>]*\bfor="([^"]+)"', page))
            wrapped = " ".join(re.findall(r"(?s)<label\b.*?</label>", page))
            for box in re.findall(r"(?s)<(?:input|select|textarea)\b[^>]*>", page):
                if re.search(r'type="(hidden|submit|button)"', box):
                    continue
                box_id = re.search(r'\bid="([^"]+)"', box)
                with self.subTest(page=name, popup=popup, box=box[:120]):
                    self.assertTrue(
                        "aria-label" in box
                        or (box_id and box_id[1] in named)
                        or box in wrapped
                    )


class BasicSchoolWordTests(SchoolTypeFixture):
    levels = BASIC

    def test_starting_words_suit_every_school(self):
        words = " ".join(
            f"{code.name} {code.default_action}"
            for code in DisciplinaryCode.objects.all()
        )
        self.assertNotRegex(words, "(?i)dormitor|housemaster")

    def test_words_a_school_wrote_itself_are_kept(self):
        code = DisciplinaryCode.objects.get(code="truancy")
        code.name = "Leaving the compound"
        code.save()
        migration = import_module("core.migrations.0119_reword_house_conduct_categories")
        migration.reword(apps, None)
        code.refresh_from_db()
        self.assertEqual(code.name, "Leaving the compound")

    def test_exeat_help_question_is_for_shs_only(self):
        titles = school_help_topics().values_list("title", flat=True)
        self.assertNotIn("Exeat Policy & Hours", titles)
        self.assertIn("Visiting Days & Hours", titles)
        self.set_levels(*SHS)
        self.assertIn("Exeat Policy & Hours", school_help_topics().values_list(
            "title", flat=True
        ))

    def test_weekly_events_offer_only_the_levels_the_school_has(self):
        def offered():
            return [v for v, _ in ReservedPeriodForm().fields["applies_to_level"].choices]

        self.assertEqual(
            offered(),
            ["ALL", "KG", "KG1", "KG2", "PRIMARY", "P1", "P2", "P3", "P4", "P5", "P6"],
        )
        self.set_levels(*SHS)
        self.assertEqual(offered(), ["ALL", "SHS", "SHS1", "SHS2", "SHS3"])

    def test_conduct_export_has_house_columns_only_for_shs(self):
        DisciplinaryRecord.objects.create(
            student=Student.objects.create(
                admission_no="B-1",
                index_number="B-1",
                full_name="Kofi Basic",
                gender=Student.Gender.MALE,
                residency=Student.ResidencyStatus.DAY,
                class_group=self.classes["PRIMARY"],
            ),
            offense="Lateness",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Spoke with parent",
        )
        client = self.client_for(create_staff("admin"))
        for levels, has_houses in ((BASIC, False), (SHS, True)):
            self.set_levels(*levels)
            with self.subTest(levels=levels):
                page = client.get(reverse("core:conduct_export"))
                rows = list(csv.reader(io.StringIO(page.content.decode())))
                self.assertEqual("House" in rows[0], has_houses)
                self.assertEqual("Dormitory" in rows[0], has_houses)
                self.assertEqual(len(rows[0]), len(rows[1]))
                self.assertEqual(rows[1][rows[0].index("Offense")], "Lateness")


class StudentRecordTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        create_school()
        Programme.objects.get_or_create(name="General Arts")
        self.house = create_house("Unity House")

    def load(self, *rows):
        header = (
            "Admission No,Index Number,Full Name,Gender,Date of Birth,Programme,"
            "Residency,House,Dormitory,Room,Guardian Name,Guardian Contact,Status"
        )
        return self.upload("\n".join((header, *rows)).encode())

    def upload(self, data):
        return import_student_roster(SimpleUploadedFile("roster.csv", data))

    def test_a_birth_date_in_the_future_is_refused_everywhere(self):
        tomorrow = timezone.localdate() + timedelta(days=1)
        for form_class in (StudentRegistrationForm, AdmissionApplicationForm):
            with self.subTest(form=form_class.__name__):
                form = form_class({"date_of_birth": tomorrow.isoformat()})
                self.assertIn(
                    "cannot be in the future", str(form.errors["date_of_birth"])
                )
                form = form_class({"date_of_birth": "2010-05-01"})
                self.assertNotIn("date_of_birth", form.errors)
        _, errors = self.load(
            f"A-1,I-1,Ama Mensah,Female,{tomorrow},General Arts,Day,,,,Yaw,0244123456,"
        )
        self.assertIn("date of birth cannot be in the future", " ".join(errors))

    def test_a_damaged_csv_file_gets_a_message(self):
        damaged = b"Admission No,Full Name\n" + b"x" * (csv.field_size_limit() + 1)
        imported, errors = self.upload(damaged)
        self.assertEqual(imported, 0)
        self.assertIn("could not be read", " ".join(errors))

    def test_a_listed_student_who_left_does_not_use_a_bed(self):
        dormitory = Dormitory.objects.create(
            house=self.house,
            name="North Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=1,
        )
        DormitoryRoom.objects.create(dormitory=dormitory, name="Room 1", capacity=1)
        row = (
            "{0},{0},Kofi {0},Male,2010-05-01,General Arts,Boarding,Unity House,"
            "North Block,Room 1,Yaw,0244123456,{1}"
        )
        self.assertEqual(
            self.load(row.format("LEFT-1", "Transferred"), row.format("NEW-1", "")),
            (2, []),
        )
        imported, errors = self.load(row.format("NEW-2", ""))
        self.assertEqual(imported, 0)
        self.assertIn("at its capacity", " ".join(errors))


class MadeUpIdTests(RoleFlowFixture):
    def test_a_made_up_student_id_does_not_crash_the_page(self):
        room = DormitoryRoom.objects.create(
            dormitory=self.dormitory, name="Room 9", capacity=2
        )
        house = self.signed_in(
            self.staff("house", StaffRole.HOUSEMASTER, house=self.house)
        )
        response = house.post(
            reverse(
                "core:house_assign_vacant_bed", args=[self.house.pk, room.pk, 1]
            ),
            {"student_id": "not-a-real-id"},
        )
        self.assertEqual(response.status_code, 400)

        medical = self.signed_in(self.staff("medical", StaffRole.MEDICAL))
        response = medical.post(
            reverse("core:sick_bay_visits"), {"student": "not-a-real-id"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors["student"])


class LateReturnProgressTests(TestCase):
    def test_investigating_is_not_stamped_as_resolved(self):
        create_school()
        house = create_house("Unity House")
        senior = create_staff("senior", role=StaffRole.SENIOR_HOUSEMASTER, senior=True)
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=create_student("LATE-1", house=house),
            expected_departure=now - timedelta(days=2),
            expected_return=now - timedelta(hours=5),
            reason="Family visit",
            destination="Kumasi",
            status=Exeat.Status.APPROVED,
            approved_by=senior.housemaster,
        )
        ExeatMovement.objects.create(
            exeat=exeat, actual_departure=now - timedelta(days=2)
        )
        incident = open_late_return_incident(exeat)
        status = LateReturnIncident.Status
        for value, finished in (
            (status.INVESTIGATING, False),
            (status.RESOLVED, True),
            (status.INVESTIGATING, False),
            (status.CLOSED, True),
        ):
            with self.subTest(status=value):
                saved = resolve_late_return_incident(
                    incident, actor=senior, resolution="Called home", status=value
                )
                self.assertEqual(saved.status, value)
                self.assertEqual(saved.resolved_by_id == senior.pk, finished)
                self.assertEqual(saved.resolved_at is not None, finished)

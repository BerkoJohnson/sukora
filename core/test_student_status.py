from datetime import timedelta
from unittest.mock import patch

from django.contrib.admin.sites import site as admin_site
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import (
    create_house,
    create_school,
    create_staff,
    create_student,
)
from core.forms import AdmissionApplicationForm
from core.models import (
    AcademicYear,
    AdmissionApplication,
    AuditEvent,
    Campus,
    ClassGroup,
    Dormitory,
    DormitoryRoom,
    Exeat,
    ExeatMovement,
    HouseMaster,
    Programme,
    SickBayVisit,
    StaffNotification,
    StaffRole,
    Student,
    StudentStatusRequest,
)
from core.services import student_status

Kind = StudentStatusRequest.Kind
Reason = StudentStatusRequest.Reason
Status = StudentStatusRequest.Status
Enrollment = Student.EnrollmentStatus


class StudentStatusTestCase(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.today = timezone.localdate()
        self.programme = Programme.objects.create(name="General Science")
        self.class_group = ClassGroup.objects.create(
            name="1S1", programme=self.programme
        )
        self.house = create_house("Unity House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Unity Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=10,
        )
        self.room = DormitoryRoom.objects.create(
            dormitory=self.dormitory, name="Room 1", capacity=2
        )
        self.student = self.make_student("STAT-001", bed_number=1)
        self.admin = create_staff("status-admin", first_name="Ama", last_name="Admin")
        self.senior = create_staff(
            "status-senior", role=StaffRole.SENIOR_HOUSEMASTER, senior=True
        )

    def make_student(self, admission_no, *, bed_number=None, **overrides):
        student = create_student(
            admission_no,
            programme=self.programme,
            class_group=self.class_group,
            house=self.house,
            dormitory=self.dormitory,
            room=self.room,
            **overrides,
        )
        if bed_number:
            student.bed_number = bed_number
            student.save()
        return student

    def open_request(self, kind=Kind.TRANSFER_OUT, *, student=None, **overrides):
        values = {
            "kind": kind,
            "reason": Reason.RELOCATION,
            "effective_on": self.today,
            "destination_school": "Aburi Girls SHS",
            "actor": self.senior,
        }
        values.update(overrides)
        return student_status.open_status_request(student or self.student, **values)

    def leave(self, kind=Kind.TRANSFER_OUT, **overrides):
        status_request = student_status.finalise_exit(
            self.open_request(kind, **overrides), actor=self.admin
        )
        self.student = Student.all_objects.get(pk=self.student.pk)
        return status_request

    def open_return(self, **overrides):
        return self.open_request(
            Kind.READMISSION,
            reason=Reason.RETURNING,
            destination_school="",
            **overrides,
        )

    def make_exeat(self, **overrides):
        now = timezone.now()
        values = {
            "student": self.student,
            "exeat_type": Exeat.ExeatType.TOWN,
            "expected_departure": now + timedelta(hours=1),
            "expected_return": now + timedelta(hours=4),
            "destination": "Town",
            "reason": "Errand",
        }
        values.update(overrides)
        return Exeat.objects.create(**values)

    def approve(self, exeat):
        exeat.status = Exeat.Status.APPROVED
        exeat.approved_by = HouseMaster.objects.get(user=self.senior)
        exeat.save()
        return exeat


class StudentExitTests(StudentStatusTestCase):
    def test_a_request_changes_nothing_until_it_is_finalised(self):
        self.open_request()
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, Enrollment.ENROLLED)
        self.assertTrue(
            StaffNotification.objects.filter(
                user=self.admin, title__contains="to finalise"
            ).exists()
        )

    def test_transfer_keeps_history_and_frees_the_place(self):
        old_token = self.student.public_token
        enrolled = Student.objects.filter(status=Enrollment.ENROLLED)
        self.assertEqual(enrolled.count(), 1)

        status_request = self.leave()

        self.assertEqual(self.student.status, Enrollment.TRANSFERRED)
        # The same count is what a school is billed for.
        self.assertEqual(enrolled.count(), 0)
        self.assertNotEqual(self.student.public_token, old_token)
        self.assertEqual(self.student.class_group, self.class_group)
        self.assertEqual(status_request.previous_status, Enrollment.ENROLLED)
        self.assertEqual(
            status_request.placement,
            {
                "class_group": "1S1",
                "programme": "General Science",
                "house": "Unity House",
                "dormitory": "Unity Block",
                "room": "Room 1",
                "bed_number": 1,
                "residency": "Boarding",
            },
        )
        self.assertEqual(status_request.decided_by_name, "Ama Admin")
        self.assertFalse(status_request.self_decided)
        newcomer = self.make_student("STAT-002", bed_number=1)
        self.assertEqual(newcomer.bed_number, 1)
        for token in (old_token, self.student.public_token):
            response = self.client.get(
                reverse("core:public_student_exeat", args=[token])
            )
            self.assertEqual(response.status_code, 404)

    def test_withdrawal_sets_its_own_status(self):
        self.leave(Kind.WITHDRAWAL, reason=Reason.FINANCIAL)
        self.assertEqual(self.student.status, Enrollment.WITHDRAWN)

    def test_audit_entries_leave_out_the_private_reason(self):
        self.leave(
            Kind.WITHDRAWAL, reason=Reason.FINANCIAL, details="Owes a private debt"
        )
        events = AuditEvent.objects.filter(
            action=AuditEvent.Action.STUDENT_STATUS, target_id=str(self.student.pk)
        )
        self.assertEqual(events.count(), 2)
        for event in events:
            recorded = f"{event.summary}{event.before}{event.after}{event.metadata}"
            self.assertNotIn("private debt", recorded)
            self.assertNotIn("financial", recorded.lower())

    def test_finalising_your_own_request_is_marked(self):
        status_request = student_status.finalise_exit(
            self.open_request(actor=self.admin), actor=self.admin
        )
        self.assertTrue(status_request.self_decided)

    def test_a_future_leaving_date_must_arrive_first(self):
        status_request = self.open_request(effective_on=self.today + timedelta(days=1))
        with self.assertRaisesMessage(ValidationError, "on or after"):
            student_status.finalise_exit(status_request, actor=self.admin)
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, Enrollment.ENROLLED)

    def assert_blocked(self, message):
        status_request = StudentStatusRequest.objects.filter(
            student=self.student, status=Status.PENDING
        ).first() or self.open_request()
        with self.assertRaisesMessage(ValidationError, message):
            student_status.finalise_exit(status_request, actor=self.admin)
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, Enrollment.ENROLLED)

    def test_open_exeats_block_the_exit(self):
        exeat = self.make_exeat()
        self.assert_blocked("waiting for a decision")
        self.approve(exeat)
        self.assert_blocked("approved but not used")
        movement, _ = ExeatMovement.objects.get_or_create(exeat=exeat)
        movement.actual_departure = timezone.now()
        movement.save()
        self.assert_blocked("out on exeat")

    def test_a_sick_bay_visit_blocks_the_exit(self):
        visit = SickBayVisit.objects.create(student=self.student)
        self.assert_blocked("sick bay")
        visit.checked_out_at = timezone.now()
        visit.save()
        self.assertEqual(student_status.exit_blockers(self.student), [])

    def test_a_boarder_without_a_dormitory_can_leave(self):
        Student.objects.filter(pk=self.student.pk).update(
            house=None, dormitory=None, room=None, bed_number=None
        )
        self.student.refresh_from_db()
        with self.assertRaises(ValidationError):
            self.student.full_clean()
        self.leave()
        self.assertEqual(self.student.status, Enrollment.TRANSFERRED)

    def test_only_one_request_can_wait(self):
        self.open_request()
        with self.assertRaisesMessage(ValidationError, "already has a request"):
            self.open_request(Kind.WITHDRAWAL)
        with self.assertRaises(IntegrityError), transaction.atomic():
            StudentStatusRequest.objects.create(
                student=self.student,
                kind=Kind.WITHDRAWAL,
                reason=Reason.OTHER,
                effective_on=self.today,
            )

    def test_a_request_is_decided_once(self):
        status_request = self.open_request()
        student_status.finalise_exit(status_request, actor=self.admin)
        for decide in (
            lambda: student_status.finalise_exit(status_request, actor=self.admin),
            lambda: student_status.cancel_status_request(
                status_request, actor=self.admin
            ),
            lambda: student_status.reject_status_request(
                status_request, actor=self.admin, note="Late"
            ),
        ):
            with self.assertRaisesMessage(ValidationError, "already been dealt with"):
                decide()

    def test_rejecting_needs_a_reason_and_leaves_the_student(self):
        status_request = self.open_request()
        with self.assertRaisesMessage(ValidationError, "Give a reason"):
            student_status.reject_status_request(
                status_request, actor=self.admin, note=" "
            )
        student_status.reject_status_request(
            status_request, actor=self.admin, note="Wrong student"
        )
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, Enrollment.ENROLLED)
        self.open_request(Kind.WITHDRAWAL)

    def test_completed_students_have_no_request_to_make(self):
        self.student.status = Enrollment.COMPLETED
        self.assertEqual(student_status.allowed_kinds(self.student), ())


class StudentReadmissionTests(StudentStatusTestCase):
    def setUp(self):
        super().setUp()
        self.leave()

    def readmit(self, status_request=None, **overrides):
        values = {
            "class_group": self.class_group,
            "residency": Student.ResidencyStatus.BOARDING,
            "dormitory": self.dormitory,
            "room": self.room,
            "bed_number": 2,
        }
        values.update(overrides)
        student_status.finalise_readmission(
            status_request or self.open_return(), actor=self.admin, **values
        )
        self.student = Student.all_objects.get(pk=self.student.pk)

    def test_the_student_returns_on_the_same_record(self):
        left_token = self.student.public_token
        self.readmit()
        self.assertEqual(self.student.status, Enrollment.ENROLLED)
        self.assertEqual(self.student.admission_no, "STAT-001")
        self.assertEqual(self.student.bed_number, 2)
        self.assertNotEqual(self.student.public_token, left_token)
        self.assertGreater(self.student.public_token_expires_at, timezone.now())
        self.assertEqual(
            list(
                self.student.status_requests.filter(status=Status.COMPLETED)
                .order_by("created_at")
                .values_list("kind", flat=True)
            ),
            [Kind.TRANSFER_OUT, Kind.READMISSION],
        )

    def test_a_day_student_returns_without_housing(self):
        self.readmit(
            residency=Student.ResidencyStatus.DAY,
            dormitory=None,
            room=None,
            bed_number=None,
        )
        self.assertIsNone(self.student.dormitory)
        self.assertIsNone(self.student.bed_number)

    def test_a_taken_bed_is_refused(self):
        self.make_student("STAT-003", bed_number=1)
        with self.assertRaisesMessage(ValidationError, "already assigned"):
            self.readmit(bed_number=1)
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, Enrollment.TRANSFERRED)

    def test_the_enrolment_limit_still_applies(self):
        self.make_student("STAT-004")
        with patch("tenancy.entitlements.effective_quota_limit", return_value=1):
            with self.assertRaisesMessage(ValidationError, "limit of 1"):
                self.readmit()

    def test_a_return_cannot_be_dated_before_the_exit(self):
        with self.assertRaisesMessage(ValidationError, "last recorded change"):
            self.open_return(effective_on=self.today - timedelta(days=1))

    def test_an_exit_cannot_be_requested_twice(self):
        with self.assertRaisesMessage(ValidationError, "does not apply"):
            self.open_request(Kind.WITHDRAWAL)

    def test_the_campus_follows_the_new_class(self):
        north = Campus.objects.create(name="North", code="NORTH")
        south = Campus.objects.create(name="South", code="SOUTH")
        self.house.campus = south
        self.house.save()
        northern_class = ClassGroup.objects.create(
            name="1S2", programme=self.programme, campus=north
        )
        status_request = self.open_return()
        with self.assertRaisesMessage(ValidationError, "different campus"):
            self.readmit(status_request, class_group=northern_class)
        self.readmit(
            status_request,
            class_group=northern_class,
            residency=Student.ResidencyStatus.DAY,
            dormitory=None,
            room=None,
            bed_number=None,
        )
        self.assertEqual(self.student.campus, north)
        self.assertIsNone(self.student.house)


class StudentStatusPageTests(StudentStatusTestCase):
    def create_url(self):
        return reverse("core:student_status_request_create", args=[self.student.pk])

    def decide(self, status_request, **data):
        return self.client.post(
            reverse("core:student_status_request_decide", args=[status_request.pk]),
            data,
        )

    def test_the_whole_journey_through_the_pages(self):
        self.client.force_login(self.senior)
        record_url = reverse("core:student_record", args=[self.student.pk])
        self.assertContains(self.client.get(record_url), "Transfer or withdraw")
        self.assertContains(self.client.get(self.create_url()), "Last day at this school")
        data = {
            "kind": Kind.TRANSFER_OUT,
            "reason": Reason.RELOCATION,
            "effective_on": self.today.isoformat(),
        }
        response = self.client.post(self.create_url(), data)
        self.assertIn("destination_school", response.context["form"].errors)
        response = self.client.post(
            self.create_url(), {**data, "destination_school": "Aburi SHS"}
        )
        leaving = StudentStatusRequest.objects.get()
        detail_url = reverse("core:student_status_request_detail", args=[leaving.pk])
        self.assertRedirects(response, detail_url)
        self.assertNotContains(self.client.get(detail_url), "Record student as left")
        self.assertContains(self.client.get(record_url), "waiting for an administrator")
        self.assertRedirects(self.client.get(self.create_url()), detail_url)

        self.client.force_login(self.admin)
        self.assertContains(
            self.client.get(reverse("core:student_status_requests")),
            self.student.full_name,
        )
        self.assertContains(self.client.get(detail_url), "Record student as left")
        self.assertRedirects(self.decide(leaving, action="finalise"), detail_url)
        leaving.refresh_from_db()
        self.assertEqual(leaving.status, Status.COMPLETED)

        response = self.client.get(record_url)
        self.assertContains(response, "to Aburi SHS")
        self.assertContains(response, "Re-admit")
        edit_url = reverse("core:student_edit", args=[self.student.pk])
        self.assertNotContains(response, edit_url)

        registry = reverse("core:student_registry")
        response = self.client.get(registry)
        self.assertNotIn(self.student, response.context["students_page"].object_list)
        response = self.client.get(registry, {"status": Enrollment.TRANSFERRED})
        self.assertIn(self.student, response.context["students_page"].object_list)
        self.assertNotContains(response, edit_url)

        self.client.post(
            self.create_url(),
            {
                "kind": Kind.READMISSION,
                "reason": Reason.RETURNING,
                "effective_on": self.today.isoformat(),
            },
        )
        returning = StudentStatusRequest.objects.get(kind=Kind.READMISSION)
        placement = {
            "action": "finalise",
            "class_group": self.class_group.pk,
            "residency": Student.ResidencyStatus.BOARDING,
        }
        response = self.decide(returning, **placement)
        self.assertIn("dormitory", response.context["placement_form"].errors)
        self.make_student("STAT-005", bed_number=1)
        placement["room"] = self.room.pk
        response = self.decide(returning, **placement, bed_number=1)
        self.assertIn("bed_number", response.context["placement_form"].errors)
        response = self.decide(returning, **placement, bed_number=2)
        self.assertRedirects(response, record_url)
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, Enrollment.ENROLLED)
        self.assertEqual(self.student.house, self.house)

    def test_only_administrators_finalise_or_reject(self):
        status_request = self.open_request()
        self.client.force_login(self.senior)
        for action in ("finalise", "reject"):
            response = self.decide(status_request, action=action, note="x")
            self.assertEqual(response.status_code, 403)
        status_request.refresh_from_db()
        self.assertEqual(status_request.status, Status.PENDING)

    def test_only_the_requester_or_an_administrator_cancels(self):
        status_request = self.open_request()
        other = create_staff("status-other", role=StaffRole.DOMESTIC_HEAD)
        self.client.force_login(other)
        self.assertEqual(
            self.decide(status_request, action="cancel").status_code, 403
        )
        self.client.force_login(self.senior)
        self.decide(status_request, action="cancel")
        status_request.refresh_from_db()
        self.assertEqual(status_request.status, Status.CANCELLED)

    def test_house_staff_cannot_open_the_pages(self):
        housemaster = create_staff(
            "status-hm", role=StaffRole.HOUSEMASTER, house=self.house
        )
        status_request = self.open_request()
        self.client.force_login(housemaster)
        for url in (
            reverse("core:student_status_requests"),
            reverse("core:student_status_request_detail", args=[status_request.pk]),
            self.create_url(),
        ):
            self.assertEqual(self.client.get(url).status_code, 302)
        response = self.client.get(
            reverse("core:student_record", args=[self.student.pk])
        )
        self.assertNotContains(response, "status-request")

    def test_staff_see_only_their_own_campus(self):
        north = Campus.objects.create(name="North", code="NORTH")
        south = Campus.objects.create(name="South", code="SOUTH")
        Student.objects.filter(pk=self.student.pk).update(campus=north)
        status_request = self.open_request()
        self.senior.profile.campus = south
        self.senior.profile.save()
        self.client.force_login(self.senior)
        detail_url = reverse(
            "core:student_status_request_detail", args=[status_request.pk]
        )
        self.assertEqual(self.client.get(detail_url).status_code, 404)
        self.assertEqual(self.client.get(self.create_url()).status_code, 404)
        self.assertEqual(
            self.decide(status_request, action="cancel").status_code, 404
        )
        self.assertNotContains(
            self.client.get(reverse("core:student_status_requests")),
            self.student.full_name,
        )

    def test_blockers_are_explained_and_stop_the_button(self):
        self.make_exeat()
        status_request = self.open_request()
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("core:student_status_request_detail", args=[status_request.pk])
        )
        self.assertContains(response, "Settle this before finalising")
        self.decide(status_request, action="finalise")
        status_request.refresh_from_db()
        self.assertEqual(status_request.status, Status.PENDING)

    def test_house_and_class_staff_are_told(self):
        housemaster = create_staff(
            "status-hm2", role=StaffRole.HOUSEMASTER, house=self.house
        )
        self.leave()
        notice = StaffNotification.objects.get(user=housemaster)
        self.assertIn("Transferred", notice.message)
        self.assertNotIn("Family moved", notice.message)


class StudentStatusAdminTests(StudentStatusTestCase):
    def test_admin_cannot_set_or_undo_a_leaver_status(self):
        form = admin_site._registry[Student].form(instance=self.student)
        offered = {value for value, _label in form.fields["status"].choices}
        self.assertFalse(offered & {"Transferred", "Withdrawn", "Completed"})
        self.assertIn("Enrolled", offered)
        self.leave()
        form = admin_site._registry[Student].form(instance=self.student)
        self.assertTrue(form.fields["status"].disabled)

    def test_admin_can_still_open_a_student_who_has_left(self):
        self.leave()
        request = RequestFactory().get("/")
        request.user = get_user_model().objects.create_superuser("status-root")
        response = admin_site._registry[Student].change_view(
            request, str(self.student.pk)
        )
        response.render()
        self.assertContains(response, self.student.full_name)


class TransferInTests(StudentStatusTestCase):
    def form(self, **overrides):
        return AdmissionApplicationForm(
            {
                "applicant_full_name": "Kofi Transfer",
                "applicant_gender": Student.Gender.MALE,
                "programme": str(self.programme.pk),
                "academic_year": str(AcademicYear.objects.get().pk),
                "guardian_full_name": "Esi Transfer",
                "guardian_phone_number": "0240000001",
                **overrides,
            }
        )

    def test_a_transfer_needs_the_previous_school(self):
        self.assertIn("previous_school", self.form(entry_type="transfer").errors)
        form = self.form(
            entry_type="transfer", previous_school="Osu Presby", previous_class="SHS 1"
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().previous_school, "Osu Presby")

    def test_a_new_student_keeps_no_previous_school(self):
        form = self.form(previous_school="Left over", previous_class="Left over")
        self.assertTrue(form.is_valid(), form.errors)
        application = form.save()
        self.assertEqual(application.entry_type, AdmissionApplication.EntryType.NEW)
        self.assertEqual(application.previous_school, "")
        self.assertEqual(application.previous_class, "")

    def test_the_pages_show_the_transfer(self):
        application = self.form(
            entry_type="transfer", previous_school="Osu Presby"
        ).save()
        self.client.force_login(self.admin)
        self.assertContains(
            self.client.get(reverse("core:admission_create")), "data-transfer-field"
        )
        self.assertContains(
            self.client.get(reverse("core:admission_detail", args=[application.pk])),
            "Osu Presby",
        )

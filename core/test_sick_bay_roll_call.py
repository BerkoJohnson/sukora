import json
from datetime import datetime, time, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import (
    auth,
    create_house,
    create_school,
    create_staff,
    create_student,
    login,
    token_from,
)
from core.models import (
    AuditEvent,
    Campus,
    Exeat,
    ExeatMovement,
    RollCallCorrection,
    RollCallEntry,
    RollCallSession,
    SickBayVisit,
    StaffRole,
    Student,
    UserProfile,
)
from core.permissions import sick_bay_cover_gap
from core.services.roll_call import (
    complete_roll_call_session,
    create_roll_call_session,
    update_entry_status,
)
from core.services.roll_call_corrections import (
    request_roll_call_correction,
    review_roll_call_correction,
)


class MedicalLeadWarningTests(TestCase):
    """Administrators learn when nobody can look after the sick bay (D35)."""

    NO_LEAD = "No Medical Lead:"
    CAMPUS_GAP = "No Medical Lead for some students:"

    def setUp(self):
        create_school()
        self.north = Campus.objects.create(name="North", code="N")
        self.south = Campus.objects.create(name="South", code="S")
        self.admin = create_staff("warning-admin", role=StaffRole.ADMIN)
        self.student = create_student("WARN-1", house=create_house("Warning House"))

    def check_in(self, campus=None, house_campus=None):
        Student.objects.filter(pk=self.student.pk).update(campus=campus)
        type(self.student.house).objects.filter(pk=self.student.house_id).update(
            campus=house_campus
        )
        SickBayVisit.objects.create(student=self.student)

    def lead(self, name="lead", campus=None, **fields):
        user = create_staff(name, role=StaffRole.MEDICAL, **fields)
        UserProfile.objects.filter(user=user).update(campus=campus)
        return user

    def home(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 200)
        return response

    def assertNoWarning(self):
        response = self.home()
        self.assertNotContains(response, self.NO_LEAD)
        self.assertNotContains(response, self.CAMPUS_GAP)

    def test_warning_counts_students_and_goes_once_a_lead_is_added(self):
        self.assertContains(self.home(), self.NO_LEAD)
        self.assertNotContains(self.home(), "still checked in")
        self.check_in()
        self.assertContains(self.home(), "1 student is still checked in.")
        self.lead()
        self.assertNoWarning()

    def test_inactive_and_owner_accounts_are_not_medical_leads(self):
        self.lead("left-school", is_active=False)
        owner = self.lead("owner")
        get_user_model().objects.filter(pk=owner.pk).update(is_superuser=True)
        self.assertContains(self.home(), self.NO_LEAD)

    def test_a_lead_for_another_campus_does_not_cover_the_student(self):
        self.lead(campus=self.north)
        self.assertNoWarning()
        self.check_in(campus=self.south)
        response = self.home()
        self.assertContains(response, self.CAMPUS_GAP)
        self.assertContains(response, "1 student is checked in")
        self.assertNotContains(response, self.NO_LEAD)
        self.lead("south-lead", campus=self.south)
        self.assertNoWarning()

    def test_a_student_takes_the_campus_of_their_house(self):
        self.lead(campus=self.north)
        self.check_in(house_campus=self.north)
        self.assertNoWarning()
        type(self.student.house).objects.update(campus=None)
        self.assertContains(self.home(), self.CAMPUS_GAP)

    def test_no_warning_without_the_sick_bay_feature(self):
        with patch("core.permissions.feature_enabled", return_value=False):
            self.assertIsNone(sick_bay_cover_gap(1))

    def test_other_staff_do_not_see_the_warning(self):
        user = create_staff("warning-senior", role=StaffRole.SENIOR_HOUSEMASTER, senior=True)
        self.client.force_login(user)
        response = self.client.get(reverse("core:dashboard"), follow=True)
        self.assertNotContains(response, self.NO_LEAD)


class SickBayRollCallTests(TestCase):
    def setUp(self):
        create_school()
        self.house = create_house("Sick Bay House")
        self.student = create_student(
            "SICK-001",
            full_name="Ama Mensah",
            house=self.house,
        )
        self.other_student = create_student(
            "SICK-002",
            full_name="Kofi Boateng",
            house=self.house,
            dormitory=self.student.dormitory,
        )
        self.medical = create_staff("sick-bay-medical", role=StaffRole.MEDICAL)
        self.housemaster = create_staff(
            "sick-bay-housemaster",
            role=StaffRole.HOUSEMASTER,
            house=self.house,
        )
        self.admin = create_staff("sick-bay-admin", role=StaffRole.ADMIN)
        self.domestic = create_staff(
            "sick-bay-domestic", role=StaffRole.DOMESTIC_HEAD
        )
        self.senior = create_staff(
            "sick-bay-senior",
            role=StaffRole.SENIOR_HOUSEMASTER,
            senior=True,
        )
        self.tutor = create_staff(
            "sick-bay-tutor",
            role=StaffRole.HOUSE_TUTOR,
            house=self.house,
        )
        self.gate = create_staff("sick-bay-gate", role=StaffRole.GATE_OFFICER)
        self.teacher = create_staff("sick-bay-teacher", role=StaffRole.TEACHER)
        self.form_master = create_staff(
            "sick-bay-form-master",
            role=StaffRole.FORM_MASTER,
        )
        self.staff_by_role = {
            StaffRole.ADMIN: self.admin,
            StaffRole.DOMESTIC_HEAD: self.domestic,
            StaffRole.SENIOR_HOUSEMASTER: self.senior,
            StaffRole.HOUSEMASTER: self.housemaster,
            StaffRole.HOUSE_TUTOR: self.tutor,
            StaffRole.MEDICAL: self.medical,
            StaffRole.GATE_OFFICER: self.gate,
            StaffRole.TEACHER: self.teacher,
            StaffRole.FORM_MASTER: self.form_master,
        }
        self._api_tokens = {}

    def _api_token(self, user):
        if user.username not in self._api_tokens:
            response = login(self.client, user.username)
            self.assertEqual(response.status_code, 200, response.content)
            self._api_tokens[user.username] = token_from(response)
        return self._api_tokens[user.username]

    def _api_get(self, user, path):
        return self.client.get(path, **auth(self._api_token(user)))

    def _api_post(self, user, path, payload=None):
        return self.client.post(
            path,
            data=json.dumps(payload or {}),
            content_type="application/json",
            **auth(self._api_token(user)),
        )

    def start_roll_call(self):
        return create_roll_call_session(
            house=self.house,
            dormitory=self.student.dormitory,
            session_type=RollCallSession.SessionType.EVENING,
            conducted_by=self.housemaster.housemaster,
            created_by=self.housemaster,
        )

    def test_visit_open_before_roll_call_is_prefilled_as_infirmary(self):
        SickBayVisit.objects.create(
            student=self.student,
            checked_in_by=self.medical,
        )

        session = self.start_roll_call()
        entry = session.entries.get(student=self.student)

        self.assertEqual(entry.status, RollCallEntry.Status.INFIRMARY)
        self.assertEqual(entry.status_source, RollCallEntry.StatusSource.SICK_BAY)

    def test_sick_bay_check_in_marks_open_roll_call_and_check_out_allows_present(self):
        session = self.start_roll_call()
        self.client.force_login(self.medical)

        response = self.client.post(
            reverse("core:sick_bay_visits"),
            {"student": str(self.student.pk), "notes": "Resting"},
        )

        self.assertRedirects(response, reverse("core:sick_bay_visits"))
        visit = SickBayVisit.objects.get(student=self.student)
        entry = session.entries.get(student=self.student)
        self.assertIsNone(visit.checked_out_at)
        self.assertEqual(entry.status, RollCallEntry.Status.INFIRMARY)
        self.assertEqual(entry.status_source, RollCallEntry.StatusSource.SICK_BAY)
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.SICK_BAY_CHECKIN,
                target_id=visit.pk,
                actor=self.medical,
            ).exists()
        )

        with self.assertRaisesMessage(ValueError, "open sick-bay visit"):
            update_entry_status(
                entry,
                RollCallEntry.Status.PRESENT,
                updated_by=self.housemaster,
            )

        response = self.client.post(
            reverse("core:sick_bay_visit_checkout", args=[visit.pk])
        )
        self.assertRedirects(response, reverse("core:sick_bay_visits"))
        visit.refresh_from_db()
        self.assertIsNotNone(visit.checked_out_at)
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.SICK_BAY_CHECKOUT,
                target_id=visit.pk,
                actor=self.medical,
            ).exists()
        )
        entry.refresh_from_db()
        update_entry_status(
            entry,
            RollCallEntry.Status.PRESENT,
            updated_by=self.housemaster,
        )
        self.assertEqual(entry.status, RollCallEntry.Status.PRESENT)

    def test_active_gate_exeat_is_marked_and_cannot_be_overridden_as_present(self):
        now = timezone.now()
        departure = timezone.make_aware(
            datetime.combine(timezone.localdate(), time(8, 0))
        )
        exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=departure,
            expected_return=departure + timedelta(hours=2),
            destination="Town",
            reason="Approved visit",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster.housemaster,
        )
        ExeatMovement.objects.create(
            exeat=exeat,
            actual_departure=now - timezone.timedelta(hours=1),
        )
        unused_exeat = Exeat.objects.create(
            student=self.other_student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=departure,
            expected_return=departure + timedelta(hours=2),
            destination="Town",
            reason="Approved but unused",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster.housemaster,
        )

        session = self.start_roll_call()

        departed_entry = session.entries.get(student=self.student)
        unused_entry = session.entries.get(student=self.other_student)
        self.assertEqual(departed_entry.status, RollCallEntry.Status.ON_EXEAT)
        self.assertEqual(unused_entry.status, RollCallEntry.Status.UNMARKED)
        self.assertTrue(unused_exeat.is_active)
        with self.assertRaisesMessage(ValueError, "unreturned gate exeat"):
            update_entry_status(
                departed_entry,
                RollCallEntry.Status.PRESENT,
                updated_by=self.housemaster,
            )

    def test_open_visit_cannot_be_recorded_twice(self):
        self.client.force_login(self.medical)
        first = self.client.post(
            reverse("core:sick_bay_visits"),
            {"student": str(self.student.pk)},
        )
        self.assertRedirects(first, reverse("core:sick_bay_visits"))

        duplicate = self.client.post(
            reverse("core:sick_bay_visits"),
            {"student": str(self.student.pk)},
        )

        self.assertEqual(duplicate.status_code, 200)
        self.assertContains(duplicate, "already has an open sick-bay visit")
        self.assertEqual(SickBayVisit.objects.filter(student=self.student).count(), 1)

    def owner(self, role):
        """An owner (superuser) account that also has a staff role."""
        user = create_staff(f"sick-bay-owner-{role.lower()}", role=role)
        get_user_model().objects.filter(pk=user.pk).update(is_superuser=True)
        user.refresh_from_db()
        return user

    def test_only_the_medical_lead_can_use_the_sick_bay(self):
        visit = SickBayVisit.objects.create(
            student=self.student, checked_in_by=self.medical, notes="Private note"
        )
        page = reverse("core:sick_bay_visits")
        requests = (
            ("get", page, {}),
            ("post", page, {"student": str(self.other_student.pk)}),
            ("post", reverse("core:sick_bay_visit_checkout", args=[visit.pk]), {}),
        )
        search = {"q": "Ama", "mode": "sick_bay"}
        headmaster = create_staff("sick-bay-head", role=StaffRole.HEADMASTER)
        staff = {
            "administrator": (self.admin, 302),
            "headmaster": (headmaster, 302),
            "housemaster": (self.housemaster, 302),
            "owner": (self.owner(StaffRole.ADMIN), 403),
            "owner with the medical role": (self.owner(StaffRole.MEDICAL), 403),
        }
        for name, (user, status) in staff.items():
            self.client.force_login(user)
            for method, url, data in requests:
                with self.subTest(name, method=method, url=url):
                    response = getattr(self.client, method)(url, data)
                    self.assertEqual(response.status_code, status)
                    if status == 302:
                        self.assertEqual(response.url, reverse("core:dashboard"))
            with self.subTest(name, url="search"):
                found = self.client.get(reverse("core:student_search"), search)
                self.assertEqual(found.status_code, 403)
        visit.refresh_from_db()
        self.assertIsNone(visit.checked_out_at)
        self.assertEqual(SickBayVisit.objects.count(), 1)

        self.client.force_login(self.medical)
        self.assertContains(self.client.get(page), "Private note")
        self.assertRedirects(self.client.post(requests[2][1]), page)
        visit.refresh_from_db()
        self.assertEqual(visit.checked_out_by, self.medical)

    def test_administrators_see_the_number_but_no_link(self):
        SickBayVisit.objects.create(
            student=self.student, checked_in_by=self.medical, notes="Private note"
        )
        headmaster = create_staff("sick-bay-head", role=StaffRole.HEADMASTER)
        for user in (self.admin, headmaster, self.owner(StaffRole.ADMIN)):
            self.client.force_login(user)
            for name in ("dashboard", "roll_call_sessions"):
                with self.subTest(user=user.username, page=name):
                    page = self.client.get(reverse(f"core:{name}"))
                    self.assertEqual(page.status_code, 200)
                    self.assertNotContains(page, reverse("core:sick_bay_visits"))
                    self.assertNotContains(page, "Private note")
                    if name == "dashboard":
                        self.assertEqual(page.context["open_sick_bay_count"], 1)
                        self.assertContains(page, "In the sick bay")

    def test_an_owner_with_the_medical_role_is_not_sent_to_a_refusal(self):
        self.client.force_login(self.owner(StaffRole.MEDICAL))
        response = self.client.get(reverse("core:dashboard"), follow=True)
        self.assertEqual(response.status_code, 200)

    def test_sick_bay_page_renders_modal_and_trigger(self):
        self.client.force_login(self.medical)
        response = self.client.get(reverse("core:sick_bay_visits"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-modal-open="sick-bay-checkin-dialog"')
        self.assertContains(response, 'id="sick-bay-checkin-dialog"')
        self.assertContains(
            response,
            f'hx-get="{reverse("core:student_search")}?mode=sick_bay"',
        )

    def test_sick_bay_student_search_allows_medical_staff(self):
        self.client.force_login(self.medical)
        response = self.client.get(
            reverse("core:student_search"),
            {"q": "Ama", "mode": "sick_bay"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.student.full_name)
        self.assertContains(response, self.student.admission_no)

    def test_a_day_student_can_be_checked_in(self):
        day_student = create_student(
            "SICK-DAY",
            full_name="Esi Day",
            residency=Student.ResidencyStatus.DAY,
        )
        self.client.force_login(self.medical)
        found = self.client.get(
            reverse("core:student_search"), {"q": "Esi", "mode": "sick_bay"}
        )
        self.assertContains(found, "selectStudent(")
        self.assertNotContains(found, "Ineligible")

        page = reverse("core:sick_bay_visits")
        self.assertRedirects(
            self.client.post(page, {"student": str(day_student.pk)}), page
        )
        self.assertTrue(SickBayVisit.objects.filter(student=day_student).exists())

    def test_sick_bay_student_search_rejects_unauthorized_staff(self):
        self.client.force_login(self.housemaster)
        response = self.client.get(
            reverse("core:student_search"),
            {"q": "Ama", "mode": "sick_bay"},
        )

        self.assertEqual(response.status_code, 403)

    def test_open_visit_duplicate_auto_opens_modal(self):
        self.client.force_login(self.medical)
        self.client.post(
            reverse("core:sick_bay_visits"),
            {"student": str(self.student.pk)},
        )

        duplicate = self.client.post(
            reverse("core:sick_bay_visits"),
            {"student": str(self.student.pk)},
        )

        self.assertEqual(duplicate.status_code, 200)
        self.assertContains(duplicate, "data-modal-auto-open")
        self.assertEqual(duplicate.context["selected_student"], self.student)
        self.assertContains(duplicate, "This student already has an open sick-bay visit.")

    def test_sick_bay_checkout_resets_auto_infirmary_but_preserves_staff_mark(self):
        session = self.start_roll_call()
        self.client.force_login(self.medical)
        self.client.post(
            reverse("core:sick_bay_visits"),
            {"student": str(self.student.pk), "notes": "Fever"},
        )
        visit = SickBayVisit.objects.get(student=self.student)
        auto_entry = session.entries.get(student=self.student)
        self.assertEqual(auto_entry.status, RollCallEntry.Status.INFIRMARY)
        self.assertEqual(auto_entry.status_source, RollCallEntry.StatusSource.SICK_BAY)

        manual_entry = session.entries.get(student=self.other_student)
        update_entry_status(
            manual_entry,
            RollCallEntry.Status.INFIRMARY,
            remarks="Housemaster confirmed infirmary",
            updated_by=self.housemaster,
        )
        SickBayVisit.objects.create(
            student=self.other_student,
            checked_in_by=self.medical,
        )
        other_visit = SickBayVisit.objects.get(student=self.other_student)

        self.client.post(reverse("core:sick_bay_visit_checkout", args=[visit.pk]))
        self.client.post(reverse("core:sick_bay_visit_checkout", args=[other_visit.pk]))

        auto_entry.refresh_from_db()
        manual_entry.refresh_from_db()
        self.assertEqual(auto_entry.status, RollCallEntry.Status.UNMARKED)
        self.assertEqual(auto_entry.status_source, RollCallEntry.StatusSource.STAFF)
        self.assertEqual(manual_entry.status, RollCallEntry.Status.INFIRMARY)
        self.assertEqual(manual_entry.status_source, RollCallEntry.StatusSource.STAFF)

    def test_expired_unswept_roll_call_is_skipped_by_sick_bay_reconciliation(self):
        session = self.start_roll_call()
        RollCallSession.objects.filter(pk=session.pk).update(
            created_at=timezone.now() - timedelta(hours=2)
        )
        self.client.force_login(self.medical)
        self.client.post(
            reverse("core:sick_bay_visits"),
            {"student": str(self.student.pk), "notes": "Resting"},
        )
        entry = session.entries.get(student=self.student)
        self.assertEqual(entry.status, RollCallEntry.Status.UNMARKED)

    def test_web_and_api_permission_matrix_for_boarding_exeat_gate_and_care(self):
        web_matrix = {
            "core:roll_call_sessions": {
                StaffRole.ADMIN,
                StaffRole.DOMESTIC_HEAD,
                StaffRole.SENIOR_HOUSEMASTER,
                StaffRole.HOUSEMASTER,
                StaffRole.HOUSE_TUTOR,
            },
            "core:exeat_list": set(self.staff_by_role) - {StaffRole.GATE_OFFICER},
            "core:gate_security": {
                StaffRole.ADMIN,
                StaffRole.GATE_OFFICER,
            },
            "core:roll_call_corrections": {
                StaffRole.ADMIN,
                StaffRole.DOMESTIC_HEAD,
                StaffRole.SENIOR_HOUSEMASTER,
                StaffRole.HOUSEMASTER,
            },
            "core:sick_bay_visits": {StaffRole.MEDICAL},
        }
        for route_name, allowed_roles in web_matrix.items():
            for role, user in self.staff_by_role.items():
                with self.subTest(surface="web", route=route_name, role=role):
                    self.client.force_login(user)
                    response = self.client.get(reverse(route_name))
                    if role in allowed_roles:
                        self.assertEqual(response.status_code, 200)
                    else:
                        self.assertIn(response.status_code, (302, 403))

        api_matrix = {
            "/api/v1/roll-call/sessions/": {
                StaffRole.ADMIN,
                StaffRole.DOMESTIC_HEAD,
                StaffRole.SENIOR_HOUSEMASTER,
                StaffRole.HOUSEMASTER,
                StaffRole.HOUSE_TUTOR,
            },
            "/api/v1/exeats/": set(self.staff_by_role) - {StaffRole.GATE_OFFICER},
            "/api/v1/gate/overview/": {
                StaffRole.ADMIN,
                StaffRole.GATE_OFFICER,
            },
            "/api/v1/roll-call/corrections/": {
                StaffRole.ADMIN,
                StaffRole.DOMESTIC_HEAD,
                StaffRole.SENIOR_HOUSEMASTER,
                StaffRole.HOUSEMASTER,
            },
            "/api/v1/sick-bay/": {StaffRole.MEDICAL},
        }
        for path, allowed_roles in api_matrix.items():
            for role, user in self.staff_by_role.items():
                with self.subTest(surface="api", path=path, role=role):
                    response = self._api_get(user, path)
                    expected = 200 if role in allowed_roles else 403
                    self.assertEqual(
                        response.status_code,
                        expected,
                        response.content,
                    )

    def test_sick_bay_api_mutations_are_medical_only_and_reconcile_roll_call(self):
        session = self.start_roll_call()
        refused = [
            user
            for role, user in self.staff_by_role.items()
            if role != StaffRole.MEDICAL
        ] + [
            create_staff("sick-bay-head", role=StaffRole.HEADMASTER),
            self.owner(StaffRole.ADMIN),
            self.owner(StaffRole.MEDICAL),
        ]
        for user in refused:
            with self.subTest(user=user.username):
                listed = self._api_get(user, "/api/v1/sick-bay/")
                self.assertEqual(listed.status_code, 403, listed.content)
                response = self._api_post(
                    user,
                    "/api/v1/sick-bay/",
                    {"student_id": str(self.student.pk)},
                )
                self.assertEqual(response.status_code, 403, response.content)

        clinical_fields = self._api_post(
            self.medical,
            "/api/v1/sick-bay/",
            {
                "student_id": str(self.student.pk),
                "diagnosis": "not permitted",
                "medication": "not permitted",
            },
        )
        self.assertEqual(clinical_fields.status_code, 400, clinical_fields.content)
        self.assertEqual(
            clinical_fields.json()["error"]["code"],
            "clinical_fields_unavailable",
        )
        self.assertFalse(SickBayVisit.objects.exists())

        checkin = self._api_post(
            self.medical,
            "/api/v1/sick-bay/",
            {"student_id": str(self.student.pk), "notes": "Resting"},
        )
        self.assertEqual(checkin.status_code, 201, checkin.content)
        self.assertEqual(checkin.json()["data"]["notes"], "Resting")
        self.assertNotIn("diagnosis", checkin.json()["data"])
        self.assertNotIn("medication", checkin.json()["data"])

        checkout = f"/api/v1/sick-bay/{checkin.json()['data']['id']}/checkout/"
        for user in refused:
            with self.subTest(user=user.username, action="check out"):
                response = self._api_post(user, checkout)
                self.assertEqual(response.status_code, 403, response.content)

        entry = session.entries.get(student=self.student)
        self.assertEqual(entry.status, RollCallEntry.Status.INFIRMARY)
        self.assertEqual(entry.status_source, RollCallEntry.StatusSource.SICK_BAY)
        self.assertEqual(self._api_post(self.medical, checkout).status_code, 200)
        entry.refresh_from_db()
        self.assertEqual(entry.status, RollCallEntry.Status.UNMARKED)
        self.assertEqual(entry.status_source, RollCallEntry.StatusSource.STAFF)

    def test_pending_web_queue_shows_second_approval_and_requester_can_cancel(self):
        session = self.start_roll_call()
        for entry in session.entries.all():
            update_entry_status(
                entry,
                RollCallEntry.Status.PRESENT,
                updated_by=self.housemaster,
            )
        complete_roll_call_session(session)
        entry = session.entries.get(student=self.student)
        correction = request_roll_call_correction(
            entry,
            requested_status=RollCallEntry.Status.ABSENT,
            reason="Attendance record was entered incorrectly.",
            evidence="Dormitory register verified.",
            actor=self.housemaster,
        )
        review_roll_call_correction(
            correction,
            reviewer=self.senior,
            approve=True,
        )
        correction.refresh_from_db()
        self.assertEqual(
            correction.status,
            RollCallCorrection.Status.AWAITING_SECOND_APPROVAL,
        )

        self.client.force_login(self.admin)
        queue = self.client.get(reverse("core:roll_call_corrections"))
        self.assertEqual(queue.status_code, 200)
        self.assertIn(correction, queue.context["pending_corrections"])
        self.assertContains(queue, "Awaiting 2nd approval")

        self.client.force_login(self.housemaster)
        detail_url = reverse(
            "core:roll_call_correction_review",
            args=[correction.pk],
        )
        detail = self.client.get(detail_url)
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "First approver")
        self.assertContains(detail, self.senior.username)

        cancelled = self.client.post(
            reverse("core:roll_call_correction_cancel", args=[correction.pk]),
            {"reason": "The original source record has been verified."},
        )

        self.assertRedirects(cancelled, detail_url)
        correction.refresh_from_db()
        self.assertEqual(correction.status, RollCallCorrection.Status.CANCELLED)
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.ROLL_CALL_CORRECTION_CANCELLED,
                target_id=correction.pk,
            ).exists()
        )

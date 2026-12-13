from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import auth, login, token_from
from core.models import (
    ClassGroup,
    Dormitory,
    DormitoryCapacityException,
    Exeat,
    ExeatReview,
    Guardian,
    House,
    HouseMaster,
    Programme,
    RollCallSession,
    SickBayVisit,
    StaffRole,
    Student,
    UserProfile,
)
from core.permissions import get_available_workspaces
from core.testing import create_active_calendar

User = get_user_model()


class DomesticAndSeniorHousemasterSeparationTests(TestCase):
    def setUp(self):
        cache.clear()
        _, self.term = create_active_calendar()

        self.house = House.objects.create(name="Aggrey House")
        self.other_house = House.objects.create(name="Guggisberg House")
        self.dorm = Dormitory.objects.create(
            house=self.house,
            name="Aggrey Annex",
            gender=Dormitory.GenderBlock.MALE,
            capacity=40,
        )
        self.programme = Programme.objects.create(name="General Science", code="SCI")
        self.class_group = ClassGroup.objects.create(
            name="SHS 2 Science A",
            programme=self.programme,
        )
        self.other_class_group = ClassGroup.objects.create(
            name="SHS 2 Science B",
            programme=self.programme,
        )
        self.guardian = Guardian.objects.create(
            full_name="Kojo Mensah",
            phone_number="+233201234567",
        )
        self.boarder = Student.objects.create(
            admission_no="ST-2026-001",
            index_number="IDX-001",
            full_name="Kwame Mensah",
            gender=Student.Gender.MALE,
            date_of_birth=date(2009, 5, 14),
            residency=Student.ResidencyStatus.BOARDING,
            programme=self.programme,
            class_group=self.class_group,
            house=self.house,
            dormitory=self.dorm,
            guardian=self.guardian,
            status=Student.EnrollmentStatus.ENROLLED,
        )

        self.admin_user = self._create_staff_user("sys_admin", StaffRole.ADMIN)
        self.domestic_head_user = self._create_staff_user(
            "domestic_head", StaffRole.DOMESTIC_HEAD
        )
        self.shm_user = self._create_staff_user(
            "senior_hm", StaffRole.SENIOR_HOUSEMASTER
        )
        self.housemaster_user = self._create_staff_user(
            "hm_aggrey", StaffRole.HOUSEMASTER, house=self.house
        )

    def _create_staff_user(self, username, role, house=None):
        user = User.objects.create_user(
            username=username,
            password="Password123!",
            first_name=role.title(),
            last_name="Officer",
        )
        UserProfile.objects.update_or_create(
            user=user,
            defaults={
                "role": role,
                "phone_number": "+233240000001",
            },
        )
        if house is not None:
            HouseMaster.objects.create(
                user=user,
                house=house,
                full_name=f"{username} name",
                staff_id=f"STF-{username}",
                phone_number="+233240000002",
            )
        return user

    def test_three_distinct_dashboards_and_workspaces(self):
        # 1. Admin lands on Whole-School Executive Dashboard
        self.client.force_login(self.admin_user)
        admin_resp = self.client.get(reverse("core:dashboard"))
        self.assertEqual(admin_resp.status_code, 200)
        self.assertTemplateUsed(admin_resp, "core/index.html")
        self.assertContains(admin_resp, "Whole-School Executive Overview")
        self.assertContains(admin_resp, "Register Student")

        # 2. Domestic Head gets domestic_head workspace and redirects to /domestic/
        domestic_ws = get_available_workspaces(self.domestic_head_user)
        self.assertEqual([w["key"] for w in domestic_ws], ["domestic_head"])
        self.client.force_login(self.domestic_head_user)
        redirect_resp = self.client.get(reverse("core:dashboard"))
        self.assertRedirects(redirect_resp, reverse("core:domestic_head_dashboard"))

        # Add active exception, override review, boarding sick bay for metric assertions
        DormitoryCapacityException.objects.create(
            dormitory=self.dorm,
            approved_by=self.domestic_head_user,
            additional_capacity=2,
            reason="Overflow cohort",
            starts_at=timezone.now() - timedelta(hours=1),
            ends_at=timezone.now() + timedelta(days=5),
        )
        emergency_exeat = Exeat.objects.create(
            student=self.boarder,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.EMERGENCY,
            reason="Family urgent",
            destination="Accra",
            expected_departure=timezone.now(),
            expected_return=timezone.now() + timedelta(days=1),
            status=Exeat.Status.APPROVED,
            is_emergency_override=True,
            policy_override_reason="Urgent family emergency",
            approved_by=self.housemaster_user.housemaster,
            created_by=self.housemaster_user,
        )
        ExeatReview.objects.create(
            exeat=emergency_exeat,
            review_type=ExeatReview.ReviewType.EMERGENCY_OVERRIDE,
            reason="Urgent family emergency",
            authorized_by=self.housemaster_user,
            due_at=timezone.now() + timedelta(hours=12),
            status=ExeatReview.Status.PENDING,
        )
        SickBayVisit.objects.create(
            student=self.boarder,
            checked_in_by=self.admin_user,
            notes="Fever check",
        )
        domestic_resp = self.client.get(reverse("core:domestic_head_dashboard"))
        self.assertEqual(domestic_resp.status_code, 200)
        self.assertTemplateUsed(domestic_resp, "core/domestic_head_dashboard.html")
        self.assertContains(domestic_resp, "Domestic &amp; Boarding Welfare Hub")
        self.assertContains(domestic_resp, "House-by-House Occupancy")
        self.assertContains(domestic_resp, "Aggrey House")
        self.assertEqual(domestic_resp.context["active_capacity_exceptions_count"], 1)
        self.assertEqual(domestic_resp.context["pending_exeat_reviews_count"], 1)
        self.assertEqual(domestic_resp.context["open_boarding_sick_bay_count"], 1)

        # 3. Senior Housemaster stays in boarding workspace with daily operations dashboard
        shm_ws = get_available_workspaces(self.shm_user)
        self.assertEqual([w["key"] for w in shm_ws], ["boarding"])
        RollCallSession.objects.create(
            house=self.house,
            dormitory=self.dorm,
            academic_term=self.term,
            session_type=RollCallSession.SessionType.EVENING,
            date=timezone.localdate(),
            status=RollCallSession.Status.COMPLETED,
        )
        self.client.force_login(self.shm_user)
        shm_resp = self.client.get(reverse("core:dashboard"))
        self.assertEqual(shm_resp.status_code, 200)
        self.assertTemplateUsed(shm_resp, "core/senior_housemaster_dashboard.html")
        self.assertContains(shm_resp, "Dormitory &amp; House Operations")
        self.assertContains(shm_resp, "Roll Call Muster")
        self.assertNotContains(shm_resp, "Register Student")
        self.assertNotContains(shm_resp, "Dormitory Staff Accounts")
        self.assertEqual(shm_resp.context["today_roll_calls_completed"], 1)

    def test_student_registry_add_blocked_update_allowed_for_domestic_head_and_shm(self):
        create_payload = {
            "admission_no": "ST-2026-999",
            "index_number": "IDX-999",
            "full_name": "New Student",
            "gender": Student.Gender.MALE,
            "residency": Student.ResidencyStatus.BOARDING,
            "programme": str(self.programme.pk),
            "class_group": str(self.class_group.pk),
            "status": Student.EnrollmentStatus.ENROLLED,
        }
        for user in (self.domestic_head_user, self.shm_user):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(
                    self.client.get(reverse("core:student_registry")).status_code, 200
                )
                self.assertEqual(
                    self.client.get(
                        reverse("core:student_record", args=(self.boarder.pk,))
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.get(reverse("core:student_create")).status_code, 403
                )
                self.assertEqual(
                    self.client.post(
                        reverse("core:student_create"), data=create_payload
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.client.get(reverse("core:student_import")).status_code, 302
                )
                self.assertEqual(
                    self.client.get(reverse("core:student_promotion")).status_code, 302
                )
                self.assertEqual(
                    self.client.get(
                        reverse("core:student_id_card", args=(self.boarder.pk,))
                    ).status_code,
                    302,
                )

                edit_url = reverse("core:student_edit", args=(self.boarder.pk,))
                edit_get = self.client.get(edit_url)
                self.assertEqual(edit_get.status_code, 200)
                self.assertTrue(edit_get.context["form"].fields["class_group"].disabled)

                edit_post = self.client.post(
                    edit_url,
                    data={
                        "admission_no": self.boarder.admission_no,
                        "index_number": self.boarder.index_number,
                        "full_name": "Kwame Mensah Updated",
                        "gender": self.boarder.gender,
                        "date_of_birth": "2009-05-14",
                        "residency": Student.ResidencyStatus.BOARDING,
                        "programme": str(self.programme.pk),
                        "class_group": str(self.other_class_group.pk),
                        "house": str(self.house.pk),
                        "dormitory": str(self.dorm.pk),
                        "status": Student.EnrollmentStatus.ENROLLED,
                        "guardian_name": "Kojo Mensah",
                        "guardian_relationship": "Father",
                        "guardian_phone": "+233201234567",
                    },
                )
                self.assertEqual(edit_post.status_code, 302)
                self.boarder.refresh_from_db()
                self.assertEqual(self.boarder.full_name, "Kwame Mensah Updated")
                # Locked class_group must remain unchanged
                self.assertEqual(self.boarder.class_group_id, self.class_group.pk)

                # API check: create blocked (403), edit allowed (200)
                token = token_from(login(self.client, user.username, "Password123!"))
                api_create = self.client.post(
                    reverse("core_api:student_register"),
                    data={"full_name": "Should Fail"},
                    content_type="application/json",
                    **auth(token),
                )
                self.assertEqual(api_create.status_code, 403)
                api_edit = self.client.post(
                    reverse("core_api:student_edit", args=(self.boarder.pk,)),
                    data={
                        "admission_no": self.boarder.admission_no,
                        "index_number": self.boarder.index_number,
                        "full_name": "Kwame API Updated",
                        "gender": self.boarder.gender,
                        "residency": Student.ResidencyStatus.BOARDING,
                        "programme": str(self.programme.pk),
                        "class_group": str(self.other_class_group.pk),
                        "house": str(self.house.pk),
                        "dormitory": str(self.dorm.pk),
                        "status": Student.EnrollmentStatus.ENROLLED,
                    },
                    content_type="application/json",
                    **auth(token),
                )
                self.assertEqual(api_edit.status_code, 200)
                self.boarder.refresh_from_db()
                self.assertEqual(self.boarder.full_name, "Kwame API Updated")
                self.assertEqual(self.boarder.class_group_id, self.class_group.pk)

    def test_operational_page_boundaries(self):
        # Domestic leadership only (Admin + Domestic Head allowed; SHM denied)
        for route_name in (
            "core:dormitory_capacity_exceptions",
            "core:exeat_review_queue",
            "core:group_sms",
        ):
            self.client.force_login(self.domestic_head_user)
            self.assertEqual(
                self.client.get(reverse(route_name)).status_code,
                200,
                msg=f"Domestic Head should access {route_name}",
            )
            self.client.force_login(self.shm_user)
            self.assertEqual(
                self.client.get(reverse(route_name)).status_code,
                302,
                msg=f"Senior Housemaster should be denied {route_name}",
            )

        # Admin only (Domestic Head + SHM both denied)
        for route_name in (
            "core:configuration",
            "core:gate_duty_assignments",
            "core:sms_usage",
            "core:config_audit",
            "core:sick_bay_visits",
            "core:sms_opt_out",
        ):
            for user in (self.domestic_head_user, self.shm_user):
                self.client.force_login(user)
                self.assertEqual(
                    self.client.get(reverse(route_name)).status_code,
                    302,
                    msg=f"{user.username} should be denied {route_name}",
                )

        # Shared school-wide boarding ops (both Domestic Head & SHM allowed)
        for route_name in (
            "core:roll_call_sessions",
            "core:roll_call_corrections",
            "core:roll_call_staff_assignments",
            "core:late_return_incidents",
            "core:dispute_cases",
            "core:house_student_roster",
        ):
            for user in (self.domestic_head_user, self.shm_user):
                self.client.force_login(user)
                self.assertEqual(
                    self.client.get(reverse(route_name)).status_code,
                    200,
                    msg=f"{user.username} should access {route_name}",
                )

        self.client.force_login(self.housemaster_user)
        assignments_page = self.client.get(
            reverse("core:roll_call_staff_assignments")
        )
        self.assertEqual(assignments_page.status_code, 200)

        self.client.force_login(self.admin_user)
        configuration_page = self.client.get(reverse("core:configuration"))
        self.assertContains(
            configuration_page, reverse("core:roll_call_staff_assignments")
        )
        self.assertContains(configuration_page, "Roll-call access")
        roll_call_page = self.client.get(reverse("core:roll_call_sessions"))
        self.assertNotContains(roll_call_page, "Staff Accounts")

    def test_four_tier_report_matrix_and_student_scope_locking(self):
        # Domestic Head gets welfare & governance reports, denied staff hygiene & SMS
        self.client.force_login(self.domestic_head_user)
        for allowed in (
            "housing",
            "approval_turnaround",
            "exeat_analytics",
            "conduct_normalized",
            "welfare_infirmary",
        ):
            resp = self.client.get(reverse("core:reports"), {"report": allowed})
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.context["selected_student_scope"], "boarding")

        self.assertEqual(
            self.client.get(reverse("core:boarding_kpi")).status_code, 200
        )
        self.assertEqual(
            self.client.get(reverse("core:boarding_demographics")).status_code, 200
        )
        for denied in ("staff_activity", "data_completeness", "intervention_effectiveness"):
            self.assertEqual(
                self.client.get(reverse("core:reports"), {"report": denied}).status_code,
                403,
            )

        # Senior Housemaster gets 10 core housing registers only
        self.client.force_login(self.shm_user)
        for allowed in ("housing", "placement_exceptions", "attendance", "exeats", "discipline"):
            resp = self.client.get(reverse("core:reports"), {"report": allowed})
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.context["selected_student_scope"], "boarding")

        for denied in (
            "approval_turnaround",
            "exeat_analytics",
            "conduct_normalized",
            "welfare_infirmary",
            "staff_activity",
            "data_completeness",
        ):
            self.assertEqual(
                self.client.get(reverse("core:reports"), {"report": denied}).status_code,
                403,
            )
        self.assertEqual(
            self.client.get(reverse("core:boarding_kpi")).status_code, 403
        )
        self.assertEqual(
            self.client.get(reverse("core:boarding_demographics")).status_code, 403
        )

        # Student scope cannot be broadened to "all" or "day" by non-Admin
        for user in (self.domestic_head_user, self.shm_user, self.housemaster_user):
            self.client.force_login(user)
            resp = self.client.get(
                reverse("core:reports"),
                {"report": "exeats", "student_scope": "all"},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertFalse(resp.context["report_filters_valid"])
            export_resp = self.client.get(
                reverse("core:report_export"),
                {"report": "exeats", "student_scope": "day"},
            )
            self.assertEqual(export_resp.status_code, 400)

            token = token_from(login(self.client, user.username, "Password123!"))
            api_bad = self.client.get(
                reverse("core_api:reports"),
                {"report": "exeats", "student_scope": "day"},
                **auth(token),
            )
            self.assertEqual(api_bad.status_code, 400)

        # Admin keeps full access to all reports and "all"/"day" scopes
        self.client.force_login(self.admin_user)
        admin_rep = self.client.get(
            reverse("core:reports"),
            {"report": "staff_activity"},
        )
        self.assertEqual(admin_rep.status_code, 200)
        admin_day = self.client.get(
            reverse("core:reports"),
            {"report": "exeats", "student_scope": "day"},
        )
        self.assertEqual(admin_day.status_code, 200)
        self.assertTrue(admin_day.context["report_filters_valid"])

    def test_domestic_head_service_decisions_confirmations_and_guardian_consent(self):
        from core.models import (
            DisputeCase,
            ExeatConfirmation,
            RollCallCorrection,
            RollCallEntry,
            StaffNotification,
        )
        from core.services.disputes import decide_dispute
        from core.services.exeat_workflow import (
            approve_with_override,
            decide_exeat_confirmation,
            decide_exeat_review,
        )
        from core.services.guardian_decisions import (
            _notify_staff_of_guardian_decision,
            record_guardian_phone_decision,
        )
        from core.services.roll_call_corrections import review_roll_call_correction

        # 1. Domestic Head authorizes an emergency override -> Admin/other Domestic Head reviews
        pending_emergency = Exeat.objects.create(
            student=self.boarder,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.EMERGENCY,
            reason="Urgent family call",
            destination="Kumasi",
            expected_departure=timezone.now(),
            expected_return=timezone.now() + timedelta(days=1),
            status=Exeat.Status.PENDING,
            created_by=self.housemaster_user,
        )
        overridden, review = approve_with_override(
            pending_emergency,
            actor=self.domestic_head_user,
            reason="Verified urgent call with parent",
        )
        self.assertEqual(overridden.status, Exeat.Status.APPROVED)
        self.assertEqual(review.status, ExeatReview.Status.PENDING)

        # Second Domestic Head completes post-hoc ExeatReview
        second_domestic = self._create_staff_user(
            "domestic_head_2", StaffRole.DOMESTIC_HEAD
        )
        decided_review = decide_exeat_review(
            review,
            reviewer=second_domestic,
            outcome=ExeatReview.Outcome.UPHELD,
            notes="Verified proper documentation.",
        )
        self.assertEqual(decided_review.status, ExeatReview.Status.REVIEWED)

        # 2. Domestic Head approves a post-closure RollCallCorrection
        rc_session = RollCallSession.objects.create(
            house=self.house,
            dormitory=self.dorm,
            academic_term=self.term,
            session_type=RollCallSession.SessionType.EVENING,
            date=timezone.localdate(),
            status=RollCallSession.Status.IN_PROGRESS,
        )
        rc_entry = RollCallEntry.objects.create(
            session=rc_session,
            student=self.boarder,
            status=RollCallEntry.Status.ABSENT,
        )
        rc_session.status = RollCallSession.Status.COMPLETED
        rc_session.save(update_fields=["status", "updated_at"])
        correction = RollCallCorrection.objects.create(
            entry=rc_entry,
            requested_by=self.housemaster_user,
            previous_status=RollCallEntry.Status.ABSENT,
            requested_status=RollCallEntry.Status.PRESENT,
            reason="Student was in study prep room",
        )
        approved_corr = review_roll_call_correction(
            correction,
            reviewer=self.domestic_head_user,
            approve=True,
            review_note="Confirmed with prep prefect.",
        )
        self.assertEqual(approved_corr.status, RollCallCorrection.Status.APPROVED)

        # 3. Domestic Head resolves a formal DisputeCase
        dispute = DisputeCase.objects.create(
            student=self.boarder,
            category="exeat",
            exeat=overridden,
            raised_by=self.housemaster_user,
            details="Return time disputed",
        )
        resolved_dispute = decide_dispute(
            dispute,
            actor=self.domestic_head_user,
            status=DisputeCase.Status.RESOLVED,
            outcome=DisputeCase.Outcome.UPHELD,
            decision_notes="Gate log confirms timely return.",
        )
        self.assertEqual(resolved_dispute.status, DisputeCase.Status.RESOLVED)

        # 4. Domestic Head & dual-hat teacher confirm teacher ExeatConfirmation
        conf_exeat = Exeat.objects.create(
            student=self.boarder,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.WEEKEND,
            reason="Science competition",
            destination="Accra",
            expected_departure=timezone.now(),
            expected_return=timezone.now() + timedelta(days=1),
            status=Exeat.Status.PENDING,
            created_by=self.housemaster_user,
        )
        ExeatConfirmation.objects.create(
            exeat=conf_exeat,
            confirmation_type="teacher",
        )
        dual_hm_teacher = self._create_staff_user(
            "dual_hm_teacher", StaffRole.HOUSEMASTER, house=self.house
        )
        dual_hm_teacher.profile.is_teacher = True
        dual_hm_teacher.profile.save(update_fields=["is_teacher"])
        self.class_group.form_master = dual_hm_teacher.profile
        self.class_group.save(update_fields=["form_master"])
        decide_exeat_confirmation(
            conf_exeat,
            actor=dual_hm_teacher,
            confirmation_type="teacher",
            status=ExeatConfirmation.Status.CONFIRMED,
            notes="Verified team list",
        )
        # Domestic Head can also override/confirm
        ExeatConfirmation.objects.filter(exeat=conf_exeat).update(
            status=ExeatConfirmation.Status.PENDING
        )
        decide_exeat_confirmation(
            conf_exeat,
            actor=self.domestic_head_user,
            confirmation_type="teacher",
            status=ExeatConfirmation.Status.CONFIRMED,
            notes="Domestic Head verified",
        )

        # 5. Guardian phone decision override & notifications include Domestic Head
        record_guardian_phone_decision(
            conf_exeat,
            decision=Exeat.GuardianDecision.APPROVED,
            actor=self.housemaster_user,
            phone_number="+233201234567",
            notes="Initial call",
        )
        conf_exeat.refresh_from_db()
        record_guardian_phone_decision(
            conf_exeat,
            decision=Exeat.GuardianDecision.REJECTED,
            actor=self.domestic_head_user,
            phone_number="+233201234567",
            notes="Parent called back to decline",
            allow_update=True,
        )
        _notify_staff_of_guardian_decision(
            conf_exeat, Exeat.GuardianDecision.REJECTED
        )
        self.assertTrue(
            StaffNotification.objects.filter(
                user=self.domestic_head_user,
                kind=StaffNotification.Kind.GUARDIAN_DECISION,
            ).exists()
        )

    def test_api_reference_late_returns_room_allocation_and_shm_promotion(self):
        from core.models import (
            Department,
            DormitoryRoom,
            LateReturnIncident,
            get_user_profile,
        )

        room_a = DormitoryRoom.objects.create(
            dormitory=self.dorm, name="Room 1", capacity=4
        )
        room_b = DormitoryRoom.objects.create(
            dormitory=self.dorm, name="Room 2", capacity=2
        )
        self.boarder.room = room_a
        self.boarder.bed_number = 4
        self.boarder.save(update_fields=["room", "bed_number", "updated_at"])

        # 1. Domestic Head gets school-wide /api/v1/reference/
        dom_token = token_from(
            login(self.client, self.domestic_head_user.username, "Password123!")
        )
        ref_resp = self.client.get("/api/v1/reference/", **auth(dom_token))
        self.assertEqual(ref_resp.status_code, 200)
        ref_data = ref_resp.json()["data"]
        self.assertGreaterEqual(len(ref_data["houses"]), 2)
        self.assertGreaterEqual(ref_data["counts"]["students"], 1)

        # 2. /api/v1/late-returns/ denies House Tutor & allows Domestic Head
        tutor_user = self._create_staff_user(
            "house_tutor_1", StaffRole.HOUSE_TUTOR, house=self.house
        )
        tutor_user.profile.roll_call_dormitories.set([self.dorm])
        late_exeat = Exeat.objects.create(
            student=self.boarder,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.WEEKEND,
            reason="Weekend",
            destination="Kumasi",
            expected_departure=timezone.now() - timedelta(days=2),
            expected_return=timezone.now() - timedelta(hours=5),
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster_user.housemaster,
            created_by=self.housemaster_user,
        )
        incident = LateReturnIncident.objects.create(
            exeat=late_exeat,
            student=self.boarder,
            expected_return=late_exeat.expected_return,
        )
        tutor_token = token_from(
            login(self.client, tutor_user.username, "Password123!")
        )
        self.assertEqual(
            self.client.get("/api/v1/late-returns/", **auth(tutor_token)).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/late-returns/{incident.pk}/resolve/",
                data={"resolution_notes": "Should be forbidden"},
                content_type="application/json",
                **auth(tutor_token),
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get("/api/v1/late-returns/", **auth(dom_token)).status_code,
            200,
        )

        # 3. Mobile room allocation works for Domestic Head & Housemaster and reassigns stale bed_number (4 -> 1 in cap=2 room)
        alloc_opts = self.client.get(
            "/api/v1/students/allocation-options/", **auth(dom_token)
        )
        self.assertEqual(alloc_opts.status_code, 200)
        alloc_resp = self.client.post(
            f"/api/v1/students/{self.boarder.pk}/allocation/",
            data={"dormitory_id": str(self.dorm.pk), "room_id": str(room_b.pk)},
            content_type="application/json",
            **auth(dom_token),
        )
        self.assertEqual(alloc_resp.status_code, 200, alloc_resp.content)
        self.boarder.refresh_from_db()
        self.assertEqual(self.boarder.room_id, room_b.pk)
        self.assertEqual(self.boarder.bed_number, 1)

        # 4. Roll-call staff edit by Domestic Head preserves dual-hat is_teacher & department
        dept = Department.objects.create(name="Science Dept", code="SCID")
        self.housemaster_user.is_staff = True
        self.housemaster_user.save(update_fields=["is_staff"])
        self.housemaster_user.profile.is_teacher = True
        self.housemaster_user.profile.department = dept
        self.housemaster_user.profile.save(update_fields=["is_teacher", "department"])
        self.housemaster_user.profile.roll_call_dormitories.set([self.dorm])

        self.client.force_login(self.domestic_head_user)
        rc_post = self.client.post(
            f"{reverse('core:roll_call_staff_assignments')}?edit={self.housemaster_user.pk}",
            data={"roll_call_dormitories": [str(self.dorm.pk)]},
        )
        self.assertEqual(rc_post.status_code, 302)
        self.housemaster_user.profile.refresh_from_db()
        self.assertTrue(self.housemaster_user.profile.is_teacher)
        self.assertEqual(self.housemaster_user.profile.department_id, dept.pk)

        # 5. Promoting Housemaster -> school-wide Senior Housemaster (house=None) does NOT revert role
        HouseMaster.objects.filter(user=self.shm_user).delete()
        self.shm_user.profile.role = StaffRole.DOMESTIC_HEAD
        self.shm_user.profile.save(update_fields=["role"])
        self.client.force_login(self.admin_user)
        promote_post = self.client.post(
            reverse(
                "core:configuration_entity_update",
                args=("staff", self.housemaster_user.pk),
            ),
            data={
                "username": self.housemaster_user.username,
                "first_name": "Promoted",
                "last_name": "Senior",
                "email": "hm@example.com",
                "phone_number": "+233240000001",
                "role": StaffRole.SENIOR_HOUSEMASTER,
                "is_teacher": "on",
                "department": str(dept.pk),
                "house": "",
                "is_active": "on",
            },
        )
        self.assertEqual(promote_post.status_code, 302)
        fresh_hm_user = User.objects.get(pk=self.housemaster_user.pk)
        refreshed_profile = get_user_profile(fresh_hm_user)
        self.assertEqual(refreshed_profile.role, StaffRole.SENIOR_HOUSEMASTER)
        self.assertTrue(fresh_hm_user.housemaster.is_senior_housemaster)
        self.assertIsNone(fresh_hm_user.housemaster.house_id)

        # 6. M10 + L3 + M9: Both Domestic Head & Senior Housemaster access /houses/; Domestic Head sees New Exeat; SHM denied gate visitors
        shm_live_user = self._create_staff_user(
            "shm_house_overview", StaffRole.SENIOR_HOUSEMASTER
        )
        self.client.force_login(self.domestic_head_user)
        dom_houses_resp = self.client.get(reverse("core:house_list"))
        self.assertEqual(dom_houses_resp.status_code, 200)
        self.assertContains(dom_houses_resp, "New Exeat")

        self.client.force_login(shm_live_user)
        shm_houses_resp = self.client.get(reverse("core:house_list"))
        self.assertEqual(shm_houses_resp.status_code, 200)
        shm_gate_visitors = self.client.get(reverse("core:gate_visitors"))
        self.assertIn(shm_gate_visitors.status_code, (302, 403))

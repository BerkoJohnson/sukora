"""Comprehensive tests for House & Dorms Boarding Roster consolidation,
scoped house links & breadcrumbs, placement modal, bulk room assignment,
individual/dual bunk bed allocation, and advanced roster filters.
"""

import json
import uuid

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core.models import (
    AuditEvent,
    ClassGroup,
    Dormitory,
    DormitoryRoom,
    House,
    HouseMaster,
    Programme,
    StaffRole,
    Student,
    UserProfile,
)
from core.services.placement import (
    allocate_room_beds,
    assign_students_to_room,
    build_room_bunk_layout,
    execute_auto_placement,
    get_room_form_counts,
    plan_auto_placement,
)


class HouseRosterAndPlacementWorkflowTests(TestCase):
    """Tests covering Requirements 1–4 of the Houses & Dorms Boarding Roster upgrade."""

    @classmethod
    def setUpTestData(cls):
        cls.programme_arts = Programme.objects.create(name="General Arts", code="GA")
        cls.programme_sci = Programme.objects.create(name="General Science", code="GS")
        cls.class_1a1 = ClassGroup.objects.create(
            name="1A1", programme=cls.programme_arts
        )
        cls.class_2s1 = ClassGroup.objects.create(
            name="2S1", programme=cls.programme_sci
        )

        cls.house_one = House.objects.create(name="House One (Red)", display_order=1)
        cls.house_four = House.objects.create(
            name="House Four (Green)", display_order=4
        )

        cls.dorm_boys_h4 = Dormitory.objects.create(
            house=cls.house_four,
            name="House Four (Boys Dormitory)",
            gender=Dormitory.GenderBlock.MALE,
            capacity=20,
        )
        cls.dorm_girls_h4 = Dormitory.objects.create(
            house=cls.house_four,
            name="House Four (Girls Dormitory)",
            gender=Dormitory.GenderBlock.FEMALE,
            capacity=20,
        )
        cls.room_a = DormitoryRoom.objects.create(
            dormitory=cls.dorm_boys_h4,
            name="Room A",
            capacity=4,
        )
        cls.room_b = DormitoryRoom.objects.create(
            dormitory=cls.dorm_boys_h4,
            name="Room B",
            capacity=2,
        )

        cls.dorm_boys_h1 = Dormitory.objects.create(
            house=cls.house_one,
            name="House One (Boys Dormitory)",
            gender=Dormitory.GenderBlock.MALE,
            capacity=20,
        )

        # Users across roles
        cls.admin_user = cls._make_user("admin_staff", StaffRole.ADMIN)
        cls.shm_user = cls._make_user("shm_staff", StaffRole.SENIOR_HOUSEMASTER)
        cls.hm_h4 = cls._make_user(
            "hm_house4", StaffRole.HOUSEMASTER, house=cls.house_four
        )
        cls.hm_h1 = cls._make_user(
            "hm_house1", StaffRole.HOUSEMASTER, house=cls.house_one
        )
        cls.tutor_h4 = cls._make_user(
            "tutor_house4", StaffRole.HOUSE_TUTOR, house=cls.house_four
        )

        # Boarders in House Four
        cls.boarder_1 = Student.objects.create(
            admission_no="ATS-2026-277",
            index_number="IDX-2026-277",
            full_name="ABDUL RAZAK ANAS",
            gender=Student.Gender.MALE,
            programme=cls.programme_arts,
            class_group=cls.class_1a1,
            house=cls.house_four,
            dormitory=cls.dorm_boys_h4,
            residency=Student.ResidencyStatus.BOARDING,
        )
        cls.boarder_2 = Student.objects.create(
            admission_no="ATS-2026-697",
            index_number="IDX-2026-697",
            full_name="ABDULAI MOHAMMED",
            gender=Student.Gender.MALE,
            programme=cls.programme_sci,
            class_group=cls.class_2s1,
            house=cls.house_four,
            dormitory=cls.dorm_boys_h4,
            residency=Student.ResidencyStatus.BOARDING,
        )
        cls.boarder_3 = Student.objects.create(
            admission_no="ATS-2026-266",
            index_number="IDX-2026-266",
            full_name="ABRAHAM TABIYARI",
            gender=Student.Gender.MALE,
            programme=cls.programme_arts,
            class_group=cls.class_1a1,
            house=cls.house_four,
            dormitory=cls.dorm_boys_h4,
            residency=Student.ResidencyStatus.BOARDING,
        )
        cls.female_boarder = Student.objects.create(
            admission_no="ATS-2026-800",
            index_number="IDX-2026-800",
            full_name="AMA SERWAA",
            gender=Student.Gender.FEMALE,
            programme=cls.programme_arts,
            class_group=cls.class_1a1,
            house=cls.house_four,
            dormitory=cls.dorm_girls_h4,
            residency=Student.ResidencyStatus.BOARDING,
        )
        cls.other_house_boarder = Student.objects.create(
            admission_no="ATS-2026-101",
            index_number="IDX-2026-101",
            full_name="KOFI MENSAH",
            gender=Student.Gender.MALE,
            programme=cls.programme_arts,
            class_group=cls.class_1a1,
            house=cls.house_one,
            dormitory=cls.dorm_boys_h1,
            residency=Student.ResidencyStatus.BOARDING,
        )

    @classmethod
    def _make_user(cls, username, role, house=None):
        user = User.objects.create_user(
            username=username, password="secure-password-123"
        )
        UserProfile.objects.update_or_create(user=user, defaults={"role": role})
        if house is not None:
            HouseMaster.objects.create(
                user=user,
                full_name=f"Staff {username}",
                staff_id=f"ID-{username}",
                phone_number="+233200000099",
                house=house,
                is_senior_housemaster=(role == StaffRole.SENIOR_HOUSEMASTER),
            )
        return user

    def test_admin_and_senior_housemaster_see_all_houses_and_breadcrumbs(self):
        for user in (self.admin_user, self.shm_user):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.get(
                    reverse("core:house_roster", args=[self.house_four.pk])
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Houses &amp; Dorms")
                self.assertContains(response, self.house_four.name)
                self.assertContains(response, "Boarding Roster &amp; Placement")
                # Sidebar links both houses for Admin / Senior Housemaster
                self.assertContains(
                    response,
                    reverse("core:house_roster", args=[self.house_one.pk]),
                )
                self.assertContains(
                    response,
                    reverse("core:house_roster", args=[self.house_four.pk]),
                )

    def test_housemaster_sees_only_own_house_under_houses_and_dorms(self):
        self.client.force_login(self.hm_h4)
        response = self.client.get(
            reverse("core:house_roster", args=[self.house_four.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, reverse("core:house_roster", args=[self.house_four.pk])
        )
        self.assertNotContains(
            response, reverse("core:house_roster", args=[self.house_one.pk])
        )

        # Attempting to open another house's roster returns 404
        forbidden = self.client.get(
            reverse("core:house_roster", args=[self.house_one.pk])
        )
        self.assertEqual(forbidden.status_code, 404)

    def test_placement_notification_points_to_scoped_house_roster(self):
        self.client.force_login(self.hm_h4)
        response = self.client.get(reverse("core:dashboard"))
        expected_url = (
            f"{reverse('core:house_roster', args=[self.house_four.pk])}?placement=unplaced"
        )
        self.assertEqual(response.context["placement_target_url"], expected_url)
        self.assertContains(response, expected_url)

    def test_invalid_house_query_param_does_not_crash(self):
        self.client.force_login(self.admin_user)
        response = self.client.get(
            reverse("core:house_student_roster"), {"house": "not-a-valid-uuid"}
        )
        self.assertEqual(response.status_code, 200)

    def test_dashboard_and_house_overview_distinguish_dorm_and_bed_assignments(self):
        self.boarder_1.room = self.room_a
        self.boarder_1.bed_number = 1
        self.boarder_1.save(update_fields=["room", "bed_number"])
        self.client.force_login(self.admin_user)

        dashboard_response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(dashboard_response.status_code, 200)
        self.assertEqual(dashboard_response.context["dorm_assigned_boarders"], 5)
        self.assertEqual(dashboard_response.context["housed_boarders"], 1)
        self.assertEqual(dashboard_response.context["occupancy_rate"], 8.3)
        self.assertContains(
            dashboard_response,
            "5 assigned to dorms · 1 placed in rooms and beds",
        )

        houses_response = self.client.get(reverse("core:house_list"))
        self.assertEqual(houses_response.status_code, 200)
        house_four = next(
            house
            for house in houses_response.context["houses"]
            if house.pk == self.house_four.pk
        )
        self.assertEqual(house_four.housed_boarders, 4)
        self.assertEqual(house_four.room_bed_placed_count, 1)
        self.assertEqual(house_four.unplaced_boarders, 3)
        self.assertContains(
            houses_response,
            "4 assigned to dorms / 40 authorized beds",
        )
        self.assertContains(houses_response, "1 placed in rooms and beds")
        self.assertContains(
            houses_response,
            "3 boarder(s) need room / bed placement",
        )

    def test_single_student_placement_modal_htmx_get_and_post(self):
        self.client.force_login(self.hm_h4)
        url = reverse("core:house_student_assignment", args=[self.boarder_1.pk])

        # HTMX GET opens modal partial
        modal_res = self.client.get(url, {"modal": "1"}, HTTP_HX_REQUEST="true")
        self.assertEqual(modal_res.status_code, 200)
        self.assertTemplateUsed(
            modal_res, "core/students/partials/placement_modal.html"
        )
        self.assertContains(modal_res, self.boarder_1.full_name)
        self.assertContains(modal_res, 'hx-include="closest form"', count=2)

        # HTMX POST saves placement and triggers placementSaved + showToast
        post_res = self.client.post(
            url,
            {
                "dormitory": str(self.dorm_boys_h4.pk),
                "room": str(self.room_a.pk),
                "bed_number": "1",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(post_res.status_code, 204)
        triggers = json.loads(post_res["HX-Trigger"])
        self.assertIn("placementSaved", triggers)
        self.assertIn("showToast", triggers)

        self.boarder_1.refresh_from_db()
        self.assertEqual(self.boarder_1.room, self.room_a)
        self.assertEqual(self.boarder_1.bed_number, 1)

    def test_auto_select_first_free_bed_on_room_choice(self):
        self.client.force_login(self.hm_h4)
        url = reverse("core:house_student_assignment", args=[self.boarder_1.pk])
        res = self.client.get(
            url,
            {
                "dormitory": str(self.dorm_boys_h4.pk),
                "room": str(self.room_a.pk),
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(res.status_code, 200)
        form = res.context["form"]
        # Room A has no occupants yet, so bed 1 is the first free bed and should be auto-selected
        self.assertEqual(form.initial.get("bed_number"), 1)
        self.assertContains(
            res,
            f'value="{self.room_a.pk}" class="bg-slate-900 text-white" selected',
        )

    def test_changing_dormitory_clears_stale_room_and_bed_selection(self):
        self.client.force_login(self.hm_h4)
        url = reverse("core:house_student_assignment", args=[self.boarder_1.pk])
        alternate_boys_dorm = Dormitory.objects.create(
            house=self.house_four,
            name="Alternate Boys Dormitory",
            gender=Dormitory.GenderBlock.MALE,
            capacity=20,
        )
        alternate_room = DormitoryRoom.objects.create(
            dormitory=alternate_boys_dorm,
            name="Alternate Room",
            capacity=4,
        )
        self.boarder_1.room = self.room_a
        self.boarder_1.bed_number = 1
        self.boarder_1.save(update_fields=("room", "bed_number"))
        res = self.client.get(
            url,
            {"dormitory": str(alternate_boys_dorm.pk)},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(res.status_code, 200)
        form = res.context["form"]
        self.assertEqual(
            form.fields["dormitory"].queryset.filter(pk=alternate_boys_dorm.pk).count(),
            1,
        )
        self.assertTrue(
            form.fields["room"].queryset.filter(pk=alternate_room.pk).exists()
        )
        self.assertFalse(form.fields["room"].queryset.filter(pk=self.room_a.pk).exists())
        self.assertEqual(form.initial.get("dormitory"), str(alternate_boys_dorm.pk))
        self.assertIsNone(form.initial.get("room"))
        self.assertIsNone(form.initial.get("bed_number"))
        self.assertContains(
            res,
            f'value="{alternate_boys_dorm.pk}" class="bg-slate-900 text-white" selected',
        )
        self.assertTemplateUsed(
            res, "core/students/partials/placement_form_fields.html"
        )

    def test_assign_vacant_bed_modal_get_and_post(self):
        self.client.force_login(self.hm_h4)
        assign_url = reverse(
            "core:house_assign_vacant_bed",
            args=[self.house_four.pk, self.room_a.pk, 2],
        )

        # GET opens assign vacant bed modal partial
        res = self.client.get(assign_url, HTTP_HX_REQUEST="true")
        self.assertEqual(res.status_code, 200)
        self.assertTemplateUsed(
            res, "core/students/partials/assign_vacant_bed_modal.html"
        )
        self.assertContains(res, "Vacant Bed Slot 2")
        self.assertContains(res, self.boarder_1.full_name)

        # POST assigns selected boarder to room and slot 2
        post_res = self.client.post(
            assign_url,
            {"student_id": str(self.boarder_1.pk)},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(post_res.status_code, 204)
        triggers = json.loads(post_res["HX-Trigger"])
        self.assertIn("placementSaved", triggers)
        self.assertIn("showToast", triggers)

        self.boarder_1.refresh_from_db()
        self.assertEqual(self.boarder_1.room, self.room_a)
        self.assertEqual(self.boarder_1.bed_number, 2)

    def test_bulk_room_assignment_and_dual_or_individual_bed_allocation(self):
        self.client.force_login(self.hm_h4)
        bulk_url = reverse(
            "core:house_bulk_room_assignment", args=[self.house_four.pk]
        )

        # Assign boarder_1, boarder_2, boarder_3 to Room A in bulk
        student_ids_csv = ",".join(
            str(s.pk) for s in (self.boarder_1, self.boarder_2, self.boarder_3)
        )
        res = self.client.post(
            bulk_url,
            {
                "save_bulk": "1",
                "student_ids": student_ids_csv,
                "dormitory": str(self.dorm_boys_h4.pk),
                "room": str(self.room_a.pk),
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(res.status_code, 204)
        for student in (self.boarder_1, self.boarder_2, self.boarder_3):
            student.refresh_from_db()
            self.assertEqual(student.room, self.room_a)
            self.assertIsNone(student.bed_number)

        # Now allocate beds dually (Bunk 1 -> Slots 1 & 2) for boarder_1 and boarder_2
        beds_url = reverse(
            "core:house_room_bed_allocation",
            args=[self.house_four.pk, self.room_a.pk],
        )
        dual_res = self.client.post(
            beds_url,
            {
                "mode": "dual",
                "bunk_number": "1",
                "upper_student_id": str(self.boarder_1.pk),
                "lower_student_id": str(self.boarder_2.pk),
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(dual_res.status_code, 204)
        self.boarder_1.refresh_from_db()
        self.boarder_2.refresh_from_db()
        self.assertEqual(self.boarder_1.bed_number, 1)
        self.assertEqual(self.boarder_2.bed_number, 2)

        # And allocate boarder_3 individually (or via autofill) to Slot 3
        indiv_res = self.client.post(
            beds_url,
            {
                "mode": "individual",
                f"bed_{self.boarder_1.pk}": "1",
                f"bed_{self.boarder_2.pk}": "2",
                f"bed_{self.boarder_3.pk}": "3",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(indiv_res.status_code, 204)
        self.boarder_3.refresh_from_db()
        self.assertEqual(self.boarder_3.bed_number, 3)

        bunks = build_room_bunk_layout(self.room_a)
        self.assertEqual(len(bunks), 2)
        self.assertEqual(bunks[0]["upper"]["occupant"], self.boarder_1)
        self.assertEqual(bunks[0]["lower"]["occupant"], self.boarder_2)
        self.assertEqual(bunks[1]["upper"]["occupant"], self.boarder_3)
        self.assertIsNone(bunks[1]["lower"]["occupant"])

    def test_bulk_room_assignment_rejects_capacity_overflow(self):
        # Room B has capacity 2; assigning 3 boarders must raise ValidationError and roll back
        with self.assertRaises(Exception):
            assign_students_to_room(
                [self.boarder_1, self.boarder_2, self.boarder_3],
                self.room_b,
                house=self.house_four,
            )
        self.boarder_1.refresh_from_db()
        self.assertIsNone(self.boarder_1.room)

    def test_advanced_filters_narrow_house_roster(self):
        self.client.force_login(self.hm_h4)
        roster_url = reverse("core:house_roster", args=[self.house_four.pk])

        # Filter by Form 2 (2S1)
        res_f2 = self.client.get(roster_url, {"form_level": "SHS2"})
        self.assertEqual(res_f2.status_code, 200)
        self.assertContains(res_f2, self.boarder_2.full_name)
        self.assertNotContains(res_f2, self.boarder_1.full_name)

        # Filter by Female gender
        res_female = self.client.get(
            roster_url, {"gender": Student.Gender.FEMALE}
        )
        self.assertEqual(res_female.status_code, 200)
        self.assertContains(res_female, self.female_boarder.full_name)
        self.assertNotContains(res_female, self.boarder_1.full_name)

        # Filter by Programme
        res_sci = self.client.get(
            roster_url, {"programme": str(self.programme_sci.pk)}
        )
        self.assertEqual(res_sci.status_code, 200)
        self.assertContains(res_sci, self.boarder_2.full_name)
        self.assertNotContains(res_sci, self.boarder_3.full_name)

    def test_vacate_bed_and_room_plus_audit_trail_and_bunk_chart(self):
        from core.models import AuditEvent

        self.client.force_login(self.hm_h4)
        url = reverse("core:house_student_assignment", args=[self.boarder_1.pk])

        # Place boarder_1 into Room A, Bed 1
        self.client.post(
            url,
            {
                "dormitory": str(self.dorm_boys_h4.pk),
                "room": str(self.room_a.pk),
                "bed_number": "1",
            },
            HTTP_HX_REQUEST="true",
        )
        self.boarder_1.refresh_from_db()
        self.assertEqual(self.boarder_1.bed_number, 1)
        self.assertTrue(
            AuditEvent.objects.filter(
                target_type="StudentPlacement",
                target_id=str(self.boarder_1.pk),
            ).exists()
        )

        # Printable bunk chart HTML and CSV export
        chart_url = reverse("core:house_bunk_chart", args=[self.house_four.pk])
        chart_res = self.client.get(chart_url)
        self.assertEqual(chart_res.status_code, 200)
        self.assertContains(chart_res, self.boarder_1.full_name)

        csv_res = self.client.get(chart_url, {"format": "csv"})
        self.assertEqual(csv_res.status_code, 200)
        self.assertEqual(csv_res["Content-Type"], "text/csv")
        self.assertIn(self.boarder_1.full_name, csv_res.content.decode())

        # Vacate bed only
        vacate_bed_res = self.client.post(
            url,
            {"placement_action": "vacate_bed"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(vacate_bed_res.status_code, 204)
        self.boarder_1.refresh_from_db()
        self.assertEqual(self.boarder_1.room, self.room_a)
        self.assertIsNone(self.boarder_1.bed_number)

        # Vacate room
        vacate_room_res = self.client.post(
            url,
            {"placement_action": "vacate_room"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(vacate_room_res.status_code, 204)
        self.boarder_1.refresh_from_db()
        self.assertIsNone(self.boarder_1.room)
        self.assertIsNone(self.boarder_1.bed_number)

    def test_simplified_dashboard_and_roster_views(self):
        # 1. Campus Dashboard dorm occupancy wording
        self.client.force_login(self.admin_user)
        dash_res = self.client.get(reverse("core:dashboard"))
        self.assertEqual(dash_res.status_code, 200)
        self.assertContains(dash_res, "Dorm occupancy")
        # Dorm capacity occupancy and room/bed placement are reported separately.
        self.assertContains(dash_res, "placed in rooms and beds")

        # 2. Houses Overview (/houses/)
        houses_res = self.client.get(reverse("core:house_list"))
        self.assertEqual(houses_res.status_code, 200)
        self.assertContains(houses_res, "Boarding Roster &amp; Bunks")
        # Redundant warning banner removed
        self.assertNotContains(houses_res, "Boarding records need placement")

        # 3. House Roster (/houses/<pk>/roster/)
        roster_res = self.client.get(
            reverse("core:house_roster", args=[self.house_four.pk])
        )
        self.assertEqual(roster_res.status_code, 200)
        # Simplified 4 tabs
        self.assertContains(roster_res, "Needs Placement")
        self.assertContains(roster_res, "Fully Placed")
        self.assertContains(roster_res, "All Students")
        self.assertContains(roster_res, "Day Students")
        # Collapsible room occupancy strip
        self.assertContains(roster_res, "Rooms &amp; Bunk Allocation")
        # Streamlined table column
        self.assertContains(roster_res, "Student &amp; Class")


class GenderSegregatedAndAutoPlacementTests(TestCase):
    """Tests for mixed-gender split bulk assignment, form-mix quotas, and auto-placement."""

    @classmethod
    def setUpTestData(cls):
        cls.prog_arts = Programme.objects.create(name="General Arts", code="GA")
        cls.prog_sci = Programme.objects.create(name="General Science", code="GS")
        cls.prog_he = Programme.objects.create(name="Home Economics", code="HE")

        cls.cls_1a = ClassGroup.objects.create(name="1A4", programme=cls.prog_arts)
        cls.cls_1s = ClassGroup.objects.create(name="1S1", programme=cls.prog_sci)
        cls.cls_1h = ClassGroup.objects.create(name="1HE2", programme=cls.prog_he)
        cls.cls_2a = ClassGroup.objects.create(name="2A1", programme=cls.prog_arts)
        cls.cls_2s = ClassGroup.objects.create(name="2S1", programme=cls.prog_sci)
        cls.cls_3a = ClassGroup.objects.create(name="3A1", programme=cls.prog_arts)
        cls.cls_3s = ClassGroup.objects.create(name="3S1", programme=cls.prog_sci)

        cls.house = House.objects.create(name="House Two (Blue)", display_order=2)
        cls.boys_dorm = Dormitory.objects.create(
            house=cls.house,
            name="BOYS BLOCK",
            gender=Dormitory.GenderBlock.MALE,
            capacity=16,
            form3_per_room=2,
            form2_per_room=2,
            form1_per_room=4,
            strict_form_quota=False,
            bunk_pairing_strategy=Dormitory.BunkPairingStrategy.SENIOR_LOWER,
        )
        cls.girls_dorm = Dormitory.objects.create(
            house=cls.house,
            name="GIRLS BLOCK",
            gender=Dormitory.GenderBlock.FEMALE,
            capacity=16,
            form3_per_room=2,
            form2_per_room=2,
            form1_per_room=4,
            strict_form_quota=False,
            bunk_pairing_strategy=Dormitory.BunkPairingStrategy.SENIOR_LOWER,
        )
        cls.boys_room_1 = DormitoryRoom.objects.create(
            dormitory=cls.boys_dorm, name="Boys Room 1", capacity=8
        )
        cls.girls_room_1 = DormitoryRoom.objects.create(
            dormitory=cls.girls_dorm, name="Girls Room 1", capacity=8
        )

        cls.hm_user = User.objects.create_user(
            username="hm_blue", password="secure-password-123"
        )
        UserProfile.objects.update_or_create(
            user=cls.hm_user, defaults={"role": StaffRole.HOUSEMASTER}
        )
        HouseMaster.objects.create(
            user=cls.hm_user,
            full_name="Housemaster Blue",
            staff_id="HM-BLUE",
            phone_number="+233200000011",
            house=cls.house,
        )

        cls.tutor_user = User.objects.create_user(
            username="tutor_blue", password="secure-password-123"
        )
        UserProfile.objects.update_or_create(
            user=cls.tutor_user, defaults={"role": StaffRole.HOUSE_TUTOR}
        )
        HouseMaster.objects.create(
            user=cls.tutor_user,
            full_name="Tutor Blue",
            staff_id="TU-BLUE",
            phone_number="+233200000012",
            house=cls.house,
        )

    def _make_boarder(self, idx, *, gender, class_group, dorm=None, room=None, bed=None):
        return Student.objects.create(
            admission_no=f"ATS-2026-{idx:03d}",
            index_number=f"IDX-2026-{idx:03d}",
            full_name=f"Student {gender.upper()} {idx:03d}",
            gender=gender,
            programme=class_group.programme,
            class_group=class_group,
            house=self.house,
            dormitory=dorm,
            room=room,
            bed_number=bed,
            residency=Student.ResidencyStatus.BOARDING,
        )

    def test_mixed_gender_bulk_room_assignment_splits_boys_and_girls_cleanly(self):
        boy1 = self._make_boarder(101, gender=Student.Gender.MALE, class_group=self.cls_1a, dorm=self.boys_dorm)
        boy2 = self._make_boarder(102, gender=Student.Gender.MALE, class_group=self.cls_2s, dorm=self.boys_dorm)
        girl1 = self._make_boarder(103, gender=Student.Gender.FEMALE, class_group=self.cls_1h, dorm=self.girls_dorm)
        girl2 = self._make_boarder(104, gender=Student.Gender.FEMALE, class_group=self.cls_3a, dorm=self.girls_dorm)

        self.client.force_login(self.hm_user)
        bulk_url = reverse("core:house_bulk_room_assignment", args=[self.house.pk])
        ids_csv = ",".join(str(s.pk) for s in (boy1, boy2, girl1, girl2))

        # 1. GET with mixed selection renders split Boys & Girls selectors
        get_res = self.client.get(bulk_url, {"student_ids": ids_csv}, HTTP_HX_REQUEST="true")
        self.assertEqual(get_res.status_code, 200)
        self.assertContains(get_res, "Gender-Split Routing (2 Boys · 2 Girls)")
        self.assertContains(get_res, 'name="male-dormitory"')
        self.assertContains(get_res, 'name="female-dormitory"')
        self.assertContains(get_res, "Boys Room 1")
        self.assertContains(get_res, "Girls Room 1")
        # Boys selector must only contain Boys dorm, Girls selector must only contain Girls dorm
        male_dorm_field = get_res.context["male_form"].fields["dormitory"]
        female_dorm_field = get_res.context["female_form"].fields["dormitory"]
        self.assertEqual(list(male_dorm_field.queryset), [self.boys_dorm])
        self.assertEqual(list(female_dorm_field.queryset), [self.girls_dorm])

        # 2. Attempting to pass Girls room into male-room fails validation
        bad_post = self.client.post(
            bulk_url,
            {
                "save_bulk": "1",
                "student_ids": ids_csv,
                "male-dormitory": str(self.boys_dorm.pk),
                "male-room": str(self.girls_room_1.pk),
                "female-dormitory": str(self.girls_dorm.pk),
                "female-room": str(self.girls_room_1.pk),
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(bad_post.status_code, 200)
        self.assertTrue(bad_post.context["male_form"].errors)
        boy1.refresh_from_db()
        self.assertIsNone(boy1.room)

        # 3. Valid split POST assigns boys to Boys Room 1 and girls to Girls Room 1 + auto bunks
        good_post = self.client.post(
            bulk_url,
            {
                "save_bulk": "1",
                "student_ids": ids_csv,
                "male-dormitory": str(self.boys_dorm.pk),
                "male-room": str(self.boys_room_1.pk),
                "female-dormitory": str(self.girls_dorm.pk),
                "female-room": str(self.girls_room_1.pk),
                "auto_allocate_beds": "1",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(good_post.status_code, 204)
        triggers = json.loads(good_post["HX-Trigger"])
        self.assertIn("placementSaved", triggers)
        for s in (boy1, boy2):
            s.refresh_from_db()
            self.assertEqual(s.dormitory, self.boys_dorm)
            self.assertEqual(s.room, self.boys_room_1)
            self.assertIsNotNone(s.bed_number)
        for s in (girl1, girl2):
            s.refresh_from_db()
            self.assertEqual(s.dormitory, self.girls_dorm)
            self.assertEqual(s.room, self.girls_room_1)
            self.assertIsNotNone(s.bed_number)

    def test_auto_placement_enforces_gender_form_mix_and_senior_lower_bunk_pairing(self):
        # Create 3 Boys F3, 3 Boys F2, 5 Boys F1 (11 boys, 1 room cap 8)
        boys = []
        for i in range(1, 4):
            boys.append(self._make_boarder(200 + i, gender=Student.Gender.MALE, class_group=self.cls_3a if i % 2 else self.cls_3s, dorm=self.boys_dorm))
        for i in range(1, 4):
            boys.append(self._make_boarder(210 + i, gender=Student.Gender.MALE, class_group=self.cls_2a if i % 2 else self.cls_2s, dorm=self.boys_dorm))
        for i in range(1, 6):
            boys.append(self._make_boarder(220 + i, gender=Student.Gender.MALE, class_group=self.cls_1a if i % 2 else self.cls_1s, dorm=self.boys_dorm))
        # Also simulate legacy/imported boarders with dormitory=None via queryset update
        Student.objects.filter(pk__in=[s.pk for s in boys[-2:]]).update(dormitory=None)

        # Create 2 Girls F3, 2 Girls F2, 4 Girls F1 (8 girls, 1 room cap 8)
        for i in range(1, 3):
            self._make_boarder(300 + i, gender=Student.Gender.FEMALE, class_group=self.cls_3a, dorm=self.girls_dorm)
        for i in range(1, 3):
            self._make_boarder(310 + i, gender=Student.Gender.FEMALE, class_group=self.cls_2a, dorm=self.girls_dorm)
        girls_f1 = []
        for i in range(1, 5):
            girls_f1.append(self._make_boarder(320 + i, gender=Student.Gender.FEMALE, class_group=self.cls_1h, dorm=self.girls_dorm))
        Student.objects.filter(pk__in=[s.pk for s in girls_f1[-2:]]).update(dormitory=None)

        # Dry run with strict_form_quota=True and 2/2/4 target
        plan = plan_auto_placement(
            self.house,
            form3_per_room=2,
            form2_per_room=2,
            form1_per_room=4,
            strict_form_quota=True,
            bunk_strategy=Dormitory.BunkPairingStrategy.SENIOR_LOWER,
            auto_allocate_beds=True,
        )
        self.assertEqual(plan["total_room_assignments"], 16)
        self.assertEqual(plan["male_placed_count"], 8)
        self.assertEqual(plan["female_placed_count"], 8)
        self.assertEqual(plan["form_breakdown"], {"form3": 4, "form2": 4, "form1": 8})
        self.assertEqual(len(plan["unplaced_remaining"]), 3)

        # Execute atomically
        execute_auto_placement(
            self.house,
            form3_per_room=2,
            form2_per_room=2,
            form1_per_room=4,
            strict_form_quota=True,
            bunk_strategy=Dormitory.BunkPairingStrategy.SENIOR_LOWER,
            auto_allocate_beds=True,
            actor=self.hm_user,
        )

        # Verify strict gender isolation & exact 2/2/4 room mix
        self.assertEqual(
            get_room_form_counts(self.boys_room_1),
            {"form3": 2, "form2": 2, "form1": 4, "total": 8},
        )
        self.assertEqual(
            get_room_form_counts(self.girls_room_1),
            {"form3": 2, "form2": 2, "form1": 4, "total": 8},
        )
        self.assertFalse(
            Student.objects.filter(room=self.boys_room_1, gender=Student.Gender.FEMALE).exists()
        )
        self.assertFalse(
            Student.objects.filter(room=self.girls_room_1, gender=Student.Gender.MALE).exists()
        )

        # Verify Senior (F3/F2) on Lower bunks (even slots) and Junior (F1) on Upper bunks (odd slots)
        for occ in Student.objects.filter(room=self.boys_room_1).select_related("class_group"):
            if occ.level in ("SHS3", "SHS2"):
                self.assertEqual(occ.bed_number % 2, 0)
            else:
                self.assertEqual(occ.bed_number % 2, 1)

        # Audit trail created
        self.assertEqual(
            AuditEvent.objects.filter(target_type="StudentPlacement").count(), 16
        )

    def test_auto_placement_respects_existing_occupants_and_flexible_overflow(self):
        boys_room_2 = DormitoryRoom.objects.create(
            dormitory=self.boys_dorm, name="Boys Room 2", capacity=4
        )
        # Pre-place 1 Form 3 and 1 Form 1 in Boys Room 1
        self._make_boarder(401, gender=Student.Gender.MALE, class_group=self.cls_3a, dorm=self.boys_dorm, room=self.boys_room_1, bed=2)
        self._make_boarder(402, gender=Student.Gender.MALE, class_group=self.cls_1a, dorm=self.boys_dorm, room=self.boys_room_1, bed=1)

        # Add unplaced boys: 1 F3, 2 F2, 7 F1 -> total 10 new boys + 2 existing = 12 (fills 8+4)
        self._make_boarder(403, gender=Student.Gender.MALE, class_group=self.cls_3s, dorm=self.boys_dorm)
        self._make_boarder(404, gender=Student.Gender.MALE, class_group=self.cls_2a, dorm=self.boys_dorm)
        self._make_boarder(405, gender=Student.Gender.MALE, class_group=self.cls_2s, dorm=self.boys_dorm)
        for i in range(1, 8):
            self._make_boarder(410 + i, gender=Student.Gender.MALE, class_group=self.cls_1s, dorm=self.boys_dorm)

        plan = execute_auto_placement(
            self.house,
            dormitory=self.boys_dorm,
            form3_per_room=2,
            form2_per_room=2,
            form1_per_room=4,
            strict_form_quota=False,
            auto_allocate_beds=True,
            actor=self.hm_user,
        )
        self.assertEqual(plan["total_room_assignments"], 10)
        # Boys Room 1 reaches exact 2/2/4 mix by topping up +1 F3, +2 F2, +3 F1
        self.assertEqual(
            get_room_form_counts(self.boys_room_1),
            {"form3": 2, "form2": 2, "form1": 4, "total": 8},
        )
        # Boys Room 2 receives the remaining 4 Form 1 boys via flexible overflow
        self.assertEqual(
            get_room_form_counts(boys_room_2),
            {"form3": 0, "form2": 0, "form1": 4, "total": 4},
        )

    def test_house_auto_placement_view_preview_and_execute_htmx(self):
        b1 = self._make_boarder(501, gender=Student.Gender.MALE, class_group=self.cls_3a, dorm=self.boys_dorm)
        g1 = self._make_boarder(502, gender=Student.Gender.FEMALE, class_group=self.cls_1h, dorm=self.girls_dorm)

        url = reverse("core:house_auto_placement", args=[self.house.pk])

        # House tutor is redirected to dashboard by @role_required
        self.client.force_login(self.tutor_user)
        forbidden = self.client.get(url)
        self.assertRedirects(forbidden, reverse("core:dashboard"))

        # Housemaster previews and executes
        self.client.force_login(self.hm_user)
        preview_res = self.client.get(
            url,
            {
                "config_submitted": "1",
                "form3_per_room": "1",
                "form2_per_room": "2",
                "form1_per_room": "5",
                "auto_allocate_beds": "1",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(preview_res.status_code, 200)
        self.assertContains(preview_res, b1.full_name)
        self.assertContains(preview_res, g1.full_name)
        self.assertContains(preview_res, "Boys &rarr; Boys Dorm")
        self.assertContains(preview_res, "<details", count=2)
        self.assertContains(preview_res, "Placement Rules &amp; Form Targets")
        self.assertContains(preview_res, "Mix F3:1 · F2:2 · F1:5")
        self.assertContains(preview_res, "Rule changes refresh the dry-run preview below")
        self.assertContains(preview_res, "The preview does not save any changes")

        exec_res = self.client.post(
            url,
            {
                "config_submitted": "1",
                "intent": "execute",
                "form3_per_room": "1",
                "form2_per_room": "2",
                "form1_per_room": "5",
                "auto_allocate_beds": "1",
                "save_config": "1",
                "bunk_strategy": Dormitory.BunkPairingStrategy.SENIOR_LOWER,
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(exec_res.status_code, 204)
        triggers = json.loads(exec_res["HX-Trigger"])
        self.assertIn("placementSaved", triggers)
        self.assertIn("showToast", triggers)

        b1.refresh_from_db()
        g1.refresh_from_db()
        self.assertEqual(b1.room, self.boys_room_1)
        self.assertEqual(b1.bed_number, 2)  # Senior -> Lower bunk
        self.assertEqual(g1.room, self.girls_room_1)
        self.assertEqual(g1.bed_number, 1)  # Junior -> Upper bunk

        self.boys_dorm.refresh_from_db()
        self.assertEqual(self.boys_dorm.form3_per_room, 1)
        self.assertEqual(self.boys_dorm.form2_per_room, 2)
        self.assertEqual(self.boys_dorm.form1_per_room, 5)

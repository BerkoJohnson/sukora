import re
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from core.models import (
    Student,
    Programme,
    House,
    Dormitory,
    DormitoryRoom,
    DormitoryCapacityException,
    Exeat,
    ExeatCategory,
    ExeatMovement,
    ExeatReconciliation,
    DisciplinaryRecord,
    DisciplinaryCode,
    AcademicYear,
    AcademicTerm,
    HouseMaster,
    StaffRole,
    SchoolConfiguration,
    UserProfile,
    get_user_profile,
    RollCallSession,
    RollCallEntry,
    RollCallNotification,
    RollCallAbsenceFollowUp,
    OperationalSettings,
)
from core.services.roll_call import (
    create_roll_call_session,
    update_entry_status,
    complete_roll_call_session,
    mark_all_present,
    resolve_absence_follow_up,
)

from core.services.reports import get_detailed_report
from core.tasks import expire_unfinished_roll_calls

User = get_user_model()


class DashboardViewTests(TestCase):
    """Integration and unit tests for the enhanced executive dashboard and workspace grid."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username="test_housemaster",
            password="password123",
        )

        # Setup academic year & term
        self.year = AcademicYear.objects.create(
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=300),
            is_current=True,
        )
        self.term = AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=90),
            is_current=True,
        )

        # Programme & House
        self.programme = Programme.objects.create(name="General Science", code="GSCI")
        self.house = House.objects.create(name="Red House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="House 1 Block A",
            gender=Dormitory.GenderBlock.MALE,
            capacity=80,
        )

        # Students
        self.boarder = Student.objects.create(
            admission_no="ADM001",
            index_number="IDX001",
            full_name="Kwame Mensah",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dormitory,
            residency=Student.ResidencyStatus.BOARDING,
        )
        self.day_student = Student.objects.create(
            admission_no="ADM002",
            index_number="IDX002",
            full_name="Ama Osei",
            gender=Student.Gender.FEMALE,
            programme=self.programme,
            residency=Student.ResidencyStatus.DAY,
        )

    def test_unassigned_staff_dashboard_explains_required_access_setup(self):
        user = User.objects.create_user(
            username="unassigned_staff",
            password="password123",
        )
        self.client.force_login(user)

        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Your staff access is not configured yet")
        self.assertContains(response, "Unassigned staff")
        self.assertNotContains(response, "Student Population")

    def test_sign_in_page_makes_no_unchecked_status_claim(self):
        response = self.client.get(reverse("core:login"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "systems operational")

    def test_dashboard_login_required(self):
        """Unauthenticated requests should redirect to login."""
        response = self.client.get("/")
        self.assertEqual(response.status_code, 302)

    def test_dashboard_metrics_context(self):
        """Authenticated dashboard view provides the full 10-metric workspace context."""
        self.client.force_login(self.user)
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)

        # Verify Workspace Grid Metrics in response context
        context = response.context
        self.assertEqual(context["total_boarders"], 1)
        self.assertEqual(context["day_students_count"], 1)
        self.assertEqual(context["total_students"], 2)
        self.assertEqual(context["total_capacity"], 80)
        self.assertEqual(context["occupancy_rate"], 1.2)
        self.assertEqual(context["pending_exeats"], 0)
        self.assertEqual(context["active_out"], 0)
        self.assertEqual(context["overdue_count"], 0)

    def test_dashboard_redesign_preserves_metrics_and_accessible_register_controls(
        self,
    ):
        self.client.force_login(self.user)

        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "<h1")
        self.assertContains(response, "School Administration Dashboard")
        self.assertContains(response, "Dorm occupancy")
        self.assertContains(response, "Student movement & exeats")
        self.assertContains(response, "Care & discipline")
        self.assertContains(response, "Students enrolled")
        self.assertContains(response, "Search exeat register")
        self.assertContains(response, "Filter exeats by status")
        self.assertContains(response, "Recent student exeat and gate activity")
        self.assertContains(response, 'scope="col"')
        self.assertNotContains(response, "Live campus sync")

    def test_dashboard_htmx_partial_render(self):
        """HTMX requests with table_only=1 should return the dashboard_table partial."""
        self.client.force_login(self.user)
        response = self.client.get(
            "/?table_only=1&q=Kwame&status=all", HTTP_HX_REQUEST="true"
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Pass</th>", response.content)

    def test_dashboard_exeat_table_shows_latest_five(self):
        """Dashboard uses the shared exeat table and limits it to the latest five records."""
        self.client.force_login(self.user)
        now = timezone.now()
        created_exeats = [
            Exeat.objects.create(
                exeat_number=f"DASHBOARD-{index:02d}",
                student=self.boarder,
                exeat_type=Exeat.ExeatType.TOWN,
                expected_departure=now + timezone.timedelta(hours=1),
                expected_return=now + timezone.timedelta(hours=3),
                destination="Town",
                reason="Errand",
                status=Exeat.Status.PENDING,
            )
            for index in range(6)
        ]
        for index, exeat in enumerate(created_exeats):
            Exeat.objects.filter(pk=exeat.pk).update(
                created_at=now + timezone.timedelta(seconds=index)
            )

        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["recent_exeats"]), 5)
        self.assertEqual(response.context["total_matching_exeats"], 6)
        self.assertTrue(
            all(
                exeat.user_can_approve_exeat
                for exeat in response.context["recent_exeats"]
            )
        )
        self.assertNotIn(created_exeats[0].exeat_number.encode(), response.content)
        self.assertIn(created_exeats[-1].exeat_number.encode(), response.content)
        self.assertIn(b"Pass</th>", response.content)
        self.assertIn(b"Approve Pass", response.content)
        self.assertIn(b"Reject Request", response.content)
        self.assertIn(b"View Complete Exeat Register", response.content)
        self.assertIn(
            b"<strong>5</strong> of <strong>6</strong> matching records",
            response.content,
        )
        partial_response = self.client.get(
            "/?table_only=1&q=DASHBOARD",
            HTTP_HX_REQUEST="true",
        )
        self.assertContains(
            partial_response,
            'id="dashboard-exeat-total-count" hx-swap-oob="true"',
        )
        self.assertContains(
            partial_response,
            "<strong>5</strong> of <strong>6</strong> matching records",
        )

    def test_dashboard_and_exeat_register_filter_rejected_cancelled_and_unused(self):
        now = timezone.now()
        approver = HouseMaster.objects.create(
            user=self.user,
            full_name="Dashboard Exeat Approver",
            staff_id="DASHBOARD-APPROVER",
            phone_number="0241999000",
            house=self.house,
        )
        exeats = {}
        for status in (
            Exeat.Status.REJECTED,
            Exeat.Status.CANCELLED,
            Exeat.Status.APPROVED,
        ):
            exeats[status] = Exeat.objects.create(
                exeat_number=f"STATUS-{status}",
                student=self.boarder,
                exeat_type=Exeat.ExeatType.TOWN,
                expected_departure=now + timezone.timedelta(hours=1),
                expected_return=now + timezone.timedelta(hours=3),
                destination="Town",
                reason="Status filter test",
                status=status,
                approved_by=approver if status == Exeat.Status.APPROVED else None,
            )
        ExeatReconciliation.objects.create(
            exeat=exeats[Exeat.Status.APPROVED],
            outcome=ExeatReconciliation.Outcome.UNUSED,
            reason="The pass was not used.",
        )
        filters = {
            "rejected": Exeat.Status.REJECTED,
            "cancelled": Exeat.Status.CANCELLED,
            "pass_unused": Exeat.Status.APPROVED,
        }

        self.client.force_login(self.user)
        for status_filter, expected_status in filters.items():
            with self.subTest(status=status_filter):
                dashboard = self.client.get("/", {"status": status_filter})
                self.assertEqual(
                    [exeat.pk for exeat in dashboard.context["recent_exeats"]],
                    [exeats[expected_status].pk],
                )
                register = self.client.get(
                    reverse("core:exeat_list"),
                    {"status": status_filter},
                )
                self.assertEqual(register.status_code, 200)
                self.assertEqual(
                    [exeat.pk for exeat in register.context["exeats"]],
                    [exeats[expected_status].pk],
                )


class HouseOperationsViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="housing_admin",
            password="password123",
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_login(self.user)
        self.programme = Programme.objects.create(name="Agriculture", code="AGRIC")
        self.house = House.objects.create(
            name="Kwame Nkrumah House",
            display_order=1,
        )
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Block A",
            gender=Dormitory.GenderBlock.MALE,
            capacity=2,
        )
        self.housemaster = HouseMaster.objects.create(
            full_name="Master Mensah",
            staff_id="HOUSING-001",
            phone_number="+233200000001",
            house=self.house,
        )

    def create_boarder(self, suffix, room=None, bed_number=None):
        return Student.objects.create(
            admission_no=f"HOUSING-{suffix}",
            index_number=f"IDX-HOUSING-{suffix}",
            full_name=f"Boarder {suffix}",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dormitory,
            room=room,
            bed_number=bed_number,
            residency=Student.ResidencyStatus.BOARDING,
        )

    def test_house_operations_shows_occupancy_and_staff_coverage(self):
        room = DormitoryRoom.objects.create(
            dormitory=self.dormitory,
            name="Room 1",
            capacity=2,
        )
        self.create_boarder("001", room=room, bed_number=1)

        response = self.client.get("/houses/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["total_boarders"], 1)
        self.assertEqual(response.context["total_capacity"], 2)
        self.assertEqual(response.context["overall_occupancy_rate"], 50)
        house = response.context["houses"][0]
        self.assertEqual(house.boarder_count, 1)
        self.assertEqual(house.occupancy_rate, 50)
        self.assertTrue(house.has_housemaster)
        self.assertEqual(house.health_label, "Healthy")
        self.assertContains(response, "House Health")
        self.assertContains(response, "Inspect dormitories and staff")
        self.assertContains(response, "<title>House Operations | SUKORA</title>")

    def test_house_overview_supports_named_houses_without_numeric_identifiers(self):
        self.house.display_order = 2
        self.house.save()
        second_house = House.objects.create(
            name="Akwapim House",
            display_order=1,
        )

        response = self.client.get("/houses/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [house.name for house in response.context["houses"]],
            ["Akwapim House", "Kwame Nkrumah House"],
        )
        self.assertContains(response, "Kwame Nkrumah House")
        self.assertEqual(str(second_house), "Akwapim House")

    def test_house_operations_flags_over_capacity_and_missing_placements(self):
        self.create_boarder("002")
        self.create_boarder("003")
        # Build a historical over-capacity state for the report fixture. New
        # placements are blocked by the capacity guard, so the extra boarder is
        # created before the recorded capacity is corrected downward.
        Dormitory.objects.filter(pk=self.dormitory.pk).update(capacity=4)
        self.dormitory.refresh_from_db()
        self.create_boarder("004")
        self.create_boarder("005")
        Student.objects.filter(admission_no="HOUSING-005").update(dormitory=None)
        Dormitory.objects.filter(pk=self.dormitory.pk).update(capacity=2)
        self.dormitory.refresh_from_db()

        response = self.client.get("/houses/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["unassigned_boarders"], 1)
        house = response.context["houses"][0]
        dormitory = house.dormitories.all()[0]
        self.assertEqual(dormitory.over_capacity_count, 1)
        self.assertEqual(house.unplaced_boarders, 4)
        self.assertEqual(house.health_label, "Critical")
        self.assertIn("Over capacity: Block A", house.attention_items)
        self.assertContains(response, "Placement gaps")
        self.assertContains(response, "over capacity")

    def test_housing_overview_accounts_for_temporary_capacity_and_rooms(self):
        room_a = DormitoryRoom.objects.create(
            dormitory=self.dormitory,
            name="Room A",
            capacity=2,
        )
        room_b = DormitoryRoom.objects.create(
            dormitory=self.dormitory,
            name="Room B",
            capacity=2,
        )
        self.create_boarder("006", room=room_a)
        self.create_boarder("007", room=room_b)
        UserProfile.objects.update_or_create(
            user=self.user,
            defaults={"role": StaffRole.ADMIN},
        )
        DormitoryCapacityException.objects.create(
            dormitory=self.dormitory,
            approved_by=self.user,
            reason="Temporary overflow while another block is repaired.",
            starts_at=timezone.now() - timezone.timedelta(minutes=5),
            ends_at=timezone.now() + timezone.timedelta(days=1),
            additional_capacity=1,
        )
        self.create_boarder("008")

        response = self.client.get("/houses/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["total_capacity"], 3)
        house = response.context["houses"][0]
        dormitory = house.dormitories.all()[0]
        self.assertFalse(dormitory.is_over_capacity)
        self.assertTrue(dormitory.uses_capacity_exception)
        self.assertEqual(dormitory.authorized_capacity, 3)
        self.assertEqual(dormitory.unassigned_room_boarders, 1)
        self.assertEqual(
            {room.boarder_count for room in dormitory.rooms.all()},
            {1},
        )
        self.assertContains(response, "temporary place(s)")
        self.assertContains(response, "3 / 3")
        self.assertNotContains(response, "3 / 2")
        self.assertContains(
            response, "1 boarder(s) in this dormitory have no room assigned."
        )
        self.assertContains(response, "Review placement gaps")
        self.assertContains(response, "Manage capacity exceptions")

    def test_student_registry_filters_missing_housing_and_room_placements(self):
        self.dormitory.capacity = 4
        self.dormitory.save()
        missing_dormitory = self.create_boarder("009")
        missing_room = self.create_boarder("010")
        assigned_room = DormitoryRoom.objects.create(
            dormitory=self.dormitory,
            name="Room C",
            capacity=2,
        )
        mismatched_dorm_boarder = self.create_boarder("011", room=assigned_room)
        other_house = House.objects.create(name="Blue House")
        other_dormitory = Dormitory.objects.create(
            house=other_house,
            name="Block B",
            gender=Dormitory.GenderBlock.MALE,
            capacity=1,
        )
        Student.objects.filter(pk=mismatched_dorm_boarder.pk).update(
            dormitory=other_dormitory,
            room=None,
        )
        Student.objects.filter(pk=missing_dormitory.pk).update(dormitory=None)

        housing_response = self.client.get(
            "/students/?placement=missing_dormitory&house={}".format(self.house.pk)
        )
        room_response = self.client.get(
            "/students/?placement=missing_room&dormitory={}".format(self.dormitory.pk)
        )

        self.assertEqual(housing_response.status_code, 200)
        self.assertEqual(
            set(student.pk for student in housing_response.context["students_page"]),
            {missing_dormitory.pk, mismatched_dorm_boarder.pk},
        )
        self.assertEqual(room_response.status_code, 200)
        self.assertEqual(
            [student.pk for student in room_response.context["students_page"]],
            [missing_room.pk],
        )


@override_settings(EXEAT_ALLOWED_START_HOUR=0, EXEAT_ALLOWED_END_HOUR=24)
class ExeatCreateViewTests(TestCase):
    """Integration tests for the new exeat creation workflow and student autocomplete."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="housemaster_user", password="password123"
        )
        self.client.force_login(self.user)

        self.year = AcademicYear.objects.create(
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=300),
            is_current=True,
        )
        self.term = AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=90),
            is_current=True,
        )

        self.programme = Programme.objects.create(name="General Arts", code="GART")
        self.house = House.objects.create(name="Blue House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Blue Block 1",
            gender=Dormitory.GenderBlock.MALE,
            capacity=100,
        )
        self.housemaster = HouseMaster.objects.create(
            user=self.user,
            full_name="Mr. J. Mensah",
            staff_id="STAFF-001",
            phone_number="+233200000001",
            house=self.house,
        )

        self.boarder = Student.objects.create(
            admission_no="SHS-2026-001",
            index_number="10293847",
            full_name="Kofi Badu",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dormitory,
            residency=Student.ResidencyStatus.BOARDING,
        )
        self.day_student = Student.objects.create(
            admission_no="SHS-2026-002",
            index_number="10293848",
            full_name="Yaa Asantewaa",
            gender=Student.Gender.FEMALE,
            programme=self.programme,
            residency=Student.ResidencyStatus.DAY,
        )

    def test_exeat_create_get(self):
        """GET /exeats/new/ renders the exeat creation form successfully."""
        response = self.client.get("/exeats/new/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "New Exeat Request")
        self.assertContains(
            response,
            "The assigned Housemaster/Housemistress or Senior Housemaster/mistress",
        )
        self.assertContains(response, "Submit for approval")
        self.assertContains(response, "Save on this device")
        self.assertContains(
            response, "A saved draft stays in this browser on this device."
        )
        self.assertContains(response, "@draft-save=")
        self.assertContains(response, "@draft-restore=")
        self.assertContains(response, "form_drafts.js")
        self.assertNotContains(response, "Save & Issue Pass")
        self.assertNotContains(response, "Request Routing & Status")
        self.assertContains(response, 'hx-trigger="input changed delay:250ms"')
        # The category box is drawn like the fields beside it, and its label opens it.
        self.assertContains(response, '<label for="id_category"')
        self.assertIn(
            "w-full", response.context["form"].fields["category"].widget.attrs["class"]
        )

    def test_exeat_list_shows_one_new_exeat_button(self):
        dashboard = self.client.get("/")
        self.assertContains(dashboard, 'aria-label="Quick actions"', count=1)

        response = self.client.get("/exeats/")

        self.assertContains(response, "<span>New Exeat</span>", count=1)
        self.assertContains(response, "min-h-11 sm:min-h-0")
        self.assertNotContains(response, 'aria-label="Quick actions"')

    def test_shared_and_exeat_templates_have_no_tiny_text(self):
        templates = [
            "base.html",
            "components/header_notifications.html",
            "components/header_user_menu.html",
            "components/global_search.html",
            "components/search_results.html",
            "core/exeats/list.html",
            "core/exeats/approvals_hub.html",
            "core/exeats/partials/exeat_table.html",
            "core/exeats/partials/create_form.html",
        ]
        for name in templates:
            with self.subTest(template=name):
                source = (settings.BASE_DIR / "templates" / name).read_text(encoding="utf-8")
                source = re.sub(r"{% comment %}.*?{% endcomment %}", "", source, flags=re.S)
                self.assertNotRegex(source, r"(?<![\w-])text-(?:2xs|\[(?:9|10)px\])")

    def test_configuration_uses_brand_blue_and_operations_dates_start_with_the_day(self):
        templates = settings.BASE_DIR / "templates" / "core"
        for name in ["config/hub.html", "config/partials/classgroups_panel.html"]:
            with self.subTest(template=name):
                source = (templates / name).read_text(encoding="utf-8")
                # Green stays only on status badges and the bulk-add success message.
                source, badges = re.subn(r'bg-emerald-100[^"{}<]*text-emerald-700', "", source)
                self.assertEqual(badges, 6 if name == "config/hub.html" else 0)
                self.assertNotIn("emerald", source.replace("text-emerald-300", ""))
        for name in [
            "config/hub.html",
            "operations/roll_call.html",
            "operations/gate_dashboard.html",
            "operations/sick_bay.html",
            "operations/partials/roll_call_roster.html",
            "operations/partials/gate_verification_card.html",
        ]:
            with self.subTest(template=name):
                source = (templates / name).read_text(encoding="utf-8")
                self.assertNotRegex(source, r"""\|date:["'][^"']*M [dj]""")

    def test_student_search_autocomplete(self):
        """GET /exeats/search-students/?q=Kofi returns Kofi Badu with select action."""
        response = self.client.get("/exeats/search-students/?q=Kofi")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Kofi Badu", response.content)
        self.assertIn(b"Boarder", response.content)

    def test_student_search_matches_nonadjacent_name_tokens(self):
        Student.objects.create(
            admission_no="SHS-2026-003",
            index_number="10293849",
            full_name="Franklin Boateng Berko",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dormitory,
            residency=Student.ResidencyStatus.BOARDING,
        )

        response = self.client.get("/exeats/search-students/", {"q": "Franklin Berko"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Franklin Boateng Berko")

    def test_student_search_excludes_day_students(self):
        response = self.client.get("/exeats/search-students/?q=SHS-2026")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Kofi Badu")
        self.assertNotContains(response, "Yaa Asantewaa")

    def test_exeat_create_does_not_preselect_day_students(self):
        response = self.client.get(
            "/exeats/new/", {"student_id": str(self.day_student.id)}
        )

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["selected_student"])
        self.assertNotContains(response, "Yaa Asantewaa")

    def test_exeat_create_post_success(self):
        """A valid exeat request is submitted pending review without creating gate movement."""
        now = timezone.now()
        data = {
            "student": str(self.boarder.id),
            "exeat_type": Exeat.ExeatType.MEDICAL,
            "expected_departure": (now + timezone.timedelta(hours=1)).strftime(
                "%Y-%m-%dT%H:%M"
            ),
            "expected_return": (now + timezone.timedelta(hours=5)).strftime(
                "%Y-%m-%dT%H:%M"
            ),
            "destination": "Ridge Regional Hospital",
            "reason": "Scheduled dental appointment with dentist.",
            "status": Exeat.Status.APPROVED,
            "approved_by": str(self.housemaster.id),
            "approval_remarks": "Report to clinic master upon return.",
        }
        response = self.client.post("/exeats/new/", data)
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, "/exeats/")

        # Verify record in database
        exeat = Exeat.objects.get(student=self.boarder)
        self.assertEqual(exeat.exeat_type, Exeat.ExeatType.MEDICAL)
        self.assertEqual(exeat.status, Exeat.Status.PENDING)
        self.assertFalse(ExeatMovement.objects.filter(exeat=exeat).exists())

    def test_exeat_create_day_student_rejected(self):
        """POST /exeats/new/ for a Day student must fail validation."""
        now = timezone.now()
        data = {
            "student": str(self.day_student.id),
            "exeat_type": Exeat.ExeatType.TOWN,
            "expected_departure": (now + timezone.timedelta(hours=1)).strftime(
                "%Y-%m-%dT%H:%M"
            ),
            "expected_return": (now + timezone.timedelta(hours=4)).strftime(
                "%Y-%m-%dT%H:%M"
            ),
            "destination": "Town Center",
            "reason": "Personal errands",
            "status": Exeat.Status.APPROVED,
            "approved_by": str(self.housemaster.id),
        }
        response = self.client.post("/exeats/new/", data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Exeat.objects.filter(student=self.day_student).exists())

    def test_exeat_detail_view(self):
        """GET /exeats/<pk>/ renders the printable exeat pass slip."""
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.WEEKEND,
            expected_departure=now,
            expected_return=now + timezone.timedelta(days=2),
            destination="Kumasi",
            reason="Family wedding",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )
        SchoolConfiguration.objects.update_or_create(
            defaults={
                "name": "EDEN SENIOR HIGH SCHOOL",
                "address": "School Road, Atebubu",
                "contact_number": "+233 20 123 4567",
            }
        )
        response = self.client.get(f"/exeats/{exeat.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Student Exeat Pass", response.content)
        self.assertContains(response, "Exeat request")
        self.assertContains(response, 'aria-label="Breadcrumb"')
        self.assertContains(response, 'id="student-details-heading"')
        self.assertContains(response, 'id="leave-plan-heading"')
        self.assertContains(response, 'id="gate-activity-heading"')
        self.assertContains(response, "Pass status")
        self.assertNotContains(response, "Academic policy")
        content = response.content.decode()
        self.assertLess(
            content.index('id="student-details-heading"'),
            content.index('id="leave-plan-heading"'),
        )
        self.assertLess(
            content.index('id="leave-plan-heading"'),
            content.index('id="gate-activity-heading"'),
        )
        self.assertContains(response, "EDEN SENIOR HIGH SCHOOL")
        self.assertContains(response, "School Road, Atebubu")
        self.assertContains(response, "+233 20 123 4567")
        self.assertContains(response, "LOGO")
        self.assertNotContains(response, "SCHOOL NAME")
        self.assertIn(exeat.exeat_number.encode(), response.content)
        self.assertIn(b"Unknown", response.content)

    def test_pending_exeat_detail_shows_academic_policy_checks(self):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.MEDICAL,
            expected_departure=now + timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=5),
            destination="Regional Hospital",
            reason="Medical appointment",
            status=Exeat.Status.PENDING,
        )

        response = self.client.get(f"/exeats/{exeat.pk}/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Academic policy")
        self.assertContains(response, "Medical confirmation")

    def test_exeat_category_is_displayed_in_register_approvals_and_detail(self):
        profile = get_user_profile(self.user)
        profile.role = StaffRole.HOUSEMASTER
        profile.save(update_fields=["role"])
        category = ExeatCategory.objects.create(
            code="other-authorized",
            name="Other Authorized",
        )
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.MEDICAL,
            category=category,
            expected_departure=now + timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=3),
            destination="QA test destination",
            reason="QA-only test request.",
            status=Exeat.Status.PENDING,
        )

        register_response = self.client.get("/exeats/")
        approvals_response = self.client.get("/exeats/pending-approvals/")
        detail_response = self.client.get(f"/exeats/{exeat.pk}/")

        self.assertEqual(register_response.status_code, 200)
        register_html = register_response.content.decode()
        self.assertRegex(
            register_html,
            rf"(?s)<tr[^>]*>.*?{re.escape(exeat.exeat_number)}.*?"
            r"<td[^>]*>\s*Other Authorized\s*</td>.*?</tr>",
        )
        self.assertEqual(approvals_response.status_code, 200)
        approvals_html = approvals_response.content.decode()
        pass_number_index = approvals_html.index(exeat.exeat_number)
        card_start = approvals_html.rfind("<div x-data=", 0, pass_number_index)
        next_card_start = approvals_html.find("<div x-data=", pass_number_index)
        approval_card = approvals_html[
            card_start : next_card_start if next_card_start != -1 else None
        ]
        self.assertIn("Leave Category", approval_card)
        self.assertIn("Other Authorized", approval_card)
        self.assertNotIn("Medical Exeat", approval_card)
        self.assertEqual(detail_response.status_code, 200)
        self.assertRegex(
            detail_response.content.decode(),
            r"(?s)Leave category</dt>\s*<dd[^>]*>\s*Other Authorized\s*</dd>",
        )

    def test_rejected_exeat_detail_renders_rejection_reason(self):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.WEEKEND,
            expected_departure=now,
            expected_return=now + timezone.timedelta(days=2),
            destination="Kumasi",
            reason="Family wedding",
            status=Exeat.Status.REJECTED,
            approved_by=self.housemaster,
            approval_remarks="Schedule conflicts with examinations.",
        )

        response = self.client.get(f"/exeats/{exeat.pk}/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "REQUEST REJECTED")
        self.assertContains(response, "bg-rose-50/80")
        self.assertContains(response, "Schedule conflicts with examinations.")

    def test_overdue_exeat_detail_uses_warning_colors(self):
        """An overdue student-out pass is not presented as a valid green pass."""
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(hours=5),
            expected_return=now - timezone.timedelta(hours=1),
            destination="Town",
            reason="Errand",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )
        ExeatMovement.objects.create(
            exeat=exeat,
            actual_departure=now - timezone.timedelta(hours=3),
        )

        response = self.client.get(f"/exeats/{exeat.pk}/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "PASS OVERDUE")
        self.assertContains(response, "bg-rose-50/80")
        self.assertContains(response, "text-rose-900")
        self.assertNotContains(response, "PASS ISSUED · VALID")

    def test_exeat_quick_actions(self):
        """POST /exeats/<pk>/action/<action>/ correctly transitions gate movement and status."""
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now,
            expected_return=now + timezone.timedelta(hours=4),
            destination="Town Clinic",
            reason="Checkup",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )

        # Housemasters cannot perform gate movement actions.
        dep_resp = self.client.post(f"/exeats/{exeat.pk}/action/departure/", {"handover": "alone"})
        self.assertEqual(dep_resp.status_code, 302)
        self.assertFalse(ExeatMovement.objects.filter(exeat=exeat).exists())

        profile = get_user_profile(self.user)
        profile.role = StaffRole.GATE_OFFICER
        profile.save(update_fields=["role"])
        dep_resp = self.client.post(
            f"/operations/gate/{exeat.pk}/departure/",
            {"handover": "alone"},
            follow=True,
        )
        self.assertEqual(dep_resp.status_code, 200)
        exeat.refresh_from_db()
        self.assertIsNotNone(exeat.movement.actual_departure)
        self.assertIsNone(exeat.movement.actual_return)

        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        cancel_resp = self.client.post(f"/exeats/{exeat.pk}/action/cancel/")
        self.assertEqual(cancel_resp.status_code, 302)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)
        self.assertIsNone(exeat.movement.actual_return)
        list_resp = self.client.get("/exeats/")
        self.assertNotIn(b"<span>Cancel Pass</span>", list_resp.content)

        # 2. Log Gate Return
        ret_resp = self.client.post(
            f"/operations/gate/{exeat.pk}/return/",
            follow=True,
        )
        self.assertEqual(ret_resp.status_code, 200)
        exeat.refresh_from_db()
        self.assertIsNotNone(exeat.movement.actual_return)
        self.assertEqual(exeat.movement.state_display, "Returned")

    def test_gate_departure_is_blocked_until_scheduled_time(self):
        """Gate departure is unavailable before its scheduled time, then succeeds."""
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=3),
            destination="Town",
            reason="Errand",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )

        profile = get_user_profile(self.user)
        profile.role = StaffRole.GATE_OFFICER
        profile.save(update_fields=["role"])

        early_response = self.client.post(
            f"/operations/gate/{exeat.pk}/departure/",
            {"handover": "alone"},
            follow=True,
        )

        self.assertEqual(early_response.status_code, 200)
        self.assertFalse(ExeatMovement.objects.filter(exeat=exeat).exists())

        exeat.expected_departure = now - timezone.timedelta(minutes=1)
        exeat.save(update_fields=["expected_departure"])
        departure_response = self.client.post(
            f"/operations/gate/{exeat.pk}/departure/",
            {"handover": "alone"},
            follow=True,
        )

        self.assertEqual(departure_response.status_code, 200)
        movement = ExeatMovement.objects.get(exeat=exeat)
        self.assertIsNotNone(movement.actual_departure)

    def test_exeat_tables_recalculate_overdue_status_on_each_request(self):
        """Overdue status and table filters use the current time on every request."""
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now,
            expected_return=now + timezone.timedelta(minutes=30),
            destination="Town",
            reason="Errand",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )
        ExeatMovement.objects.create(exeat=exeat, actual_departure=now)

        dashboard_before = self.client.get(
            "/?table_only=1&status=overdue", HTTP_HX_REQUEST="true"
        )
        list_before = self.client.get("/exeats/?status=overdue", HTTP_HX_REQUEST="true")
        self.assertNotIn(exeat.exeat_number.encode(), dashboard_before.content)
        self.assertNotIn(exeat.exeat_number.encode(), list_before.content)

        exeat.expected_departure = now - timezone.timedelta(hours=1)
        exeat.expected_return = now - timezone.timedelta(minutes=15)
        exeat.save(update_fields=["expected_departure", "expected_return"])
        dashboard_after = self.client.get(
            "/?table_only=1&status=overdue", HTTP_HX_REQUEST="true"
        )
        list_after = self.client.get("/exeats/?status=overdue", HTTP_HX_REQUEST="true")
        self.assertIn(exeat.exeat_number.encode(), dashboard_after.content)
        self.assertIn(exeat.exeat_number.encode(), list_after.content)
        self.assertIn(b"Overdue", dashboard_after.content)
        self.assertIn(b"Overdue", list_after.content)

        dashboard_all = self.client.get(
            "/?table_only=1&status=all", HTTP_HX_REQUEST="true"
        )
        list_all = self.client.get("/exeats/")
        self.assertIn(exeat.exeat_number.encode(), dashboard_all.content)
        self.assertIn(exeat.exeat_number.encode(), list_all.content)
        self.assertIn(b"Overdue", dashboard_all.content)
        self.assertIn(b"Overdue", list_all.content)

    def test_pass_past_return_without_departure_is_unresolved_not_overdue(self):
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(hours=3),
            expected_return=now - timezone.timedelta(hours=1),
            destination="Town",
            reason="Errand",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )

        register = self.client.get("/exeats/?status=unresolved")
        self.assertContains(register, exeat.exeat_number)
        self.assertContains(register, "Pass Unresolved")
        self.assertEqual(exeat.current_state, "Pass Unresolved")
        self.assertContains(register, "Reconcile Missing Movement")

    def test_non_approved_passes_past_return_are_not_unresolved(self):
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        now = timezone.now()
        passes = []
        for status in (
            Exeat.Status.PENDING,
            Exeat.Status.REJECTED,
            Exeat.Status.CANCELLED,
        ):
            passes.append(
                Exeat.objects.create(
                    student=self.boarder,
                    exeat_type=Exeat.ExeatType.TOWN,
                    expected_departure=now - timezone.timedelta(hours=3),
                    expected_return=now - timezone.timedelta(hours=1),
                    destination="Town",
                    reason="Errand",
                    status=status,
                )
            )

        register = self.client.get("/exeats/?status=unresolved")

        for exeat in passes:
            self.assertNotEqual(exeat.current_state, "Pass Unresolved")
            self.assertNotContains(register, exeat.exeat_number)

    def test_reconciliation_records_unused_pass_without_gate_events(self):
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(hours=3),
            expected_return=now - timezone.timedelta(hours=1),
            destination="Town",
            reason="Errand",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )

        response = self.client.post(
            f"/exeats/{exeat.pk}/reconcile/",
            {
                "outcome": "unused",
                "reason": "Student confirmed they did not leave campus.",
            },
        )

        self.assertEqual(response.status_code, 302)
        reconciliation = ExeatReconciliation.objects.get(exeat=exeat)
        self.assertEqual(reconciliation.reconciled_by, self.user)
        self.assertEqual(exeat.current_state, "Pass Unused")
        self.assertFalse(
            ExeatMovement.objects.filter(
                exeat=exeat, actual_departure__isnull=False
            ).exists()
        )
        detail = self.client.get(f"/exeats/{exeat.pk}/")
        self.assertContains(detail, "Movement reconciliation")
        self.assertContains(detail, "Student confirmed they did not leave campus.")

    def test_reconciliation_form_disables_and_clears_times_for_unused_pass(self):
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(hours=3),
            expected_return=now - timezone.timedelta(hours=1),
            destination="Town",
            reason="Errand",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )

        response = self.client.get(f"/exeats/{exeat.pk}/reconcile/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "outcome: 'unused'")
        self.assertContains(response, "clearUnusedTimes()")
        self.assertEqual(response.content.count(b":disabled="), 2)

    def test_reconciled_student_out_can_be_logged_back_in_without_fake_departure(self):
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(hours=3),
            expected_return=now - timezone.timedelta(hours=1),
            destination="Town",
            reason="Errand",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )
        response = self.client.post(
            f"/exeats/{exeat.pk}/reconcile/",
            {
                "outcome": "student_out",
                "actual_departure": (now - timezone.timedelta(hours=2)).strftime(
                    "%Y-%m-%dT%H:%M"
                ),
                "reason": "Housemaster confirmed the student is still away by telephone.",
            },
        )
        self.assertEqual(response.status_code, 302)
        reconciliation = ExeatReconciliation.objects.get(exeat=exeat)
        self.assertEqual(exeat.current_state, "OVERDUE (Reconciled)")
        overdue_list = self.client.get("/exeats/?status=overdue")
        self.assertContains(overdue_list, exeat.exeat_number)
        gate_dashboard = self.client.get("/operations/gate/dashboard/")
        self.assertEqual(gate_dashboard.status_code, 200)
        self.assertContains(gate_dashboard, "Currently Departed")
        self.assertContains(gate_dashboard, exeat.exeat_number)

        returned = self.client.post(f"/exeats/{exeat.pk}/action/return/")

        self.assertEqual(returned.status_code, 302)
        reconciliation.refresh_from_db()
        self.assertEqual(reconciliation.outcome, ExeatReconciliation.Outcome.RETURNED)
        self.assertEqual(reconciliation.return_recorded_by, self.user)
        self.assertIsNotNone(reconciliation.actual_return)
        exeat.refresh_from_db()
        self.assertEqual(exeat.current_state, "Returned (Reconciled)")
        returned_list = self.client.get("/exeats/?status=returned")
        self.assertContains(returned_list, exeat.exeat_number)
        self.assertFalse(
            ExeatMovement.objects.filter(
                exeat=exeat, actual_departure__isnull=False
            ).exists()
        )

    def test_return_cannot_infer_a_missing_departure(self):
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Town",
            reason="Errand",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )

        response = self.client.post(f"/exeats/{exeat.pk}/action/return/")

        self.assertEqual(response.status_code, 302)
        self.assertFalse(ExeatMovement.objects.filter(exeat=exeat).exists())

    def test_rejected_exeat_cannot_be_cancelled(self):
        """Rejected passes have no cancel action and cannot be cancelled directly."""
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=timezone.now(),
            expected_return=timezone.now() + timezone.timedelta(hours=2),
            destination="Town",
            reason="Errand",
            status=Exeat.Status.REJECTED,
        )

        list_response = self.client.get("/exeats/?status=Rejected")
        self.assertNotIn(b"<span>Cancel Pass</span>", list_response.content)

        cancel_response = self.client.post(f"/exeats/{exeat.pk}/action/cancel/")

        self.assertEqual(cancel_response.status_code, 302)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.REJECTED)

    def test_exeat_list_filtering(self):
        """GET /exeats/ filters properly by type and status."""
        now = timezone.now()
        medical_exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.MEDICAL,
            expected_departure=now,
            expected_return=now + timezone.timedelta(hours=2),
            destination="Hospital",
            reason="Care",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )
        town_exeat = Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now,
            expected_return=now + timezone.timedelta(hours=3),
            destination="Town",
            reason="Errand",
            status=Exeat.Status.PENDING,
        )

        # Filter by type=Medical
        resp_med = self.client.get("/exeats/?type=Medical")
        self.assertEqual(resp_med.status_code, 200)
        self.assertIn(medical_exeat.exeat_number.encode(), resp_med.content)
        self.assertNotIn(town_exeat.exeat_number.encode(), resp_med.content)
        self.assertContains(
            resp_med, "Showing <strong>1</strong> of <strong>1</strong> records"
        )

        # Filter by status=Pending
        resp_pending = self.client.get("/exeats/?status=Pending")
        self.assertEqual(resp_pending.status_code, 200)
        self.assertIn(town_exeat.exeat_number.encode(), resp_pending.content)
        self.assertNotIn(medical_exeat.exeat_number.encode(), resp_pending.content)
        self.assertContains(
            resp_pending, "Showing <strong>1</strong> of <strong>1</strong> records"
        )

        resp_htmx = self.client.get("/exeats/?type=Medical", HTTP_HX_REQUEST="true")
        self.assertContains(resp_htmx, 'id="exeat-total-count" hx-swap-oob="true"')
        self.assertContains(
            resp_htmx, "Showing <strong>1</strong> of <strong>1</strong> records"
        )

    def test_exeat_actions_button_names_its_student_and_opens_a_menu(self):
        now = timezone.now()
        Exeat.objects.create(
            student=self.boarder,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=3),
            destination="Town",
            reason="Errand",
            status=Exeat.Status.PENDING,
        )

        response = self.client.get("/exeats/")

        # One button per request: phones restyle the same row, not a second copy.
        self.assertContains(
            response, f'aria-label="Actions for {self.boarder.full_name}"', count=1
        )
        self.assertContains(response, ':aria-expanded="menuOpen.toString()"', count=1)
        self.assertContains(response, "View Pass Slip", count=1)

    def test_exeat_register_paginates_all_matching_records(self):
        """Exeat Register paginates the full matching queryset and keeps accurate totals."""
        now = timezone.now()
        for index in range(101):
            Exeat.objects.create(
                exeat_number=f"REGISTER-{index:03d}",
                student=self.boarder,
                exeat_type=Exeat.ExeatType.TOWN,
                expected_departure=now + timezone.timedelta(hours=1),
                expected_return=now + timezone.timedelta(hours=3),
                destination="Town",
                reason="Errand",
                status=Exeat.Status.PENDING,
            )

        response = self.client.get("/exeats/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["exeats"].paginator.count, 101)
        self.assertEqual(len(response.context["exeats"]), 10)
        self.assertContains(
            response, "Showing <strong>10</strong> of <strong>101</strong> records"
        )
        self.assertContains(response, 'aria-label="Table pagination"')
        self.assertContains(response, 'hx-get="?page=2"')
        self.assertContains(response, 'hx-target="#exeat-table"')

        last_page = self.client.get("/exeats/?page=11")
        self.assertEqual(last_page.status_code, 200)
        self.assertEqual(len(last_page.context["exeats"]), 1)
        self.assertContains(
            last_page, "Showing <strong>1</strong> of <strong>101</strong> records"
        )
        self.assertIn(b"REGISTER-000", last_page.content)

        htmx_page = self.client.get(
            "/exeats/?type=Town&page=2",
            HTTP_HX_REQUEST="true",
            HTTP_HX_TARGET="exeat-table",
        )
        self.assertEqual(htmx_page.status_code, 200)
        self.assertTemplateUsed(htmx_page, "core/exeats/partials/exeat_table.html")
        self.assertNotContains(htmx_page, "<!DOCTYPE html>")
        self.assertContains(htmx_page, 'hx-get="?type=Town&page=1"')


class ConductViewTests(TestCase):
    """Integration tests for Disciplinary Incident recording and Conduct Register views."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="conduct_master", password="password123"
        )
        self.client.force_login(self.user)

        self.year = AcademicYear.objects.create(
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=300),
            is_current=True,
        )
        self.term = AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=90),
            is_current=True,
        )

        self.programme = Programme.objects.create(name="General Arts", code="GART")
        self.house = House.objects.create(name="Blue House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Blue Block 1",
            gender=Dormitory.GenderBlock.MALE,
            capacity=100,
        )
        self.housemaster = HouseMaster.objects.create(
            user=self.user,
            full_name="Mr. J. Mensah",
            staff_id="STAFF-001",
            phone_number="+233200000001",
            house=self.house,
        )

        self.student = Student.objects.create(
            admission_no="SHS-2026-001",
            index_number="10293847",
            full_name="Kofi Badu",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dormitory,
            residency=Student.ResidencyStatus.BOARDING,
        )

    def test_conduct_list_view_get(self):
        """GET /conduct/ renders the disciplinary register with top metrics and records."""
        DisciplinaryRecord.objects.create(
            student=self.student,
            offense="Overstayed Exeat",
            severity=DisciplinaryRecord.Severity.MAJOR,
            action_taken="Campus grounding for 2 weeks",
            logged_by=self.housemaster,
        )
        response = self.client.get("/conduct/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "<h1", count=1)
        self.assertContains(response, "Conduct Register</h1>")
        self.assertIn(b"Student Conduct", response.content)
        self.assertEqual(response.context["total_incidents"], 1)
        self.assertEqual(response.context["major_count"], 1)
        self.assertEqual(response.context["critical_count"], 0)
        self.assertContains(
            response, "Showing <strong>1</strong> of <strong>1</strong> incident logs"
        )
        self.assertContains(
            response,
            "input changed delay:300ms from:input[name='q']",
        )

    def test_conduct_list_filtering_and_htmx(self):
        """GET /conduct/ filters correctly by severity and query, and supports HTMX partials."""
        DisciplinaryRecord.objects.create(
            student=self.student,
            offense="Sneaking Out of Compound",
            severity=DisciplinaryRecord.Severity.CRITICAL,
            action_taken="Internal suspension for 1 week",
            logged_by=self.housemaster,
        )
        DisciplinaryRecord.objects.create(
            student=self.student,
            offense="Missing Roll Call",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Compound sweeping duty",
            logged_by=self.housemaster,
        )

        # Filter by severity=Critical
        resp = self.client.get("/conduct/?severity=Critical")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Sneaking Out of Compound", resp.content)
        self.assertNotIn(b"Missing Roll Call", resp.content)

        # Filter by query search (table partial reload)
        resp_q = self.client.get("/conduct/?q=Sweeping", HTTP_HX_REQUEST="true")
        self.assertEqual(resp_q.status_code, 200)
        self.assertIn(b"Missing Roll Call", resp_q.content)
        self.assertNotIn(b"Sneaking Out of Compound", resp_q.content)
        self.assertContains(resp_q, 'id="conduct-total-count" hx-swap-oob="true"')
        self.assertContains(
            resp_q, "Showing <strong>1</strong> of <strong>1</strong> incident logs"
        )

        # HTMX search by student name
        resp_htmx = self.client.get("/conduct/?q=Kofi", HTTP_HX_REQUEST="true")
        self.assertEqual(resp_htmx.status_code, 200)
        self.assertIn(b"Kofi Badu", resp_htmx.content)

    def test_conduct_register_paginates_filtered_records(self):
        for index in range(16):
            DisciplinaryRecord.objects.create(
                student=self.student,
                offense=f"Pagination incident {index:02d}",
                severity=DisciplinaryRecord.Severity.MAJOR,
                action_taken="Follow-up",
                logged_by=self.housemaster,
            )

        first_page = self.client.get("/conduct/?severity=Major")
        self.assertEqual(first_page.status_code, 200)
        self.assertEqual(first_page.context["records"].paginator.count, 16)
        self.assertEqual(len(first_page.context["records"]), 10)
        self.assertContains(
            first_page,
            "Showing <strong>10</strong> of <strong>16</strong> incident logs",
        )
        first_page_offenses = {
            record.offense for record in first_page.context["records"]
        }

        second_page = self.client.get("/conduct/?severity=Major&page=2")
        self.assertEqual(second_page.status_code, 200)
        self.assertEqual(len(second_page.context["records"]), 6)
        second_page_offenses = {
            record.offense for record in second_page.context["records"]
        }
        self.assertTrue(first_page_offenses.isdisjoint(second_page_offenses))
        self.assertEqual(
            first_page_offenses | second_page_offenses,
            {f"Pagination incident {index:02d}" for index in range(16)},
        )
        self.assertContains(second_page, "severity=Major&page=1")

    def test_conduct_register_period_filter_scopes_records_and_stats(self):
        """The Period filter scopes the register and top stats by term and academic year."""
        DisciplinaryRecord.objects.create(
            student=self.student,
            offense="Current Term Incident",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Compound duty",
            logged_by=self.housemaster,
            academic_term=self.term,
        )

        past_year = AcademicYear.objects.create(
            start_date=timezone.now().date() - timezone.timedelta(days=400),
            end_date=timezone.now().date() - timezone.timedelta(days=40),
        )
        past_term = AcademicTerm.objects.create(
            academic_year=past_year,
            term=AcademicTerm.TermChoice.TERM_2,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=timezone.now().date() - timezone.timedelta(days=400),
            end_date=timezone.now().date() - timezone.timedelta(days=40),
        )
        DisciplinaryRecord.objects.bulk_create(
            [
                DisciplinaryRecord(
                    student=self.student,
                    offense="Past Term Incident",
                    severity=DisciplinaryRecord.Severity.MAJOR,
                    action_taken="Grounding",
                    logged_by=self.housemaster,
                    academic_term=past_term,
                )
            ]
        )

        # Default scope is all time and surfaces both records.
        default_page = self.client.get("/conduct/")
        self.assertContains(default_page, "Current Term Incident")
        self.assertContains(default_page, "Past Term Incident")
        self.assertContains(default_page, "All time")
        self.assertEqual(default_page.context["total_incidents"], 2)
        self.assertEqual(default_page.context["period_kind"], "all")

        # Scoped to the current term.
        current_page = self.client.get("/conduct/?period=current")
        self.assertContains(current_page, "Current Term Incident")
        self.assertNotContains(current_page, "Past Term Incident")
        self.assertEqual(current_page.context["period_kind"], "current")
        self.assertEqual(current_page.context["total_incidents"], 1)

        # Scoped to the whole past academic year.
        year_page = self.client.get(f"/conduct/?period=year:{past_year.pk}")
        self.assertContains(year_page, "Past Term Incident")
        self.assertNotContains(year_page, "Current Term Incident")
        self.assertEqual(year_page.context["period_kind"], "year")
        self.assertEqual(year_page.context["total_incidents"], 1)

        # Scoped to a single specific term.
        term_page = self.client.get(f"/conduct/?period=term:{past_term.pk}")
        self.assertContains(term_page, "Past Term Incident")
        self.assertNotContains(term_page, "Current Term Incident")
        self.assertEqual(term_page.context["period_kind"], "term")

        # HTMX filter updates also refresh the KPI stat strip out-of-band.
        htmx_page = self.client.get("/conduct/?period=current", HTTP_HX_REQUEST="true")
        self.assertContains(htmx_page, 'id="conduct-stats" hx-swap-oob="true"')
        self.assertContains(htmx_page, 'id="conduct-total-count" hx-swap-oob="true"')

    def test_register_offers_full_incident_link(self):
        """Register rows link to the incident detail drawer endpoint."""
        record = DisciplinaryRecord.objects.create(
            student=self.student,
            offense="Missing Roll Call",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Compound duty",
            logged_by=self.housemaster,
        )
        response = self.client.get("/conduct/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f'hx-get="{reverse("core:incident_detail", args=[record.pk])}"',
        )
        self.assertContains(response, "View Full Incident")

    def test_incident_detail_view_returns_full_record(self):
        """GET /conduct/<pk>/detail/ renders the full incident detail drawer."""
        record = DisciplinaryRecord.objects.create(
            student=self.student,
            offense="Overstayed Exeat",
            description="Returned from town 3 hours after the approved return time.",
            severity=DisciplinaryRecord.Severity.MAJOR,
            action_taken="Campus grounding for 2 weeks",
            logged_by=self.housemaster,
            correction_note="Sanction reduced after appeal.",
        )
        response = self.client.get(
            reverse("core:incident_detail", args=[record.pk]),
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(
            response, "core/conduct/partials/incident_detail_drawer.html"
        )
        self.assertContains(
            response, "Returned from town 3 hours after the approved return time."
        )
        self.assertContains(response, "Sanction reduced after appeal.")
        self.assertContains(response, "Campus grounding for 2 weeks")

    def test_incident_detail_view_scoped_to_user_house(self):
        """Records outside the user's house are not reachable via the detail endpoint."""
        other_house = House.objects.create(name="Green House")
        other_student = Student.objects.create(
            admission_no="SHS-2026-999",
            index_number="90000001",
            full_name="Ama Other",
            gender=Student.Gender.FEMALE,
            programme=self.programme,
            house=other_house,
            residency=Student.ResidencyStatus.DAY,
        )
        other_record = DisciplinaryRecord.objects.create(
            student=other_student,
            offense="Truancy",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Warning",
            logged_by=self.housemaster,
        )
        response = self.client.get(
            reverse("core:incident_detail", args=[other_record.pk]),
        )
        self.assertEqual(response.status_code, 404)

    def test_conduct_list_uses_centered_incident_detail_modal(self):
        """Conduct Register renders #conduct-detail-dialog as a bounded centered modal."""
        response = self.client.get(reverse("core:conduct_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<dialog id="conduct-detail-dialog"')
        self.assertContains(
            response, 'data-modal-open-on-swap="#incident-detail-panel"'
        )
        self.assertContains(response, "max-w-lg max-h-[90vh]")
        self.assertNotContains(response, "fixed inset-y-0 right-0 m-0 flex h-screen")

    def test_incident_detail_view_direct_navigation_redirects_to_conduct_modal(self):
        """Non-HTMX GET /conduct/<pk>/detail/ redirects to /conduct/?incident=<pk> inside base layout."""
        record = DisciplinaryRecord.objects.create(
            student=self.student,
            offense="Unauthorized Exit",
            description="Left compound without an approved exeat.",
            severity=DisciplinaryRecord.Severity.MAJOR,
            action_taken="Two weeks internal suspension",
            logged_by=self.housemaster,
        )
        detail_url = reverse("core:incident_detail", args=[record.pk])
        expected_redirect = f"{reverse('core:conduct_list')}?incident={record.pk}"

        redirect_response = self.client.get(detail_url)
        self.assertRedirects(
            redirect_response,
            expected_redirect,
            fetch_redirect_response=False,
        )

        followed_response = self.client.get(detail_url, follow=True)
        self.assertEqual(followed_response.status_code, 200)
        self.assertTemplateUsed(followed_response, "base.html")
        self.assertTemplateUsed(followed_response, "core/conduct/list.html")
        self.assertTemplateUsed(
            followed_response, "core/conduct/partials/incident_detail_drawer.html"
        )
        self.assertContains(followed_response, 'data-modal-auto-open="true"')
        self.assertContains(followed_response, "Unauthorized Exit")

    def test_incident_create_view_get(self):
        """GET /conduct/new/ renders the incident recording form."""
        response = self.client.get(f"/conduct/new/?student_id={self.student.id}")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Record Student Conduct Infraction", response.content)
        self.assertIn(b"Kofi Badu", response.content)
        self.assertContains(response, 'hx-trigger="input changed delay:250ms"')
        self.assertNotIn(b"Reporting Authority", response.content)
        self.assertNotIn("logged_by", response.context["form"].fields)

    def test_incident_create_view_uses_configured_disciplinary_codes(self):
        """The incident form and guide use tenant-configured disciplinary categories."""
        DisciplinaryCode.objects.create(
            code="custom-lateness",
            name="Lateness",
            severity=DisciplinaryCode.Severity.MINOR,
            default_action="Counsel the student and notify the house staff",
            is_active=True,
        )
        DisciplinaryCode.objects.create(
            code="custom-bullying",
            name="Bullying or threatening another person",
            severity=DisciplinaryCode.Severity.MAJOR,
            default_action="Investigate immediately and involve guardians",
            is_active=True,
        )

        response = self.client.get(f"/conduct/new/?student_id={self.student.id}")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Quick conduct categories (click to fill)")
        self.assertContains(response, "Lateness")
        self.assertContains(response, "Counsel the student and notify the house staff")
        self.assertContains(response, "Bullying or threatening another person")
        self.assertContains(response, "Investigate immediately and involve guardians")

    def test_incident_create_view_hides_reporting_authority_for_house_tutor(self):
        """House tutors do not see or choose the reporting Housemaster field."""
        tutor = User.objects.create_user(
            username="conduct_tutor", password="password123"
        )
        UserProfile.objects.filter(user=tutor).update(role=StaffRole.HOUSE_TUTOR)
        HouseMaster.objects.create(
            user=tutor,
            full_name="Conduct Tutor",
            staff_id="CONDUCT-TUTOR-1",
            phone_number="+233200000004",
            house=self.house,
        )
        self.client.force_login(tutor)

        response = self.client.get(f"/conduct/new/?student_id={self.student.id}")

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"Reporting Authority", response.content)
        self.assertNotIn(b"Logging Housemaster", response.content)

    def test_incident_create_view_defaults_reporting_authority_for_senior_housemaster(
        self,
    ):
        """Senior Housemasters also default the reporting authority to their own profile."""
        senior_user = User.objects.create_user(
            username="senior_master", password="password123"
        )
        senior_housemaster = HouseMaster.objects.create(
            user=senior_user,
            full_name="Senior Housemaster",
            staff_id="STAFF-SENIOR",
            phone_number="+233200000002",
            is_senior_housemaster=True,
        )
        self.client.force_login(senior_user)

        response = self.client.get(f"/conduct/new/?student_id={self.student.id}")

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"Reporting Authority", response.content)
        self.assertNotIn("logged_by", response.context["form"].fields)

    def test_incident_create_view_post_sets_logged_by_from_creator(self):
        """The creator's Housemaster record is used regardless of submitted authority."""
        other_housemaster = HouseMaster.objects.create(
            full_name="Other Housemaster",
            staff_id="STAFF-OTHER",
            phone_number="+233200000003",
            house=self.house,
        )
        data = {
            "student": str(self.student.id),
            "offense": "Missing Roll Call",
            "severity": DisciplinaryRecord.Severity.MINOR,
            "action_taken": "Warning",
            "description": "",
            "logged_by": str(other_housemaster.id),
        }

        response = self.client.post("/conduct/new/", data)

        self.assertRedirects(response, "/conduct/")
        record = DisciplinaryRecord.objects.get(
            student=self.student, offense="Missing Roll Call"
        )
        self.assertEqual(record.logged_by, self.housemaster)

    def test_incident_create_view_post_success(self):
        """POST /conduct/new/ creates a DisciplinaryRecord and redirects to conduct register."""
        data = {
            "student": str(self.student.id),
            "offense": "Possession of Unauthorized Electronics",
            "severity": DisciplinaryRecord.Severity.MAJOR,
            "action_taken": "Confiscation till term end and parental notification",
            "description": "Smartphone found in locker during unannounced inspection.",
            "logged_by": str(self.housemaster.id),
        }
        response = self.client.post("/conduct/new/", data)
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, "/conduct/")

        record = DisciplinaryRecord.objects.get(student=self.student)
        self.assertEqual(record.offense, "Possession of Unauthorized Electronics")
        self.assertEqual(record.severity, DisciplinaryRecord.Severity.MAJOR)
        self.assertEqual(record.academic_term, self.term)

    def test_conduct_list_filters_by_status_and_source(self):
        """Conduct register filters by active/corrected status and incident source."""
        # 1. Direct record (active)
        r1 = DisciplinaryRecord.objects.create(
            student=self.student,
            offense="Direct infraction",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Sweeping",
            logged_by=self.housemaster,
            academic_term=self.term,
        )
        # 2. Corrected record
        r2 = DisciplinaryRecord.objects.create(
            student=self.student,
            offense="Corrected infraction",
            severity=DisciplinaryRecord.Severity.MAJOR,
            action_taken="Detention",
            logged_by=self.housemaster,
            academic_term=self.term,
            corrected_at=timezone.now(),
            correction_note="Corrected on appeal",
        )

        # Status: active only
        resp_active = self.client.get("/conduct/?status=active")
        self.assertContains(resp_active, "Direct infraction")
        self.assertNotContains(resp_active, "Corrected infraction")

        # Status: corrected only
        resp_corrected = self.client.get("/conduct/?status=corrected")
        self.assertContains(resp_corrected, "Corrected infraction")
        self.assertNotContains(resp_corrected, "Direct infraction")

        # Source: direct only
        resp_direct = self.client.get("/conduct/?source=direct")
        self.assertContains(resp_direct, "Direct infraction")

    def test_conduct_export_csv_respects_filters(self):
        """GET /conduct/export/ streams a CSV file with filtered records."""
        DisciplinaryRecord.objects.create(
            student=self.student,
            offense="Exportable Offense",
            severity=DisciplinaryRecord.Severity.CRITICAL,
            action_taken="Disciplinary Committee referral",
            logged_by=self.housemaster,
            academic_term=self.term,
        )
        response = self.client.get("/conduct/export/?severity=Critical")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn(
            'attachment; filename="conduct_and_logs.csv"',
            response["Content-Disposition"],
        )
        content = response.content.decode("utf-8")
        self.assertIn("Date Logged,Admission No,Student Name", content)
        self.assertIn("Exportable Offense", content)
        self.assertIn("Kofi Badu", content)
        self.assertIn("Critical", content)

    def test_conduct_list_annotates_repeat_offender_counts(self):
        """Repeat offenders are annotated with their incident count in term."""
        DisciplinaryRecord.objects.create(
            student=self.student,
            offense="Incident One",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Sweeping",
            logged_by=self.housemaster,
            academic_term=self.term,
        )
        DisciplinaryRecord.objects.create(
            student=self.student,
            offense="Incident Two",
            severity=DisciplinaryRecord.Severity.MAJOR,
            action_taken="Grounding",
            logged_by=self.housemaster,
            academic_term=self.term,
        )
        response = self.client.get("/conduct/?period=current")
        self.assertEqual(response.status_code, 200)
        # Should render the repeat badge "2x in term"
        self.assertContains(response, "2x in term")

    def test_incident_create_modal_returns_partial(self):
        """GET /conduct/new/?modal=1 via HTMX returns the modal body partial."""
        response = self.client.get(
            f"/conduct/new/?modal=1&student_id={self.student.id}",
            HTTP_HX_REQUEST="true",
            HTTP_HX_TARGET="incident-modal-content",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(
            response, "core/conduct/partials/incident_modal_body.html"
        )
        self.assertContains(response, "Record Student Incident")


class HeaderComponentsTests(TestCase):
    """Integration and unit tests for top command bar notifications and logged-in user options."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="snr_admin",
            first_name="Kwame",
            last_name="Mensah",
            password="password123",
        )
        self.client.force_login(self.user)

        self.year = AcademicYear.objects.create(
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=300),
            is_current=True,
        )
        self.term = AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=90),
            is_current=True,
        )

        self.programme = Programme.objects.create(name="General Arts", code="GART")
        self.house = House.objects.create(name="Green House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Green Block 1",
            gender=Dormitory.GenderBlock.MALE,
            capacity=100,
        )
        self.room = DormitoryRoom.objects.create(
            dormitory=self.dormitory,
            name="Room 1",
            capacity=20,
        )
        self.housemaster = HouseMaster.objects.create(
            user=self.user,
            full_name="Mr. Kwame Mensah",
            staff_id="snr_admin",
            phone_number="+233200000002",
            house=self.house,
        )

        self.student = Student.objects.create(
            admission_no="SHS-2026-003",
            index_number="10293849",
            full_name="Kojo Blankson",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dormitory,
            room=self.room,
            bed_number=1,
            residency=Student.ResidencyStatus.BOARDING,
        )

    def test_user_initials_generator(self):
        """User initials correctly compute first+last monogram or fallback."""
        from core.context_processors import get_user_initials

        # Kwame Mensah -> KM
        self.assertEqual(get_user_initials(self.user), "KM")

        # Single username 'admin' -> AD
        admin_user = User.objects.create_user(username="admin", password="password123")
        self.assertEqual(get_user_initials(admin_user), "AD")

    def test_header_context_operational_alerts(self):
        """Context processor calculates overdue, pending, and critical alerts dynamically."""
        from core.context_processors import header_context
        from django.test import RequestFactory

        now = timezone.now()

        # 1. Create an Overdue Exeat
        exeat_overdue = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(hours=5),
            expected_return=now - timezone.timedelta(hours=2),
            destination="Market",
            reason="Errand",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )
        movement, _ = ExeatMovement.objects.get_or_create(exeat=exeat_overdue)
        movement.actual_departure = now - timezone.timedelta(hours=5)
        movement.actual_return = None
        movement.save()

        # 2. Create a Pending Exeat
        Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.MEDICAL,
            expected_departure=now + timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=6),
            destination="Clinic",
            reason="Medical checkup",
            status=Exeat.Status.PENDING,
        )

        # 3. Create a Critical Disciplinary Record
        DisciplinaryRecord.objects.create(
            student=self.student,
            offense="Unapproved Off-Campus Exit",
            severity=DisciplinaryRecord.Severity.CRITICAL,
            action_taken="Disciplinary Committee referral",
            logged_by=self.housemaster,
        )

        factory = RequestFactory()
        request = factory.get("/")
        request.user = self.user

        context = header_context(request)
        self.assertEqual(context["overdue_count"], 1)
        self.assertEqual(context["pending_exeat_count"], 1)
        self.assertEqual(context["critical_incident_count"], 1)
        self.assertEqual(context["notification_count"], 3)
        self.assertEqual(context["user_initials"], "KM")
        self.assertEqual(len(context["notifications"]), 3)

    def test_dashboard_renders_header_components(self):
        """Dashboard renders mobile actions, responsive status search, and account menu."""
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)

        self.assertContains(response, 'aria-label="Quick actions"')
        self.assertContains(response, "New Exeat")
        self.assertContains(response, 'hx-trigger="input changed delay:300ms, search"')
        self.assertContains(response, 'aria-label="Refresh exeat statuses"')
        self.assertContains(response, "<span>Refresh</span>")
        self.assertContains(response, "Appearance")
        self.assertContains(response, '<option value="light">Light</option>')
        self.assertContains(response, '<option value="dark">Dark</option>')
        self.assertContains(response, '<option value="system">System</option>')
        self.assertContains(response, "prefers-color-scheme: dark")
        rendered_html = response.content.decode()
        self.assertRegex(
            rendered_html,
            r'<div class="relative"\s+'
            r'x-data="\{ userMenuOpen: false, themeMode:.*?\}"\s+'
            r'@click\.outside="userMenuOpen = false"',
        )
        self.assertNotRegex(
            rendered_html,
            r'<button(?=[^>]*@click="userMenuOpen = !userMenuOpen")'
            r"(?=[^>]*@click\.outside=)[^>]*>",
        )
        # User avatar and monogram initials
        self.assertIn(b"KM", response.content)
        self.assertIn(b"Sign Out", response.content)
        self.assertIn(b"Active Alerts", response.content)

    def test_logout_view(self):
        """POST /logout/ terminates the user session and redirects to login."""
        response = self.client.post("/logout/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)
        # Verify user is logged out: the dashboard redirects to login.
        dash_resp = self.client.get("/")
        self.assertEqual(dash_resp.status_code, 302)
        self.assertIn("/login/", dash_resp.url)

    def test_toast_notification_rendering(self):
        """Flash messages are rendered responsibly as floating toasts in base.html and cleared."""
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now,
            expected_return=now + timezone.timedelta(hours=2),
            destination="Town",
            reason="Errand",
            status=Exeat.Status.PENDING,
        )
        # Cancel the pass -> triggers messages.info(...) and redirects
        action_resp = self.client.post(
            f"/exeats/{exeat.pk}/action/cancel/", follow=True
        )
        self.assertEqual(action_resp.status_code, 200)

        # Verify toast container and message rendered in response HTML
        self.assertIn(b'id="toast-container"', action_resp.content)
        self.assertIn(b"was cancelled", action_resp.content)
        self.assertIn(b"Update", action_resp.content)

        # Subsequent request should have consumed the messages
        next_resp = self.client.get("/")
        self.assertEqual(next_resp.status_code, 200)
        self.assertNotIn(b"was cancelled", next_resp.content)


class UserRolesAndPermissionsTests(TestCase):
    """
    Test suite for Eden High School user types, role profiles,
    and jurisdictional authorization boundaries.
    """

    def setUp(self):
        # Academic Setup
        self.year = AcademicYear.objects.create(
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=300),
            is_current=True,
        )
        self.term = AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=90),
            is_current=True,
        )

        # Houses & Dormitories
        self.house1 = House.objects.create(name="Red House")
        self.dorm1 = Dormitory.objects.create(
            house=self.house1,
            name="Block A",
            gender=Dormitory.GenderBlock.MALE,
            capacity=60,
        )
        self.house2 = House.objects.create(name="Blue House")
        self.dorm2 = Dormitory.objects.create(
            house=self.house2,
            name="Block B",
            gender=Dormitory.GenderBlock.MALE,
            capacity=60,
        )

        # Programme
        self.programme = Programme.objects.create(name="General Arts", code="GART")

        # Student in House 1
        self.student = Student.objects.create(
            admission_no="SHS-2026-H1",
            index_number="IDX-2026-H1",
            full_name="Kofi Boateng",
            gender=Student.Gender.MALE,
            date_of_birth=timezone.now().date() - timezone.timedelta(days=365 * 16),
            programme=self.programme,
            residency=Student.ResidencyStatus.BOARDING,
            house=self.house1,
            dormitory=self.dorm1,
        )

        # Users and Housemasters
        # 1. House 1 Master
        self.user_h1 = User.objects.create_user(
            username="hm_house1", password="password123"
        )
        self.hm1 = HouseMaster.objects.create(
            user=self.user_h1,
            full_name="Master Kwesi",
            staff_id="STF-H1",
            phone_number="0241000001",
            house=self.house1,
        )

        # 2. House 2 Master
        self.user_h2 = User.objects.create_user(
            username="hm_house2", password="password123"
        )
        self.hm2 = HouseMaster.objects.create(
            user=self.user_h2,
            full_name="Master Mensah",
            staff_id="STF-H2",
            phone_number="0241000002",
            house=self.house2,
        )

        # 3. Senior Housemaster
        self.user_shm = User.objects.create_user(
            username="senior_hm", password="password123"
        )
        self.shm = HouseMaster.objects.create(
            user=self.user_shm,
            full_name="Chief Master Baah",
            staff_id="STF-SHM",
            phone_number="0241000003",
            is_senior_housemaster=True,
        )

        # 4. Gate / Security Officer
        self.user_gate = User.objects.create_user(
            username="gate_officer", password="password123"
        )
        gate_profile = get_user_profile(self.user_gate)
        gate_profile.role = StaffRole.GATE_OFFICER
        gate_profile.save()

    def test_user_profile_creation_signal(self):
        """Registering a User automatically provisions a linked UserProfile."""
        user = User.objects.create_user(username="new_staff", password="password123")
        profile = get_user_profile(user)
        self.assertIsNotNone(profile)
        self.assertEqual(profile.role, StaffRole.UNASSIGNED)

        admin_user = User.objects.create_superuser(
            username="admin_boss", password="password123", email="admin@eden.edu"
        )
        admin_profile = get_user_profile(admin_user)
        self.assertEqual(admin_profile.role, StaffRole.ADMIN)

    def test_housemaster_linked_to_user_sync(self):
        """Saving a HouseMaster synchronized the associated UserProfile role."""
        profile_h1 = get_user_profile(self.user_h1)
        self.assertEqual(profile_h1.role, StaffRole.HOUSEMASTER)

        profile_shm = get_user_profile(self.user_shm)
        self.assertEqual(profile_shm.role, StaffRole.SENIOR_HOUSEMASTER)

    def test_exeat_approval_jurisdiction(self):
        """
        House 1 Master can approve House 1 student's exeat.
        House 2 Master cannot approve House 1 student's exeat.
        Senior Housemaster can approve any house's exeat.
        """
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now,
            expected_return=now + timezone.timedelta(hours=4),
            destination="Town Center",
            reason="Medical checkup",
            status=Exeat.Status.PENDING,
        )

        # 1. House 2 Master attempts to approve House 1 exeat -> Should fail
        self.client.login(username="hm_house2", password="password123")
        resp_h2 = self.client.post(f"/exeats/{exeat.pk}/action/approve/", follow=True)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.PENDING)
        self.assertEqual(resp_h2.status_code, 404)

        # 2. House 1 Master approves House 1 exeat -> Should succeed
        self.client.login(username="hm_house1", password="password123")
        resp_h1 = self.client.post(f"/exeats/{exeat.pk}/action/approve/", follow=True)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)
        self.assertEqual(exeat.approved_by, self.hm1)
        self.assertIn(b"marked as Approved", resp_h1.content)

    def test_senior_housemaster_campus_wide_approval(self):
        """Senior Housemaster can approve exeats across any house."""
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.WEEKEND,
            expected_departure=now,
            expected_return=now + timezone.timedelta(days=2),
            destination="Home",
            reason="Family event",
            status=Exeat.Status.PENDING,
        )

        self.client.login(username="senior_hm", password="password123")
        resp = self.client.post(f"/exeats/{exeat.pk}/action/approve/", follow=True)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)
        self.assertEqual(exeat.approved_by, self.shm)

    def test_gate_officer_permissions(self):
        """
        Gate Officers cannot approve exeats and use only the gate terminal
        to log departures.
        """
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now,
            expected_return=now + timezone.timedelta(hours=2),
            destination="Market",
            reason="Supplies",
            status=Exeat.Status.PENDING,
        )

        self.client.login(username="gate_officer", password="password123")

        # Gate officer attempts to approve -> Denied
        resp_approve = self.client.post(
            f"/exeats/{exeat.pk}/action/approve/", follow=True
        )
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.PENDING)
        self.assertEqual(resp_approve.redirect_chain[0][0], reverse("core:dashboard"))
        self.assertContains(resp_approve, "Access denied")

        # Housemaster approves first
        exeat.status = Exeat.Status.APPROVED
        exeat.approved_by = self.hm1
        exeat.save()

        # Gate officer logs departure -> Allowed
        resp_dep = self.client.post(
            f"/operations/gate/{exeat.pk}/departure/",
            {"handover": "alone"},
            follow=True,
        )
        self.assertEqual(resp_dep.status_code, 200)
        self.assertIn(b"Gate EXIT logged", resp_dep.content)
        movement = ExeatMovement.objects.get(exeat=exeat)
        self.assertIsNotNone(movement.actual_departure)

    def test_context_processor_direct_role_display(self):
        """Header context processor accurately reflects housemaster and user role."""
        self.client.login(username="hm_house1", password="password123")
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Housemaster (Red House)", resp.content)


class GlobalSearchTests(TestCase):
    """Integration tests for the system-wide search / command palette endpoint."""

    def setUp(self):
        # 1. Academic Structure
        self.year = AcademicYear.objects.create(
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=300),
            is_current=True,
        )
        self.term = AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=90),
            is_current=True,
        )

        # 2. Housing & Programme
        self.house = House.objects.create(name="Aggrey House")
        self.dorm = Dormitory.objects.create(
            house=self.house,
            name="Alpha Dormitory",
            gender=Dormitory.GenderBlock.MALE,
            capacity=50,
        )
        self.programme = Programme.objects.create(name="General Science", code="SCI")

        # 3. Student
        self.student = Student.objects.create(
            admission_no="SHS-2026-999",
            index_number="IDX-2026-999",
            full_name="Kwame Nkrumah Mensah",
            gender=Student.Gender.MALE,
            date_of_birth=timezone.now().date() - timezone.timedelta(days=365 * 16),
            programme=self.programme,
            residency=Student.ResidencyStatus.BOARDING,
            house=self.house,
            dormitory=self.dorm,
        )

        # 4. User & Housemaster
        self.user = User.objects.create_user(
            username="search_user", password="password123"
        )
        UserProfile.objects.filter(user=self.user).update(role=StaffRole.ADMIN)
        self.user_housemaster = HouseMaster.objects.create(
            user=self.user,
            full_name="Search User Housemaster",
            staff_id="STF-SRCH-USER",
            phone_number="0241000998",
            house=self.house,
        )
        self.superuser = User.objects.create_superuser(
            username="search_admin", password="password123", email="admin@eden.edu"
        )
        self.user_hm = User.objects.create_user(
            username="search_hm", password="password123"
        )
        self.housemaster = HouseMaster.objects.create(
            user=self.user_hm,
            full_name="Master Mensah",
            staff_id="STF-SRCH-01",
            phone_number="0241000999",
            house=self.house,
        )

    def test_search_requires_login(self):
        """Unauthenticated requests are redirected to login."""
        response = self.client.get("/search/?q=Kwame")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)

    def test_search_short_query_returns_prompt(self):
        """Query with less than 2 characters asks user to type at least 2 chars."""
        self.client.login(username="search_user", password="password123")
        response = self.client.get("/search/?q=k")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["is_short"])
        self.assertIn(b"Type at least 2 characters to search", response.content)

    def test_search_by_student_name_and_admission_no(self):
        """Search matches student by full name and admission number."""
        self.client.login(username="search_user", password="password123")

        # Search by name
        resp_name = self.client.get("/search/?q=Nkrumah")
        self.assertEqual(resp_name.status_code, 200)
        self.assertIn(b"Kwame Nkrumah Mensah", resp_name.content)
        self.assertIn(b"SHS-2026-999", resp_name.content)

        # Search by admission number
        resp_adm = self.client.get("/search/?q=SHS-2026-999")
        self.assertEqual(resp_adm.status_code, 200)
        self.assertIn(b"Kwame Nkrumah Mensah", resp_adm.content)

    def test_search_matches_nonadjacent_student_name_tokens(self):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now,
            expected_return=now + timezone.timedelta(hours=4),
            destination="Cape Coast",
            reason="Family visit",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )
        record = DisciplinaryRecord.objects.create(
            student=self.student,
            academic_term=self.term,
            offense="Late return to dormitory",
            description="Returned after curfew",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Warning",
        )
        self.client.login(username="search_user", password="password123")

        response = self.client.get("/search/?q=Kwame+Mensah")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Kwame Nkrumah Mensah")
        self.assertContains(response, exeat.exeat_number)
        self.assertContains(response, record.offense)

    def test_search_by_exeat_details(self):
        """Search finds active or past exeat passes by exeat number or destination."""
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now,
            expected_return=now + timezone.timedelta(hours=4),
            destination="Cape Coast Central Hospital",
            reason="Medical checkup",
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )

        self.client.login(username="search_user", password="password123")

        # Search by destination
        resp_dest = self.client.get("/search/?q=Hospital")
        self.assertEqual(resp_dest.status_code, 200)
        self.assertIn(exeat.exeat_number.encode(), resp_dest.content)
        self.assertIn(b"Cape Coast Central Hospital", resp_dest.content)

        # Search by exeat code
        resp_code = self.client.get(f"/search/?q={exeat.exeat_number[:8]}")
        self.assertEqual(resp_code.status_code, 200)
        self.assertIn(exeat.exeat_number.encode(), resp_code.content)

    def test_search_by_house_and_dormitory(self):
        """Search locates houses and dormitories by name."""
        self.client.login(username="search_user", password="password123")

        resp_house = self.client.get("/search/?q=Aggrey")
        self.assertEqual(resp_house.status_code, 200)
        self.assertIn(b"Aggrey House", resp_house.content)

        resp_dorm = self.client.get("/search/?q=Alpha")
        self.assertEqual(resp_dorm.status_code, 200)
        self.assertIn(b"Alpha Dormitory", resp_dorm.content)

    def test_search_by_conduct_offense(self):
        """Search finds student disciplinary and conduct logs."""
        record = DisciplinaryRecord.objects.create(
            student=self.student,
            academic_term=self.term,
            offense="Sneaking Out After Hours",
            description="Caught near the northern perimeter fence",
            severity=DisciplinaryRecord.Severity.MAJOR,
            action_taken="Campus gating for 2 weekends",
        )

        self.client.login(username="search_user", password="password123")
        resp = self.client.get("/search/?q=Sneaking")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Sneaking Out After Hours", resp.content)
        self.assertIn(b"Campus gating for 2 weekends", resp.content)

    def test_search_quick_actions_and_superuser_admin_link(self):
        """Search surfaces quick actions and admin navigation for superusers."""
        # Regular user search
        self.client.login(username="search_user", password="password123")
        resp_reg = self.client.get("/search/?q=exeat")
        self.assertEqual(resp_reg.status_code, 200)
        self.assertIn(b"New Exeat Request", resp_reg.content)
        self.assertNotIn(b"Django Administration", resp_reg.content)

        # Superuser search
        self.client.login(username="search_admin", password="password123")
        resp_admin = self.client.get("/search/?q=admin")
        self.assertEqual(resp_admin.status_code, 200)
        self.assertIn(b"Django Administration", resp_admin.content)

    def test_search_no_results_found(self):
        """Unmatched queries render clean empty state."""
        self.client.login(username="search_user", password="password123")
        resp = self.client.get("/search/?q=nonexistentqueryxyz")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["total_results"], 0)
        self.assertIn(b"No results found for", resp.content)


class RollCallAndGateTests(TestCase):
    """
    Test suite for Roll Call Muster and Gate Security Terminal operations.
    Validates auto-roster population, exeat reconciliation, gate departures/returns,
    and jurisdictional authorization.
    """

    def setUp(self):
        # 1. Academic Structure
        self.year = AcademicYear.objects.create(
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=300),
            is_current=True,
        )
        self.term = AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timezone.timedelta(days=90),
            is_current=True,
        )

        # 2. House & Dormitory
        self.house = House.objects.create(name="Volta House")
        self.dorm = Dormitory.objects.create(
            house=self.house,
            name="Volta Block A",
            gender=Dormitory.GenderBlock.MALE,
            capacity=60,
        )
        self.programme = Programme.objects.create(name="Business", code="BUS")

        # 3. Students: 2 Boarders, 1 Day student
        self.boarder1 = Student.objects.create(
            admission_no="SHS-2026-B1",
            index_number="IDX-2026-B1",
            full_name="Agyemang Badu",
            gender=Student.Gender.MALE,
            date_of_birth=timezone.now().date() - timezone.timedelta(days=365 * 16),
            programme=self.programme,
            residency=Student.ResidencyStatus.BOARDING,
            house=self.house,
            dormitory=self.dorm,
        )
        self.boarder2 = Student.objects.create(
            admission_no="SHS-2026-B2",
            index_number="IDX-2026-B2",
            full_name="Emmanuel Frimpong",
            gender=Student.Gender.MALE,
            date_of_birth=timezone.now().date() - timezone.timedelta(days=365 * 16),
            programme=self.programme,
            residency=Student.ResidencyStatus.BOARDING,
            house=self.house,
            dormitory=self.dorm,
        )
        self.day_student = Student.objects.create(
            admission_no="SHS-2026-D1",
            index_number="IDX-2026-D1",
            full_name="Yaw Mensah",
            gender=Student.Gender.MALE,
            date_of_birth=timezone.now().date() - timezone.timedelta(days=365 * 16),
            programme=self.programme,
            residency=Student.ResidencyStatus.DAY,
            house=self.house,
        )

        # 4. Users: Housemaster, Gate Officer, Regular Staff
        self.user_hm = User.objects.create_user(
            username="hm_volta", password="password123"
        )
        self.hm = HouseMaster.objects.create(
            user=self.user_hm,
            full_name="Master Volta",
            staff_id="STF-VLT-01",
            phone_number="0241999888",
            house=self.house,
        )
        profile_hm = get_user_profile(self.user_hm)
        profile_hm.role = StaffRole.HOUSEMASTER
        profile_hm.save(update_fields=["role"])
        profile_hm.roll_call_dormitories.add(self.dorm)

        self.user_gate = User.objects.create_user(
            username="gate_officer_bob", password="password123"
        )
        self.gate_hm = HouseMaster.objects.create(
            user=self.user_gate,
            full_name="Gate Officer Bob",
            staff_id="STF-GATE-01",
            phone_number="0241999777",
            house=self.house,
        )
        profile_gate = get_user_profile(self.user_gate)
        profile_gate.role = StaffRole.GATE_OFFICER
        profile_gate.save()

        self.user_regular = User.objects.create_user(
            username="unauthorized_user", password="password123"
        )
        profile_reg = get_user_profile(self.user_regular)
        profile_reg.role = StaffRole.HOUSE_TUTOR
        profile_reg.save()
        self.regular_hm = HouseMaster.objects.create(
            user=self.user_regular,
            full_name="Assigned House Tutor",
            staff_id="STF-TUTOR-01",
            phone_number="0241999666",
            house=self.house,
        )

    def test_separate_operations_pages_require_login_and_combined_page_is_retired(self):
        """Dedicated pages require login, and the retired combined URL is gone."""
        for path in ("/operations/roll-call/", "/operations/gate/"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 302)
            self.assertIn("/login/", response.url)
        self.assertEqual(self.client.get("/operations/").status_code, 404)

    def test_roll_call_corrections_link_is_in_header_for_correction_roles(self):
        corrections_url = 'href="/operations/roll-call/corrections/"'

        self.client.force_login(self.user_hm)
        regular_housemaster_response = self.client.get("/operations/roll-call/")
        self.assertEqual(
            regular_housemaster_response.content.count(corrections_url.encode()), 1
        )
        self.assertNotContains(self.client.get("/"), corrections_url)

        self.hm.is_senior_housemaster = True
        self.hm.save(update_fields=["is_senior_housemaster"])
        senior_response = self.client.get("/operations/roll-call/")
        self.assertEqual(senior_response.content.count(corrections_url.encode()), 1)
        self.assertEqual(
            self.client.get("/").content.count(corrections_url.encode()), 1
        )

        admin = User.objects.create_user(
            username="roll_call_admin",
            password="password123",
        )
        admin_profile = get_user_profile(admin)
        admin_profile.role = StaffRole.ADMIN
        admin_profile.save(update_fields=["role"])
        self.client.force_login(admin)
        admin_response = self.client.get("/operations/roll-call/")
        self.assertEqual(admin_response.content.count(corrections_url.encode()), 1)
        self.assertNotContains(self.client.get("/"), corrections_url)

    def test_roll_call_and_gate_permissions_are_separate_in_sidebar_and_pages(self):
        """House staff see only their authorized workspace and sidebar link."""
        self.client.force_login(self.user_hm)
        home_response = self.client.get("/")
        self.assertTrue(home_response.context["can_access_roll_call"])
        self.assertFalse(home_response.context["can_access_gate"])
        self.assertContains(home_response, 'href="/operations/roll-call/"')
        self.assertNotContains(home_response, 'href="/operations/gate/"')
        self.assertContains(home_response, 'href="/operations/late-returns/"')
        self.assertNotContains(
            home_response, 'href="/operations/roll-call/corrections/"'
        )
        self.assertContains(home_response, 'href="/disputes/"')
        self.assertNotContains(home_response, 'href="/operations/gate-duty/"')

        response = self.client.get("/operations/roll-call/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Roll Call Sessions")
        self.assertNotContains(response, "Gate Security & Movement Terminal")
        self.assertNotContains(response, "Currently Out")
        self.assertNotContains(response, "Overdue at Gate")

        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder1,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(minutes=1),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Town",
            reason="Test restricted gate access",
            status=Exeat.Status.APPROVED,
            approved_by=self.hm,
        )
        response = self.client.post(f"/operations/gate/{exeat.pk}/departure/", {"handover": "alone"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ExeatMovement.objects.filter(exeat=exeat).exists())

        response = self.client.get("/operations/gate/")
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ExeatMovement.objects.filter(exeat=exeat).exists())

        self.hm.is_senior_housemaster = True
        self.hm.save(update_fields=["is_senior_housemaster"])
        housemaster_profile = get_user_profile(self.user_hm)
        self.assertEqual(housemaster_profile.role, StaffRole.SENIOR_HOUSEMASTER)
        senior_home_response = self.client.get("/")
        self.assertTrue(senior_home_response.context["can_access_roll_call"])
        self.assertFalse(senior_home_response.context["can_access_gate"])
        self.assertNotContains(senior_home_response, 'href="/operations/gate/"')
        self.assertFalse(senior_home_response.context["can_view_config_audit"])
        self.assertNotContains(
            self.client.get("/reports/"),
            'href="/reports/config-audit/"',
        )
        self.assertEqual(self.client.get("/operations/gate/").status_code, 302)

        self.client.force_login(self.user_gate)
        home_response = self.client.get("/")
        self.assertRedirects(
            home_response,
            "/operations/gate/dashboard/",
            fetch_redirect_response=False,
        )

        response = self.client.get("/operations/roll-call/")
        self.assertEqual(response.status_code, 302)
        response = self.client.get("/operations/gate/")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_access_roll_call"])
        self.assertTrue(response.context["can_access_gate"])
        self.assertContains(response, "Gate Security & Movement Terminal")
        self.assertNotContains(response, "Dormitory Roster")
        self.assertNotContains(response, 'id="modal-title"')
        self.assertNotContains(response, 'href="/operations/late-returns/"')
        self.assertNotContains(response, 'href="/operations/roll-call/corrections/"')
        self.assertNotContains(response, 'href="/disputes/"')
        self.assertNotContains(response, 'href="/operations/gate-duty/"')

        response = self.client.post(
            "/operations/roll-call/new/",
            {
                "house": str(self.house.pk),
                "session_type": RollCallSession.SessionType.EVENING,
            },
        )
        self.assertEqual(response.status_code, 302)

        self.client.force_login(self.user_regular)
        home_response = self.client.get("/")
        self.assertTrue(home_response.context["can_access_roll_call"])
        self.assertFalse(home_response.context["can_access_gate"])
        self.assertContains(home_response, 'href="/operations/roll-call/"')
        self.assertNotContains(
            home_response,
            'href="/operations/gate/"',
        )
        self.assertNotContains(
            home_response,
            'href="/operations/roll-call/corrections/"',
        )
        response = self.client.get("/operations/roll-call/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/operations/gate/").status_code, 302)

    def test_gate_actions_are_hidden_without_an_active_required_duty_assignment(self):
        settings = OperationalSettings.get_solo()
        settings.gate_duty_enforcement_enabled = True
        settings.save(update_fields=["gate_duty_enforcement_enabled", "updated_at"])
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder1,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(minutes=1),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Town",
            reason="Test gate duty enforcement",
            status=Exeat.Status.APPROVED,
            approved_by=self.hm,
        )
        self.client.force_login(self.user_gate)

        response = self.client.get("/operations/gate/")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_log_gate"])
        self.assertContains(response, "Verification Only")
        self.assertContains(response, "Active duty assignment required")
        self.assertNotContains(response, "Check Out")

        response = self.client.post(f"/operations/gate/{exeat.pk}/departure/", {"handover": "alone"})

        self.assertEqual(response.status_code, 302)
        self.assertFalse(ExeatMovement.objects.filter(exeat=exeat).exists())

    def test_medical_approver_sees_actions_for_medical_pending_passes(self):
        medical_user = User.objects.create_user(
            username="medical_lead",
            password="password123",
        )
        profile = get_user_profile(medical_user)
        profile.role = StaffRole.MEDICAL
        profile.save(update_fields=["role"])
        exeat = Exeat.objects.create(
            student=self.boarder1,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.MEDICAL,
            expected_departure=timezone.now() + timezone.timedelta(hours=1),
            expected_return=timezone.now() + timezone.timedelta(hours=3),
            destination="Clinic",
            reason="Medical appointment",
            status=Exeat.Status.PENDING,
        )
        self.client.force_login(medical_user)

        response = self.client.get("/exeats/")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_approve_exeat"])
        self.assertContains(response, "Pending Approvals")
        self.assertContains(response, exeat.exeat_number)
        self.assertContains(response, "Approve Pass")
        self.assertContains(response, "Medical / Infirmary Lead")

        approvals_response = self.client.get("/exeats/pending-approvals/")
        self.assertEqual(approvals_response.status_code, 200)
        self.assertContains(approvals_response, "Medical/Infirmary Lead")
        self.assertContains(approvals_response, "Medical passes only")

        detail_response = self.client.get(f"/exeats/{exeat.pk}/")
        self.assertContains(
            detail_response,
            "Medical/Infirmary Lead and this is a medical pass",
        )

        response = self.client.post(f"/exeats/{exeat.pk}/action/approve/")

        self.assertEqual(response.status_code, 302)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)
        self.assertEqual(exeat.approved_by_user, medical_user)

    def test_admin_can_access_both_separate_workspaces(self):
        admin = User.objects.create_user(
            username="operations_admin",
            email="operations-admin@example.com",
            password="password123",
        )
        admin_profile = get_user_profile(admin)
        admin_profile.role = StaffRole.ADMIN
        admin_profile.save(update_fields=["role"])
        self.client.force_login(admin)

        home_response = self.client.get("/")
        self.assertTrue(home_response.context["can_access_roll_call"])
        self.assertTrue(home_response.context["can_access_gate"])
        self.assertContains(home_response, "Roll Call Sessions")
        # Gate Security sidebar link is hidden from administrators and non-gate staff
        self.assertNotContains(home_response, "Gate Security")

        roll_call_response = self.client.get("/operations/roll-call/")
        gate_response = self.client.get("/operations/gate/")
        self.assertEqual(roll_call_response.status_code, 200)
        self.assertEqual(gate_response.status_code, 200)
        self.assertContains(home_response, 'href="/operations/roll-call/"')
        self.assertNotContains(home_response, 'href="/operations/gate/"')
        self.assertNotContains(home_response, "<span>Gate Movement</span>")
        self.assertNotContains(roll_call_response, "Gate Security & Movement Terminal")
        self.assertNotContains(gate_response, "Dormitory Roster")

    def test_roll_call_session_creation_auto_populates_boarders(self):
        """Roll call auto-populates only boarding students of the target house."""
        session = create_roll_call_session(
            house=self.house,
            session_type=RollCallSession.SessionType.EVENING,
            conducted_by=self.hm,
        )
        self.assertEqual(session.entries.count(), 2)
        student_ids = list(session.entries.values_list("student_id", flat=True))
        self.assertIn(self.boarder1.id, student_ids)
        self.assertIn(self.boarder2.id, student_ids)
        self.assertNotIn(self.day_student.id, student_ids)

    @patch("core.views.validate_roll_call_start_time")
    def test_roll_call_creation_tracks_the_logged_in_user_as_owner(self, _validate):
        self.client.force_login(self.user_hm)

        response = self.client.post(
            "/operations/roll-call/new/",
            {
                "dormitory": str(self.dorm.pk),
                "session_type": RollCallSession.SessionType.EVENING,
            },
        )

        self.assertEqual(response.status_code, 302)
        session = RollCallSession.objects.get()
        self.assertEqual(session.created_by, self.user_hm)
        self.assertEqual(
            session.expires_at - session.created_at,
            timezone.timedelta(hours=1),
        )

    @patch("core.views.validate_roll_call_start_time")
    def test_roll_call_creation_shows_validation_error_when_no_term_is_active(
        self, _validate
    ):
        self.client.force_login(self.user_hm)
        self.term.is_current = False
        self.term.save(update_fields=["is_current"])

        response = self.client.post(
            "/operations/roll-call/new/",
            {
                "dormitory": str(self.dorm.pk),
                "session_type": RollCallSession.SessionType.EVENING,
            },
        )

        self.assertRedirects(
            response,
            "/operations/roll-call/",
            fetch_redirect_response=False,
        )
        self.assertFalse(RollCallSession.objects.exists())
        response = self.client.get(response.url)
        self.assertContains(response, "no active Academic Term was found")

    def test_only_owner_or_admin_can_void_a_roll_call(self):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
            created_by=self.user_hm,
            dormitory=self.dorm,
        )
        other_user = User.objects.create_user(
            username="another_housemaster",
            password="password123",
        )
        other_housemaster = HouseMaster.objects.create(
            user=other_user,
            full_name="Another Housemaster",
            staff_id="STF-VLT-02",
            phone_number="0241999555",
            house=self.house,
        )
        other_profile = get_user_profile(other_user)
        other_profile.role = StaffRole.HOUSEMASTER
        other_profile.save(update_fields=["role"])

        self.client.force_login(other_user)
        denied_response = self.client.post(
            reverse("core:roll_call_delete", args=[session.pk])
        )
        self.assertEqual(denied_response.status_code, 404)
        self.assertTrue(RollCallSession.objects.filter(pk=session.pk).exists())

        self.client.force_login(self.user_hm)
        owner_response = self.client.post(
            reverse("core:roll_call_delete", args=[session.pk])
        )
        self.assertRedirects(owner_response, reverse("core:roll_call_sessions"))
        session.refresh_from_db()
        self.assertEqual(session.status, RollCallSession.Status.VOIDED)
        self.assertTrue(session.entries.exists())

        other_session = create_roll_call_session(
            house=self.house,
            conducted_by=other_housemaster,
            created_by=other_user,
            dormitory=self.dorm,
        )
        admin = User.objects.create_user(
            username="roll-call-admin", password="password123"
        )
        admin_profile = get_user_profile(admin)
        admin_profile.role = StaffRole.ADMIN
        admin_profile.save(update_fields=["role"])
        self.assertEqual(
            UserProfile.objects.get(user=admin).role,
            StaffRole.ADMIN,
        )
        self.client.force_login(admin)
        admin_response = self.client.post(
            reverse("core:roll_call_delete", args=[other_session.pk])
        )
        self.assertRedirects(admin_response, reverse("core:roll_call_sessions"))
        other_session.refresh_from_db()
        self.assertEqual(other_session.status, RollCallSession.Status.VOIDED)
        self.assertTrue(other_session.entries.exists())

    def test_unassigned_owner_cannot_delete_roll_call_or_read_notification(self):
        unassigned_user = User.objects.create_user(
            username="unassigned_roll_call_owner",
            password="password123",
        )
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
            created_by=unassigned_user,
        )
        notification = RollCallNotification.objects.create(
            user=unassigned_user,
            title="Private roll call notice",
            message="This notification belongs to the unassigned account.",
        )
        self.client.force_login(unassigned_user)

        delete_response = self.client.post(
            reverse("core:roll_call_delete", args=[session.pk])
        )
        notification_response = self.client.post(
            reverse(
                "core:roll_call_notification_read",
                args=[notification.pk],
            )
        )

        for response in (delete_response, notification_response):
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response["Location"], reverse("core:dashboard"))
        self.assertTrue(RollCallSession.objects.filter(pk=session.pk).exists())
        notification.refresh_from_db()
        self.assertIsNone(notification.read_at)

    def test_housemaster_cannot_delete_owned_roll_call_outside_assigned_house(self):
        other_house = House.objects.create(name="Other Roll Call House")
        session = RollCallSession.objects.create(
            house=other_house,
            conducted_by=self.hm,
            created_by=self.user_hm,
        )
        self.client.force_login(self.user_hm)

        response = self.client.post(reverse("core:roll_call_delete", args=[session.pk]))

        self.assertEqual(response.status_code, 404)
        self.assertTrue(RollCallSession.objects.filter(pk=session.pk).exists())

    def test_expired_unfinished_roll_calls_are_preserved_and_notify_the_creator(self):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
            created_by=self.user_hm,
        )
        RollCallSession.objects.filter(pk=session.pk).update(
            created_at=timezone.now() - timezone.timedelta(hours=1, minutes=1)
        )
        session.refresh_from_db()
        with self.assertRaisesMessage(
            ValueError, "This roll call session has expired."
        ):
            update_entry_status(
                session.entries.first(),
                RollCallEntry.Status.PRESENT,
                updated_by=self.user_hm,
            )

        expired_count = expire_unfinished_roll_calls()

        self.assertEqual(expired_count, 1)
        session.refresh_from_db()
        self.assertEqual(session.status, RollCallSession.Status.EXPIRED)
        self.assertTrue(session.entries.exists())
        notification = RollCallNotification.objects.get(user=self.user_hm)
        self.assertIn("preserved for review", notification.message)

        self.client.force_login(self.user_hm)
        dashboard_response = self.client.get("/")
        self.assertContains(dashboard_response, "Unfinished roll call expired")
        read_response = self.client.post(
            reverse("core:roll_call_notification_read", args=[notification.pk])
        )
        self.assertEqual(read_response.status_code, 302)
        notification.refresh_from_db()
        self.assertIsNotNone(notification.read_at)

    def test_roll_call_roster_is_paginated_and_keeps_session_selected(self):
        for index in range(15):
            Student.objects.create(
                admission_no=f"SHS-PAGE-{index:02d}",
                index_number=f"IDX-PAGE-{index:02d}",
                full_name=f"Pagination Student {index:02d}",
                gender=Student.Gender.MALE,
                date_of_birth=timezone.now().date() - timezone.timedelta(days=365 * 16),
                programme=self.programme,
                residency=Student.ResidencyStatus.BOARDING,
                house=self.house,
                dormitory=self.dorm,
            )
        session = create_roll_call_session(
            house=self.house,
            session_type=RollCallSession.SessionType.EVENING,
            conducted_by=self.hm,
            dormitory=self.dorm,
        )

        self.client.force_login(self.user_hm)
        response = self.client.get(
            f"/operations/roll-call/?session_id={session.pk}&entry_page=2"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["session_entries_page"].paginator.count, 17)
        self.assertEqual(len(response.context["session_entries_page"]), 7)
        self.assertContains(response, f"session_id={session.pk}&entry_page=1")

        htmx_response = self.client.get(
            f"/operations/roll-call/?session_id={session.pk}&entry_page=2",
            HTTP_HX_REQUEST="true",
            HTTP_HX_TARGET="roll-call-roster",
        )
        self.assertTemplateUsed(
            htmx_response, "core/operations/partials/roll_call_roster.html"
        )
        self.assertNotContains(htmx_response, "<!DOCTYPE html>")

    def test_gate_currently_out_table_paginates_movement_and_reconciliation_rows(self):
        now = timezone.now()
        # Each student may hold only one active pass (F-02), so use separate
        # students to exercise pagination of the currently-out table.
        for index in range(16):
            student = Student.objects.create(
                admission_no=f"GATE-OUT-{index:02d}",
                index_number=f"GATE-OUT-IDX-{index:02d}",
                full_name=f"Gate Out Student {index:02d}",
                gender=Student.Gender.MALE,
                programme=self.programme,
                residency=Student.ResidencyStatus.BOARDING,
                house=self.house,
                dormitory=self.dorm,
            )
            exeat = Exeat.objects.create(
                student=student,
                academic_term=self.term,
                exeat_type=Exeat.ExeatType.TOWN,
                expected_departure=now - timezone.timedelta(hours=2),
                expected_return=now + timezone.timedelta(hours=2),
                destination="Town",
                reason=f"Gate pagination {index}",
                status=Exeat.Status.APPROVED,
                approved_by=self.hm,
            )
            ExeatMovement.objects.create(
                exeat=exeat,
                actual_departure=now - timezone.timedelta(minutes=index + 1),
                departure_recorded_by=self.user_gate.username,
            )

        reconciled_exeat = Exeat.objects.create(
            student=self.boarder2,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(hours=2),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Town",
            reason="Reconciled gate pagination",
            status=Exeat.Status.APPROVED,
            approved_by=self.hm,
        )
        ExeatReconciliation.objects.create(
            exeat=reconciled_exeat,
            outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
            actual_departure=now - timezone.timedelta(hours=1),
            reason="Confirmed departure",
            reconciled_by=self.user_gate,
        )

        self.client.force_login(self.user_gate)
        response = self.client.get(
            "/operations/gate/dashboard/?out_page=2&movement_page=2"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["active_out_page"].paginator.count, 17)
        self.assertEqual(len(response.context["active_out_page"]), 7)
        self.assertEqual(len(response.context["recent_movements_page"]), 6)
        self.assertContains(response, "movement_page=2&out_page=1")

        htmx_response = self.client.get(
            "/operations/gate/",
            HTTP_HX_REQUEST="true",
            HTTP_HX_TARGET="gate-terminal-body",
        )
        self.assertTemplateUsed(
            htmx_response, "core/operations/partials/gate_terminal_body.html"
        )
        self.assertNotContains(htmx_response, "<!DOCTYPE html>")

    def test_gate_officer_dashboard_shows_only_their_current_year_operations(self):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder1,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(hours=2),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Town",
            reason="Current-year gate operation",
            status=Exeat.Status.APPROVED,
            approved_by=self.hm,
        )
        ExeatMovement.objects.create(
            exeat=exeat,
            actual_departure=now - timezone.timedelta(hours=1),
            actual_return=now - timezone.timedelta(minutes=30),
            departure_recorded_by=self.user_gate.username,
            return_recorded_by=self.user_gate.username,
        )
        another_exeat = Exeat.objects.create(
            student=self.boarder2,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(hours=2),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Town",
            reason="Another officer operation",
            status=Exeat.Status.APPROVED,
            approved_by=self.hm,
        )
        ExeatMovement.objects.create(
            exeat=another_exeat,
            actual_departure=now - timezone.timedelta(minutes=45),
            departure_recorded_by="another-officer",
        )

        self.client.force_login(self.user_gate)
        response = self.client.get("/operations/gate/dashboard/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["personal_departures_count"], 1)
        self.assertEqual(response.context["personal_returns_count"], 1)
        self.assertEqual(response.context["recent_movements_page"].paginator.count, 1)
        self.assertEqual(
            response.context["recent_movements_page"][0].exeat_id,
            exeat.pk,
        )
        self.assertContains(response, self.year.name)
        self.assertContains(response, "My Gate Operations")
        self.assertContains(response, self.boarder1.full_name)

    def test_roll_call_auto_detects_active_exeat(self):
        """Students currently departed on approved exeat are automatically marked ON_EXEAT."""
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder1,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now,
            expected_return=now + timezone.timedelta(hours=3),
            destination="Town Clinic",
            reason="Dentist",
            status=Exeat.Status.APPROVED,
            approved_by=self.hm,
        )
        movement = ExeatMovement.objects.create(
            exeat=exeat, actual_departure=now, departure_recorded_by="Gate Officer Bob"
        )

        session = create_roll_call_session(
            house=self.house,
            session_type=RollCallSession.SessionType.EVENING,
            conducted_by=self.hm,
        )

        entry_boarder1 = session.entries.get(student=self.boarder1)
        entry_boarder2 = session.entries.get(student=self.boarder2)

        self.assertEqual(entry_boarder1.status, RollCallEntry.Status.ON_EXEAT)
        self.assertEqual(entry_boarder1.status_source, RollCallEntry.StatusSource.GATE)
        self.assertIn("Active Gate Exeat", entry_boarder1.remarks)
        self.assertEqual(entry_boarder2.status, RollCallEntry.Status.UNMARKED)

    def test_roll_call_entries_start_unmarked_and_unmarked_is_not_present(self):
        session = create_roll_call_session(
            house=self.house,
            session_type=RollCallSession.SessionType.EVENING,
            conducted_by=self.hm,
        )

        self.assertEqual(session.unmarked_count, 2)
        self.assertEqual(session.accounted_count, 0)
        self.assertEqual(session.present_count, 0)
        self.assertEqual(session.attendance_rate, 0)

    def test_roll_call_absence_creates_pending_follow_up_not_a_conduct_record(self):
        """An absence is reviewed before it can be recorded as a conduct incident."""
        session = create_roll_call_session(
            house=self.house,
            session_type=RollCallSession.SessionType.EVENING,
            conducted_by=self.hm,
            dormitory=self.dorm,
        )
        entry = session.entries.get(student=self.boarder1)

        self.client.login(username="hm_volta", password="password123")
        resp = self.client.post(
            f"/operations/roll-call/entry/{entry.id}/",
            {"status": RollCallEntry.Status.ABSENT},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)

        entry.refresh_from_db()
        self.assertEqual(entry.status, RollCallEntry.Status.ABSENT)

        follow_up = RollCallAbsenceFollowUp.objects.get(entry=entry)
        self.assertEqual(follow_up.status, RollCallAbsenceFollowUp.Status.PENDING)
        self.assertEqual(follow_up.reported_by, self.user_hm)
        self.assertFalse(
            DisciplinaryRecord.objects.filter(roll_call_entry=entry).exists()
        )
        self.assertContains(resp, "Absence Follow-Up Queue")
        self.assertContains(resp, "Open session to review")

    def test_absence_follow_up_confirmation_creates_audited_conduct_record(self):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
            dormitory=self.dorm,
        )
        entry = session.entries.get(student=self.boarder1)
        self.client.login(username="hm_volta", password="password123")
        page_response = self.client.get(reverse("core:roll_call_sessions"))
        self.assertContains(
            page_response,
            'document.body.addEventListener("showToast"',
        )

        response = self.client.post(
            f"/operations/roll-call/entry/{entry.id}/",
            {"status": RollCallEntry.Status.ABSENT},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("showToast", response["HX-Trigger"])
        self.assertIn("follow-up", response["HX-Trigger"])
        follow_up = RollCallAbsenceFollowUp.objects.get(entry=entry)
        self.assertEqual(follow_up.status, RollCallAbsenceFollowUp.Status.PENDING)
        self.assertFalse(
            DisciplinaryRecord.objects.filter(roll_call_entry=entry).exists()
        )

        duplicate_response = self.client.post(
            f"/operations/roll-call/entry/{entry.id}/",
            {"status": RollCallEntry.Status.ABSENT},
            HTTP_HX_REQUEST="true",
        )
        self.assertIn(
            "already recorded for follow-up", duplicate_response["HX-Trigger"]
        )
        self.assertEqual(RollCallAbsenceFollowUp.objects.filter(entry=entry).count(), 1)

        response = self.client.post(
            reverse("core:roll_call_resolve_absence_follow_up", args=[follow_up.id]),
            {
                "resolution": RollCallAbsenceFollowUp.Status.CONFIRMED,
                "resolution_note": "House staff checked and confirmed the student was absent.",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("conduct incident was recorded", response["HX-Trigger"])
        follow_up.refresh_from_db()
        self.assertEqual(follow_up.status, RollCallAbsenceFollowUp.Status.CONFIRMED)
        self.assertEqual(follow_up.resolved_by, self.user_hm)
        record = DisciplinaryRecord.objects.get(roll_call_follow_up=follow_up)
        self.assertIsNone(record.corrected_at)
        self.assertIn("confirmed after review", record.description.lower())

        response = self.client.post(
            f"/operations/roll-call/entry/{entry.id}/",
            {"status": RollCallEntry.Status.PRESENT},
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("showToast", response["HX-Trigger"])
        self.assertIn("corrected", response["HX-Trigger"])
        entry.refresh_from_db()
        follow_up.refresh_from_db()
        record.refresh_from_db()
        self.assertEqual(entry.status, RollCallEntry.Status.PRESENT)
        self.assertEqual(follow_up.status, RollCallAbsenceFollowUp.Status.CONFIRMED)
        self.assertIsNotNone(record.corrected_at)
        self.assertEqual(record.corrected_by, self.user_hm)
        self.assertIn("changed from Absent to Present", record.correction_note)
        conduct_response = self.client.get("/conduct/")
        self.assertEqual(conduct_response.status_code, 200)
        self.assertContains(conduct_response, "Corrected")
        # The full correction audit trail now lives in the incident detail drawer
        # rather than being crammed into the register row.
        redirect_response = self.client.get(f"/conduct/{record.pk}/detail/")
        self.assertRedirects(
            redirect_response,
            f"/conduct/?incident={record.pk}",
            fetch_redirect_response=False,
        )
        detail_response = self.client.get(
            f"/conduct/{record.pk}/detail/",
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, "retained for audit")

        report = get_detailed_report("discipline", house_id=self.house.pk)
        self.assertIn(("Active incidents", 0), report["summary"])
        self.assertIn(("Corrected records", 1), report["summary"])
        self.assertTrue(report["rows"][0][-1].startswith("Corrected "))

    def test_authorized_absence_and_recording_error_resolutions_do_not_create_incidents(
        self,
    ):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
            dormitory=self.dorm,
        )
        entry = session.entries.get(student=self.boarder1)
        self.client.force_login(self.user_hm)
        self.client.post(
            f"/operations/roll-call/entry/{entry.id}/",
            {"status": RollCallEntry.Status.ABSENT},
        )
        follow_up = RollCallAbsenceFollowUp.objects.get(entry=entry)

        response = self.client.post(
            reverse("core:roll_call_resolve_absence_follow_up", args=[follow_up.id]),
            {
                "resolution": RollCallAbsenceFollowUp.Status.EXCUSED,
                "resulting_status": RollCallEntry.Status.OFFICIAL_ACTIVITY,
                "resolution_note": "Assigned to an authorized school activity.",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        follow_up.refresh_from_db()
        entry.refresh_from_db()
        self.assertEqual(follow_up.status, RollCallAbsenceFollowUp.Status.EXCUSED)
        self.assertEqual(entry.status, RollCallEntry.Status.OFFICIAL_ACTIVITY)
        self.assertEqual(entry.remarks, follow_up.resolution_note)
        self.assertFalse(
            DisciplinaryRecord.objects.filter(roll_call_entry=entry).exists()
        )

        other_entry = session.entries.get(student=self.boarder2)
        update_entry_status(
            other_entry,
            RollCallEntry.Status.ABSENT,
            updated_by=self.user_hm,
        )
        correction = other_entry.absence_follow_ups.get()
        update_entry_status(
            entry,
            RollCallEntry.Status.PRESENT,
            remarks=entry.remarks,
            updated_by=self.user_hm,
        )
        response = self.client.post(
            reverse("core:roll_call_resolve_absence_follow_up", args=[correction.id]),
            {
                "resolution": RollCallAbsenceFollowUp.Status.CORRECTED,
                "resulting_status": RollCallEntry.Status.PRESENT,
                "resolution_note": "A second staff count confirmed the student was present.",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        correction.refresh_from_db()
        other_entry.refresh_from_db()
        self.assertEqual(correction.status, RollCallAbsenceFollowUp.Status.CORRECTED)
        self.assertEqual(other_entry.status, RollCallEntry.Status.PRESENT)
        self.assertFalse(
            DisciplinaryRecord.objects.filter(roll_call_entry=other_entry).exists()
        )

        complete_roll_call_session(session)
        session.refresh_from_db()
        self.assertEqual(session.status, RollCallSession.Status.COMPLETED)

    def test_changing_pending_absence_to_authorized_status_resolves_as_excused(self):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
            dormitory=self.dorm,
        )
        entry = session.entries.get(student=self.boarder1)
        self.client.force_login(self.user_hm)
        self.client.post(
            f"/operations/roll-call/entry/{entry.id}/",
            {"status": RollCallEntry.Status.ABSENT},
        )
        follow_up = RollCallAbsenceFollowUp.objects.get(entry=entry)

        response = self.client.post(
            f"/operations/roll-call/entry/{entry.id}/",
            {
                "status": RollCallEntry.Status.INFIRMARY,
            },
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("authorized exception", response["HX-Trigger"])
        follow_up.refresh_from_db()
        entry.refresh_from_db()
        self.assertEqual(follow_up.status, RollCallAbsenceFollowUp.Status.EXCUSED)
        self.assertEqual(follow_up.resolution_note, "")
        self.assertEqual(entry.status, RollCallEntry.Status.INFIRMARY)
        self.assertFalse(
            DisciplinaryRecord.objects.filter(roll_call_entry=entry).exists()
        )

    def test_excused_roll_call_statuses_do_not_require_a_staff_note(self):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
            dormitory=self.dorm,
        )
        entry = session.entries.get(student=self.boarder1)
        now = timezone.now()
        Exeat.objects.create(
            student=self.boarder1,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(hours=1),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Town",
            reason="Authorized visit",
            status=Exeat.Status.APPROVED,
            approved_by=self.hm,
        )
        self.client.force_login(self.user_hm)

        for status in (
            RollCallEntry.Status.INFIRMARY,
            RollCallEntry.Status.ON_EXEAT,
            RollCallEntry.Status.OFFICIAL_ACTIVITY,
        ):
            response = self.client.post(
                f"/operations/roll-call/entry/{entry.id}/",
                {"status": status},
                HTTP_HX_REQUEST="true",
            )
            self.assertEqual(response.status_code, 200)
            entry.refresh_from_db()
            self.assertEqual(entry.status, status)
            self.assertEqual(entry.remarks, "")

    def test_roll_call_roster_shows_identity_and_status_in_two_columns(self):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
            dormitory=self.dorm,
        )
        self.client.force_login(self.user_hm)

        response = self.client.get(
            reverse("core:roll_call_sessions"),
            {"session_id": session.pk},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Student / Dorm / Class")
        self.assertContains(response, "Attendance Status")
        self.assertContains(
            response,
            "lg:grid-cols-[minmax(0,3fr)_minmax(0,7fr)]",
        )
        self.assertContains(response, "col-span-7")
        self.assertContains(response, "col-span-5")
        for action in (
            'aria-label="Mark Present"',
            'aria-label="Mark Absent"',
            'aria-label="Mark Sick Bay"',
            'aria-label="Mark Official Activity"',
            'aria-label="Mark On Exeat"',
            'aria-label="Reset to Unmarked"',
        ):
            self.assertContains(response, action)
        self.assertContains(response, "min-h-[44px] min-w-0", count=6 * session.entries.count())
        self.assertNotContains(response, "More attendance options")
        self.assertNotContains(response, "Reason for exeat")
        self.assertNotContains(response, "entry-remarks-")

    def test_phone_void_button_sits_below_the_roster(self):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
            created_by=self.user_hm,
            dormitory=self.dorm,
        )
        self.client.force_login(self.user_hm)

        page = self.client.get(
            reverse("core:roll_call_sessions"), {"session_id": session.pk}
        ).content.decode()

        # Laptops keep Void beside the other actions; phones get it after the
        # last student. Only one of the two forms is ever visible.
        void_url = reverse("core:roll_call_delete", args=[session.pk])
        self.assertEqual(page.count(void_url), 2)
        last_student = page.rindex('id="entry-row-')
        self.assertLess(page.index('class="hidden sm:block" action="' + void_url), last_student)
        self.assertGreater(page.index('class="sm:hidden" action="' + void_url), last_student)

    def test_legacy_flag_action_only_queues_absence_for_review(self):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
            dormitory=self.dorm,
        )
        entry = session.entries.get(student=self.boarder1)
        self.client.login(username="hm_volta", password="password123")

        response = self.client.post(
            f"/operations/roll-call/entry/{entry.id}/",
            {
                "status": RollCallEntry.Status.ABSENT,
                "flag_infraction": "true",
            },
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("showToast", response["HX-Trigger"])
        self.assertIn("follow-up", response["HX-Trigger"])
        entry.refresh_from_db()
        self.assertEqual(entry.status, RollCallEntry.Status.ABSENT)
        self.assertTrue(
            entry.absence_follow_ups.filter(
                status=RollCallAbsenceFollowUp.Status.PENDING
            ).exists()
        )
        self.assertContains(response, "Absent")
        self.assertFalse(
            DisciplinaryRecord.objects.filter(roll_call_entry=entry).exists()
        )

    def test_roll_call_htmx_update_refreshes_metrics_and_finalize_state(self):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
            dormitory=self.dorm,
        )
        entries = list(session.entries.order_by("student_id"))
        self.client.login(username="hm_volta", password="password123")

        response = self.client.post(
            f"/operations/roll-call/entry/{entries[0].id}/",
            {"status": RollCallEntry.Status.PRESENT},
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'hx-swap-oob="outerHTML"')
        self.assertContains(
            response, 'disabled title="Mark all students before finalizing"'
        )
        self.assertContains(response, "col-span-12 sm:col-span-6 xl:col-span-5 min-w-0 w-full")
        self.assertContains(response, "grid-cols-12")
        self.assertContains(response, "break-words")
        self.assertContains(response, 'name="status"')
        self.assertContains(response, 'hx-swap="outerHTML"')
        self.assertRegex(
            response.content.decode(),
            rf'<form(?=[^>]*method="post")'
            rf'(?=[^>]*action="/operations/roll-call/entry/{entries[0].id}/")'
            rf'(?=[^>]*hx-post="/operations/roll-call/entry/{entries[0].id}/")'
            rf'(?=[^>]*hx-target="#entry-row-{entries[0].id}")'
            r"[^>]*>",
        )
        self.assertNotContains(response, "entry-remarks-")

        response = self.client.post(
            f"/operations/roll-call/entry/{entries[1].id}/",
            {"status": RollCallEntry.Status.ABSENT},
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(
            response, 'disabled title="Mark all students before finalizing"'
        )
        self.assertContains(response, "Absence follow-up pending")

    def test_roll_call_mark_all_present_changes_only_unmarked_entries(self):
        """Bulk action leaves absent and excused entries alone."""
        session = create_roll_call_session(
            house=self.house,
            session_type=RollCallSession.SessionType.EVENING,
            conducted_by=self.hm,
            dormitory=self.dorm,
        )
        entry1 = session.entries.get(student=self.boarder1)
        entry2 = session.entries.get(student=self.boarder2)
        student3 = Student.objects.create(
            admission_no="SHS-2026-B3",
            index_number="IDX-2026-B3",
            full_name="Third Boarder",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dorm,
            residency=Student.ResidencyStatus.BOARDING,
        )
        entry3 = RollCallEntry.objects.create(
            session=session,
            student=student3,
            status=RollCallEntry.Status.UNMARKED,
        )
        student4 = Student.objects.create(
            admission_no="SHS-2026-B4",
            index_number="IDX-2026-B4",
            full_name="Fourth Boarder",
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=self.house,
            dormitory=self.dorm,
            residency=Student.ResidencyStatus.BOARDING,
        )
        entry4 = RollCallEntry.objects.create(
            session=session,
            student=student4,
            status=RollCallEntry.Status.UNMARKED,
            gate_conflict_at=timezone.now(),
        )

        update_entry_status(
            entry1,
            RollCallEntry.Status.ABSENT,
            updated_by=self.user_hm,
        )
        follow_up = entry1.absence_follow_ups.get()
        infraction = resolve_absence_follow_up(
            follow_up,
            RollCallAbsenceFollowUp.Status.CONFIRMED,
            self.user_hm,
            "House staff verified the student was unexcused.",
            logged_by=self.hm,
        )
        self.assertIsNotNone(infraction)
        entry2.status = RollCallEntry.Status.ON_EXEAT
        entry2.save()

        self.client.login(username="hm_volta", password="password123")
        resp = self.client.post(
            f"/operations/roll-call/{session.id}/mark-all-present/", follow=True
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Mark Eligible Present")

        entry1.refresh_from_db()
        entry2.refresh_from_db()
        entry3.refresh_from_db()
        entry4.refresh_from_db()
        infraction.refresh_from_db()
        self.assertEqual(entry1.status, RollCallEntry.Status.ABSENT)
        self.assertEqual(entry2.status, RollCallEntry.Status.ON_EXEAT)
        self.assertEqual(entry3.status, RollCallEntry.Status.PRESENT)
        self.assertEqual(entry4.status, RollCallEntry.Status.UNMARKED)
        self.assertIsNone(entry4.gate_conflict_reviewed_at)
        self.assertIsNone(infraction.corrected_at)

    def test_attendance_report_counts_unmarked_entries(self):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
        )
        session.entries.filter(student=self.boarder1).update(
            status=RollCallEntry.Status.PRESENT
        )

        report = get_detailed_report(
            "attendance",
            date_from=session.date,
            date_to=session.date,
        )
        row = report["rows"][0]

        self.assertEqual(report["headers"][10], "Unmarked")
        self.assertEqual(row[5], 2)
        self.assertEqual(row[6], 1)
        self.assertEqual(row[10], 1)

    def test_roll_call_cannot_finalize_with_unmarked_entries(self):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
        )

        with self.assertRaisesMessage(ValueError, "2 student(s) are still unmarked"):
            complete_roll_call_session(session)

        session.refresh_from_db()
        self.assertEqual(session.status, RollCallSession.Status.IN_PROGRESS)

    def test_roll_call_finalize_view_blocks_unmarked_and_get_requests(self):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
            dormitory=self.dorm,
        )
        self.client.login(username="hm_volta", password="password123")

        get_response = self.client.get(f"/operations/roll-call/{session.id}/complete/")
        self.assertEqual(get_response.status_code, 405)

        response = self.client.post(
            f"/operations/roll-call/{session.id}/complete/",
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.status, RollCallSession.Status.IN_PROGRESS)
        self.assertContains(response, "2 student(s) are still unmarked")

    def test_roll_call_finalizes_after_all_entries_are_marked(self):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
        )
        session.entries.update(status=RollCallEntry.Status.PRESENT)

        completed_session = complete_roll_call_session(session)

        self.assertEqual(completed_session.status, RollCallSession.Status.COMPLETED)

    def test_gate_terminal_action_departure_and_return(self):
        """Gate Officer can log departure and arrival return through terminal action."""
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder1,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now,
            expected_return=now + timezone.timedelta(hours=2),
            destination="Post Office",
            reason="Package",
            status=Exeat.Status.APPROVED,
            approved_by=self.hm,
        )

        self.client.login(username="gate_officer_bob", password="password123")

        # 1. Log departure
        resp_dep = self.client.post(
            f"/operations/gate/{exeat.id}/departure/",
            {"handover": "alone"},
            follow=True,
        )
        self.assertEqual(resp_dep.status_code, 200)
        movement = ExeatMovement.objects.get(exeat=exeat)
        self.assertIsNotNone(movement.actual_departure)
        self.assertTrue(movement.is_currently_out)

        # 2. Log return
        resp_ret = self.client.post(f"/operations/gate/{exeat.id}/return/", follow=True)
        self.assertEqual(resp_ret.status_code, 200)
        movement.refresh_from_db()
        self.assertIsNotNone(movement.actual_return)
        self.assertEqual(movement.state_display, "Returned")

    def test_gate_departures_reconcile_only_unmarked_entries_and_surface_conflicts(
        self,
    ):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
            dormitory=self.dorm,
        )
        marked_entry = session.entries.get(student=self.boarder1)
        unmarked_entry = session.entries.get(student=self.boarder2)
        marked_entry.status = RollCallEntry.Status.PRESENT
        marked_entry.save()

        now = timezone.now()
        exeats = []
        for student in (self.boarder1, self.boarder2):
            exeats.append(
                Exeat.objects.create(
                    student=student,
                    academic_term=self.term,
                    exeat_type=Exeat.ExeatType.TOWN,
                    expected_departure=now - timezone.timedelta(minutes=1),
                    expected_return=now + timezone.timedelta(hours=2),
                    destination="Town",
                    reason="Authorized visit",
                    status=Exeat.Status.APPROVED,
                    approved_by=self.hm,
                )
            )

        self.client.force_login(self.user_gate)
        first_response = self.client.post(
            f"/operations/gate/{exeats[0].id}/departure/",
            {"handover": "alone"},
            follow=True,
        )
        self.assertEqual(first_response.status_code, 200)
        marked_entry.refresh_from_db()
        self.assertEqual(marked_entry.status, RollCallEntry.Status.PRESENT)
        self.assertIsNotNone(marked_entry.gate_conflict_at)
        self.assertIsNone(marked_entry.gate_conflict_reviewed_at)

        second_response = self.client.post(
            f"/operations/gate/{exeats[1].id}/departure/",
            {"handover": "alone"},
            follow=True,
        )
        self.assertEqual(second_response.status_code, 200)
        unmarked_entry.refresh_from_db()
        self.assertEqual(unmarked_entry.status, RollCallEntry.Status.ON_EXEAT)
        self.assertEqual(unmarked_entry.status_source, RollCallEntry.StatusSource.GATE)

        with self.assertRaisesMessage(ValueError, "gate/roll-call discrepancy"):
            complete_roll_call_session(session)

        self.client.force_login(self.user_hm)
        review_response = self.client.post(
            f"/operations/roll-call/entry/{marked_entry.id}/",
            {
                "status": RollCallEntry.Status.PRESENT,
                "remarks": "Staff confirmed the student attended before departing.",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(review_response.status_code, 409)
        marked_entry.refresh_from_db()
        self.assertIsNone(marked_entry.gate_conflict_reviewed_at)

        self.client.force_login(self.user_gate)
        return_response = self.client.post(
            f"/operations/gate/{exeats[0].id}/return/",
            follow=True,
        )
        self.assertEqual(return_response.status_code, 200)

        self.client.force_login(self.user_hm)
        review_response = self.client.post(
            f"/operations/roll-call/entry/{marked_entry.id}/",
            {
                "status": RollCallEntry.Status.PRESENT,
                "remarks": "Staff confirmed the student attended before departing.",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(review_response.status_code, 200)
        marked_entry.refresh_from_db()
        self.assertIsNotNone(marked_entry.gate_conflict_reviewed_at)
        self.assertEqual(marked_entry.gate_conflict_reviewed_by, self.user_hm)
        complete_roll_call_session(session)

        self.client.force_login(self.user_gate)
        self.client.post(f"/operations/gate/{exeats[1].id}/return/", follow=True)
        unmarked_entry.refresh_from_db()
        self.assertEqual(unmarked_entry.status, RollCallEntry.Status.ON_EXEAT)

    def test_resolve_absence_follow_up_blocks_present_while_out_on_exeat_or_sick_bay(
        self,
    ):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
            dormitory=self.dorm,
        )
        entry = session.entries.get(student=self.boarder1)
        update_entry_status(
            entry,
            RollCallEntry.Status.ABSENT,
            updated_by=self.user_hm,
        )
        follow_up = entry.absence_follow_ups.get()

        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder1,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(minutes=5),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Town",
            reason="Authorized visit",
            status=Exeat.Status.APPROVED,
            approved_by=self.hm,
        )
        ExeatMovement.objects.create(
            exeat=exeat,
            actual_departure=now - timezone.timedelta(minutes=1),
        )

        with self.assertRaisesMessage(ValueError, "unreturned gate exeat"):
            resolve_absence_follow_up(
                follow_up,
                RollCallAbsenceFollowUp.Status.CORRECTED,
                self.user_hm,
                "Trying to mark present while still out.",
                RollCallEntry.Status.PRESENT,
            )

    def test_expired_unswept_session_renders_locked_and_allows_correction_request(self):
        session = create_roll_call_session(
            house=self.house,
            conducted_by=self.hm,
            dormitory=self.dorm,
        )
        entry = session.entries.get(student=self.boarder1)
        update_entry_status(
            entry,
            RollCallEntry.Status.ABSENT,
            updated_by=self.user_hm,
        )
        RollCallSession.objects.filter(pk=session.pk).update(
            created_at=timezone.now() - timezone.timedelta(hours=2)
        )

        self.client.force_login(self.user_hm)
        page = self.client.get(f"/operations/roll-call/?session_id={session.pk}")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Expired")
        self.assertContains(page, "Request correction")
        self.assertNotContains(page, 'aria-label="Mark Present"')

        correction_page = self.client.get(
            f"/operations/roll-call/entry/{entry.pk}/correction/"
        )
        self.assertEqual(correction_page.status_code, 200)

        submitted = self.client.post(
            f"/operations/roll-call/entry/{entry.pk}/correction/",
            {
                "requested_status": RollCallEntry.Status.ON_EXEAT,
                "requested_remarks": "Approved exeat verified",
                "reason": "Student departed before muster.",
                "evidence": "Gate register #102",
            },
        )
        self.assertEqual(submitted.status_code, 302)
        session.refresh_from_db()
        self.assertEqual(session.status, RollCallSession.Status.EXPIRED)

    @override_settings(EXEAT_ALLOWED_START_HOUR=0, EXEAT_ALLOWED_END_HOUR=24)
    def test_exeat_detail_departure_and_mid_session_return_sync_open_roll_call(self):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder1,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timezone.timedelta(minutes=5),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Town",
            reason="Authorized visit",
            status=Exeat.Status.APPROVED,
            approved_by=self.hm,
        )

        admin_user = User.objects.create_user(
            username="exeat_action_admin", password="password123"
        )
        admin_profile = get_user_profile(admin_user)
        admin_profile.role = StaffRole.ADMIN
        admin_profile.save(update_fields=["role"])

        self.client.force_login(admin_user)
        with timezone.override("Asia/Tokyo"):
            session = create_roll_call_session(
                house=self.house,
                conducted_by=self.hm,
                dormitory=self.dorm,
            )
            entry = session.entries.get(student=self.boarder1)
            depart_resp = self.client.post(
                f"/exeats/{exeat.pk}/action/departure/",
                {"handover": "alone"},
                follow=True,
            )
            self.assertEqual(depart_resp.status_code, 200)
            entry.refresh_from_db()
            self.assertEqual(entry.status, RollCallEntry.Status.ON_EXEAT)
            self.assertEqual(entry.status_source, RollCallEntry.StatusSource.GATE)
            self.assertIn("JST", entry.remarks or "")
            self.assertNotIn("UTC", entry.remarks or "")

            return_resp = self.client.post(
                f"/exeats/{exeat.pk}/action/return/",
                follow=True,
            )
            self.assertEqual(return_resp.status_code, 200)
            entry.refresh_from_db()
            self.assertEqual(entry.status, RollCallEntry.Status.UNMARKED)
            self.assertEqual(entry.status_source, RollCallEntry.StatusSource.STAFF)

    def test_gate_verify_pass_lookup(self):
        """Gate terminal barcode/pass lookup locates approved exeat."""
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder1,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now,
            expected_return=now + timezone.timedelta(hours=2),
            destination="Supermarket",
            reason="Provisions",
            status=Exeat.Status.APPROVED,
            approved_by=self.hm,
        )

        self.client.login(username="gate_officer_bob", password="password123")
        resp = self.client.get(f"/operations/gate/verify/?q={exeat.exeat_number}")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(self.boarder1.full_name.encode(), resp.content)
        self.assertIn(exeat.exeat_number.encode(), resp.content)

    def test_gate_ready_count_only_includes_passes_that_can_depart_now(self):
        now = timezone.now()
        expired_boarder = Student.objects.create(
            admission_no="SHS-2026-B3",
            index_number="IDX-2026-B3",
            full_name="Third Boarding Student",
            gender=Student.Gender.MALE,
            date_of_birth=now.date() - timezone.timedelta(days=365 * 16),
            programme=self.programme,
            residency=Student.ResidencyStatus.BOARDING,
            house=self.house,
            dormitory=self.dorm,
        )
        with override_settings(
            EXEAT_ALLOWED_START_HOUR=0,
            EXEAT_ALLOWED_END_HOUR=24,
        ):
            for student, departure, expected_return, reason in (
                (
                    self.boarder1,
                    now - timezone.timedelta(minutes=10),
                    now + timezone.timedelta(hours=1),
                    "Ready now",
                ),
                (
                    self.boarder2,
                    now + timezone.timedelta(hours=1),
                    now + timezone.timedelta(hours=2),
                    "Scheduled later",
                ),
                (
                    expired_boarder,
                    now - timezone.timedelta(hours=2),
                    now - timezone.timedelta(hours=1),
                    "Already expired",
                ),
            ):
                Exeat.objects.create(
                    student=student,
                    academic_term=self.term,
                    exeat_type=Exeat.ExeatType.TOWN,
                    expected_departure=departure,
                    expected_return=expected_return,
                    destination="Town",
                    reason=reason,
                    status=Exeat.Status.APPROVED,
                    approved_by=self.hm,
                )

        self.client.force_login(self.user_gate)
        with override_settings(
            EXEAT_ALLOWED_START_HOUR=0,
            EXEAT_ALLOWED_END_HOUR=24,
        ):
            response = self.client.get("/operations/gate/")
            dashboard = self.client.get("/operations/gate/dashboard/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["awaiting_departure_count"], 3)
        self.assertEqual(response.context["ready_for_exit_count"], 1)
        self.assertContains(response, "Movement Logging Available")
        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(dashboard.context["ready_for_exit_count"], 1)
        self.assertContains(dashboard, "Gate Exit Window")
        self.assertContains(dashboard, "Open")
        self.assertContains(dashboard, "1 Ready Now")

        with override_settings(
            EXEAT_ALLOWED_START_HOUR=24,
            EXEAT_ALLOWED_END_HOUR=24,
        ):
            response = self.client.get("/operations/gate/")
            dashboard_closed = self.client.get("/operations/gate/dashboard/")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["gate_departure_window_open"])
        self.assertEqual(response.context["ready_for_exit_count"], 0)
        self.assertEqual(dashboard_closed.status_code, 200)
        self.assertFalse(dashboard_closed.context["gate_departure_window_open"])
        self.assertEqual(dashboard_closed.context["ready_for_exit_count"], 0)
        self.assertContains(dashboard_closed, "Curfew / Closed")

    @override_settings(
        EXEAT_ALLOWED_START_HOUR=0,
        EXEAT_ALLOWED_END_HOUR=24,
        GATE_DEPARTURE_GRACE_MINUTES=30,
    )
    def test_gate_departure_grace_allows_early_exit_and_ready_counts(self):
        now = timezone.now()
        grace_exeats = []
        for student, reason in (
            (self.boarder1, "Grace terminal exit"),
            (self.boarder2, "Grace table exit"),
        ):
            grace_exeats.append(
                Exeat.objects.create(
                    student=student,
                    academic_term=self.term,
                    exeat_type=Exeat.ExeatType.TOWN,
                    expected_departure=now + timezone.timedelta(minutes=10),
                    expected_return=now + timezone.timedelta(hours=2),
                    destination="Town",
                    reason=reason,
                    status=Exeat.Status.APPROVED,
                    approved_by=self.hm,
                )
            )

        self.client.force_login(self.user_gate)
        gate_response = self.client.get("/operations/gate/")
        dashboard_response = self.client.get("/operations/gate/dashboard/")

        self.assertEqual(gate_response.status_code, 200)
        self.assertEqual(gate_response.context["ready_for_exit_count"], 2)
        self.assertEqual(dashboard_response.status_code, 200)
        self.assertEqual(dashboard_response.context["ready_for_exit_count"], 2)
        self.assertContains(dashboard_response, "Window Active")
        self.assertContains(dashboard_response, "2 Ready Now")

        gate_departure_response = self.client.post(
            f"/operations/gate/{grace_exeats[0].pk}/departure/",
            {"handover": "alone"},
            follow=True,
        )
        self.assertEqual(gate_departure_response.status_code, 200)
        self.assertTrue(
            ExeatMovement.objects.filter(
                exeat=grace_exeats[0], actual_departure__isnull=False
            ).exists()
        )

        admin = User.objects.create_user(
            username="gate_grace_admin", password="password123"
        )
        admin_profile = get_user_profile(admin)
        admin_profile.role = StaffRole.ADMIN
        admin_profile.save(update_fields=["role"])
        self.client.force_login(admin)
        table_response = self.client.get("/exeats/")
        self.assertContains(table_response, "Log Gate Departure")

        exeat_action_response = self.client.post(
            f"/exeats/{grace_exeats[1].pk}/action/departure/",
            {"handover": "alone"},
            follow=True,
        )
        self.assertEqual(exeat_action_response.status_code, 200)
        self.assertTrue(
            ExeatMovement.objects.filter(
                exeat=grace_exeats[1], actual_departure__isnull=False
            ).exists()
        )

    @override_settings(
        EXEAT_ALLOWED_START_HOUR=0,
        EXEAT_ALLOWED_END_HOUR=24,
        GATE_DEPARTURE_GRACE_MINUTES=30,
    )
    def test_gate_departure_outside_grace_stays_blocked_in_views_and_ui(self):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.boarder1,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timezone.timedelta(minutes=45),
            expected_return=now + timezone.timedelta(hours=2),
            destination="Town",
            reason="Beyond grace",
            status=Exeat.Status.APPROVED,
            approved_by=self.hm,
        )

        self.client.force_login(self.user_gate)
        dashboard_response = self.client.get("/operations/gate/dashboard/")
        self.assertEqual(dashboard_response.status_code, 200)
        self.assertEqual(dashboard_response.context["ready_for_exit_count"], 0)
        self.assertContains(dashboard_response, "Scheduled later")

        gate_departure_response = self.client.post(
            f"/operations/gate/{exeat.pk}/departure/",
            {"handover": "alone"},
            follow=True,
        )
        self.assertEqual(gate_departure_response.status_code, 200)
        self.assertFalse(ExeatMovement.objects.filter(exeat=exeat).exists())
        messages = [str(message) for message in gate_departure_response.context["messages"]]
        self.assertTrue(any("is available at" in message for message in messages))

        admin = User.objects.create_user(
            username="gate_grace_admin_blocked", password="password123"
        )
        admin_profile = get_user_profile(admin)
        admin_profile.role = StaffRole.ADMIN
        admin_profile.save(update_fields=["role"])
        self.client.force_login(admin)
        table_response = self.client.get("/exeats/")
        self.assertContains(table_response, "Departure available")
        self.assertNotContains(table_response, "Log Gate Departure")

        exeat_action_response = self.client.post(
            f"/exeats/{exeat.pk}/action/departure/",
            {"handover": "alone"},
            follow=True,
        )
        self.assertEqual(exeat_action_response.status_code, 200)
        self.assertFalse(ExeatMovement.objects.filter(exeat=exeat).exists())
        messages = [
            str(message) for message in exeat_action_response.context["messages"]
        ]
        self.assertTrue(any("is available at" in message for message in messages))


class HouseScopedAccessTests(TestCase):
    def setUp(self):
        today = timezone.now().date()
        self.year = AcademicYear.objects.create(
            start_date=today,
            end_date=today + timezone.timedelta(days=300),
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
        self.programme = Programme.objects.create(name="Science", code="SCI")
        self.house_a = House.objects.create(name="Amber House")
        self.dorm_a = Dormitory.objects.create(
            house=self.house_a,
            name="Amber Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=10,
        )
        self.house_b = House.objects.create(name="Cobalt House")
        self.dorm_b = Dormitory.objects.create(
            house=self.house_b,
            name="Cobalt Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=10,
        )

        self.hm_user = User.objects.create_user(
            username="amber_hm", password="password123"
        )
        hm_profile = get_user_profile(self.hm_user)
        hm_profile.role = StaffRole.HOUSEMASTER
        hm_profile.save(update_fields=["role"])
        hm_profile.roll_call_dormitories.add(self.dorm_a)
        self.hm_a = HouseMaster.objects.create(
            user=self.hm_user,
            full_name="Amber Housemaster",
            staff_id="SCOPE-HM-A",
            phone_number="+233200000011",
            house=self.house_a,
        )
        self.hm_b = HouseMaster.objects.create(
            full_name="Cobalt Housemaster",
            staff_id="SCOPE-HM-B",
            phone_number="+233200000012",
            house=self.house_b,
        )

        self.gate_user = User.objects.create_user(
            username="amber_gate", password="password123"
        )
        self.gate_hm = HouseMaster.objects.create(
            user=self.gate_user,
            full_name="Amber Gate Officer",
            staff_id="SCOPE-GATE-A",
            phone_number="+233200000013",
            house=self.house_a,
        )
        gate_profile = get_user_profile(self.gate_user)
        gate_profile.role = StaffRole.GATE_OFFICER
        gate_profile.save(update_fields=["role"])

        self.tutor_user = User.objects.create_user(
            username="amber_tutor", password="password123"
        )
        self.tutor_hm = HouseMaster.objects.create(
            user=self.tutor_user,
            full_name="Amber House Tutor",
            staff_id="SCOPE-TUTOR-A",
            phone_number="+233200000014",
            house=self.house_a,
        )
        tutor_profile = get_user_profile(self.tutor_user)
        tutor_profile.role = StaffRole.HOUSE_TUTOR
        tutor_profile.save(update_fields=["role"])

        self.student_a = self.create_boarder(
            "SCOPE-A", "Amber Student", self.house_a, self.dorm_a
        )
        self.student_b = self.create_boarder(
            "SCOPE-B", "Cobalt Student", self.house_b, self.dorm_b
        )
        now = timezone.now()
        self.exeat_a = self.create_exeat("SCOPE-EX-A", self.student_a, now)
        self.exeat_b = self.create_exeat("SCOPE-EX-B", self.student_b, now)
        self.session_a = create_roll_call_session(
            house=self.house_a,
            conducted_by=self.hm_a,
            dormitory=self.dorm_a,
        )
        self.session_b = create_roll_call_session(
            house=self.house_b,
            conducted_by=self.hm_b,
            dormitory=self.dorm_b,
        )

    def create_boarder(self, suffix, name, house, dormitory):
        return Student.objects.create(
            admission_no=suffix,
            index_number=f"IDX-{suffix}",
            full_name=name,
            gender=Student.Gender.MALE,
            programme=self.programme,
            house=house,
            dormitory=dormitory,
            residency=Student.ResidencyStatus.BOARDING,
        )

    def create_exeat(self, number, student, now):
        return Exeat.objects.create(
            exeat_number=number,
            student=student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now,
            expected_return=now + timezone.timedelta(hours=3),
            destination="Town",
            reason="House-scoped test",
            status=Exeat.Status.PENDING,
        )

    def test_housemaster_exeat_list_search_and_object_actions_are_scoped(self):
        self.client.force_login(self.hm_user)

        response = self.client.get("/exeats/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "SCOPE-EX-A")
        self.assertNotContains(response, "SCOPE-EX-B")
        self.assertEqual(response.context["total_count"], 1)

        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["total_boarders"], 1)
        self.assertEqual(response.context["total_capacity"], 10)
        self.assertNotContains(response, "Cobalt Student")

        response = self.client.get("/exeats/search-students/?q=Student")
        self.assertContains(response, "Amber Student")
        self.assertNotContains(response, "Cobalt Student")

        response = self.client.get(f"/exeats/new/?student_id={self.student_b.pk}")
        self.assertIsNone(response.context["selected_student"])
        before_create = Exeat.objects.count()
        response = self.client.post(
            "/exeats/new/",
            {
                "student": str(self.student_b.pk),
                "exeat_type": Exeat.ExeatType.TOWN,
                "expected_departure": (
                    timezone.now() + timezone.timedelta(hours=1)
                ).strftime("%Y-%m-%dT%H:%M"),
                "expected_return": (
                    timezone.now() + timezone.timedelta(hours=3)
                ).strftime("%Y-%m-%dT%H:%M"),
                "destination": "Town",
                "reason": "Out-of-house application attempt",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Exeat.objects.count(), before_create)

        response = self.client.get(f"/exeats/{self.exeat_b.pk}/")
        self.assertEqual(response.status_code, 404)
        response = self.client.post(f"/exeats/{self.exeat_b.pk}/action/cancel/")
        self.assertEqual(response.status_code, 404)
        self.exeat_b.refresh_from_db()
        self.assertEqual(self.exeat_b.status, Exeat.Status.PENDING)

    def test_housing_report_room_placement_excludes_students_without_dormitory(self):
        awaiting_dormitory = self.create_boarder(
            "SCOPE-A-NODORM", "Unassigned Amber Student", self.house_a, self.dorm_a
        )
        Student.objects.filter(pk=awaiting_dormitory.pk).update(dormitory=None)
        self.client.force_login(self.hm_user)

        response = self.client.get("/reports/?report=housing")

        self.assertEqual(response.status_code, 200)
        summary = dict(response.context["report"]["summary"])
        self.assertEqual(summary["Awaiting dorm placement"], 1)
        self.assertEqual(summary["Awaiting room placement"], 1)
        room_attention = [
            item["detail"]
            for item in response.context["report"]["attention"]
            if item["label"] == "Awaiting a room"
        ]
        self.assertEqual(
            room_attention,
            ["1 boarder in a dormitory but not assigned to a room"],
        )

    def test_housemaster_cannot_read_or_change_another_house_roll_call(self):
        self.client.force_login(self.hm_user)

        response = self.client.get(
            f"/operations/roll-call/?session_id={self.session_b.pk}"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [session.pk for session in response.context["recent_sessions"]],
            [self.session_a.pk],
        )
        self.assertIsNone(response.context["current_session"])

        response = self.client.post(
            f"/operations/roll-call/{self.session_b.pk}/complete/"
        )
        self.assertEqual(response.status_code, 404)
        self.session_b.refresh_from_db()
        self.assertEqual(self.session_b.status, RollCallSession.Status.IN_PROGRESS)

        response = self.client.post(
            "/operations/roll-call/new/",
            {
                "dormitory": str(self.dorm_b.pk),
                "session_type": RollCallSession.SessionType.EVENING,
            },
        )
        self.assertEqual(response.status_code, 404)

    def test_gate_operations_cover_all_houses(self):
        now = timezone.now()
        self.exeat_a.status = Exeat.Status.APPROVED
        self.exeat_a.approved_by = self.hm_a
        self.exeat_a.expected_departure = now - timezone.timedelta(minutes=1)
        self.exeat_a.save()
        self.exeat_b.status = Exeat.Status.APPROVED
        self.exeat_b.approved_by = self.hm_b
        self.exeat_b.expected_departure = now - timezone.timedelta(minutes=1)
        self.exeat_b.save()
        self.client.force_login(self.gate_user)

        response = self.client.get(
            f"/operations/gate/verify/?q={self.exeat_b.exeat_number}"
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Cobalt Student")

        response = self.client.post(f"/operations/gate/{self.exeat_b.pk}/departure/", {"handover": "alone"})
        self.assertEqual(response.status_code, 302)
        movement = ExeatMovement.objects.get(exeat=self.exeat_b)
        self.assertIsNotNone(movement.actual_departure)

        response = self.client.post(f"/operations/gate/{self.exeat_b.pk}/return/")
        self.assertEqual(response.status_code, 302)
        movement.refresh_from_db()
        self.assertIsNotNone(movement.actual_return)

    def test_unassigned_gate_officer_gets_school_wide_gate_landing_only(self):
        now = timezone.now()
        for exeat, housemaster in (
            (self.exeat_a, self.hm_a),
            (self.exeat_b, self.hm_b),
        ):
            exeat.status = Exeat.Status.APPROVED
            exeat.approved_by = housemaster
            exeat.expected_departure = now - timezone.timedelta(minutes=1)
            exeat.save()

        gate_user = User.objects.create_user(
            username="central_gate",
            password="password123",
        )
        profile = get_user_profile(gate_user)
        profile.role = StaffRole.GATE_OFFICER
        profile.save(update_fields=["role"])
        self.client.force_login(gate_user)

        dashboard_response = self.client.get("/")
        self.assertRedirects(
            dashboard_response,
            "/operations/gate/dashboard/",
            fetch_redirect_response=False,
        )
        dash_response = self.client.get("/operations/gate/dashboard/")
        self.assertEqual(dash_response.status_code, 200)
        self.assertContains(dash_response, "Amber Student")
        self.assertContains(dash_response, "Cobalt Student")
        gate_response = self.client.get("/operations/gate/")
        self.assertEqual(gate_response.status_code, 200)
        self.assertEqual(gate_response.context["awaiting_departure_count"], 2)
        self.assertTrue(gate_response.context["can_access_gate"])
        self.assertFalse(gate_response.context["can_view_houses"])

        verify_response = self.client.get(
            f"/operations/gate/verify/?q={self.exeat_b.exeat_number}"
        )
        self.assertContains(verify_response, "Cobalt Student")

        response = self.client.post(f"/operations/gate/{self.exeat_b.pk}/departure/", {"handover": "alone"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            ExeatMovement.objects.filter(
                exeat=self.exeat_b,
                actual_departure__isnull=False,
            ).exists()
        )

        response = self.client.get("/operations/gate/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["total_boarders"], 2)
        self.assertNotIn("houses", response.context)

    def test_report_filter_form_defaults_and_submits_selected_report(self):
        self.client.force_login(self.hm_user)

        response = self.client.get("/reports/")
        self.assertEqual(
            response.context["report_filters"]["report"].value(), "housing"
        )
        self.assertEqual(
            response.context["report"]["title"], "Boarding Occupancy & Placement"
        )
        self.assertContains(response, 'action="/reports/#report-results"')
        self.assertContains(response, 'method="get"')
        self.assertContains(response, 'name="report"')
        self.assertContains(response, 'id="report-results"')
        # Boarding rows are grouped by cohort (beds are not interchangeable
        # across gender) and labelled with the placement vocabulary.
        self.assertContains(response, "Room to spare")
        self.assertEqual(
            [group["label"] for group in response.context["report"]["cohort_groups"]],
            ["Boys"],
        )
        self.assertNotContains(response, "Total Boarders")

        response = self.client.get("/reports/", {"report": "attendance"})
        self.assertEqual(
            response.context["report_filters"]["report"].value(), "attendance"
        )
        self.assertEqual(
            response.context["report"]["title"], "Roll-call Attendance & Follow-up"
        )
        self.assertContains(response, "Total Boarders")
        self.assertContains(response, 'id="report-results"')

    def test_housemaster_report_access_is_limited_to_allowed_reports(self):
        self.client.force_login(self.hm_user)

        dashboard = self.client.get("/reports/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(
            [category["id"] for category in dashboard.context["report_categories"]],
            ["housing", "attendance", "exeats", "conduct"],
        )
        self.assertNotContains(dashboard, "SMS usage")
        self.assertNotContains(dashboard, "Staff activity &amp; workload")
        self.assertNotContains(dashboard, "Termly KPI pack")
        self.assertNotContains(dashboard, "Demographics")

        for path in (
            "/reports/?report=staff_activity",
            "/reports/print/?report=staff_activity",
            "/reports/export/?report=staff_activity&format=csv",
            "/reports/boarding-kpi/",
            "/reports/boarding-kpi/export/",
            "/reports/demographics/",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 403)

        sms_usage = self.client.get("/reports/sms-usage/")
        self.assertEqual(sms_usage.status_code, 302)

    def test_reports_are_denied_to_gate_officer_and_tutor(self):
        self.client.force_login(self.gate_user)
        self.assertEqual(self.client.get("/reports/").status_code, 302)
        self.assertEqual(self.client.get("/reports/print/").status_code, 302)
        self.assertRedirects(
            self.client.get("/"),
            "/operations/gate/dashboard/",
            fetch_redirect_response=False,
        )

        self.client.force_login(self.tutor_user)
        self.assertEqual(self.client.get("/reports/").status_code, 302)
        self.assertEqual(self.client.get("/reports/print/").status_code, 302)
        self.assertFalse(self.client.get("/").context["can_view_reports"])

    def test_guardian_sms_nav_entry_matches_the_page_role_gate(self):
        """Only roles that can actually open the compose page get the sidebar link.

        A link that silently bounces a Housemaster back to the dashboard is worse
        than no link, so the nav entry follows role_required on the view itself.
        """
        senior = User.objects.create_user(
            username="sms_nav_senior", password="password123"
        )
        senior_profile = get_user_profile(senior)
        senior_profile.role = StaffRole.SENIOR_HOUSEMASTER
        senior_profile.save(update_fields=["role"])
        domestic_head = User.objects.create_user(
            username="sms_nav_domestic", password="password123"
        )
        domestic_profile = get_user_profile(domestic_head)
        domestic_profile.role = StaffRole.DOMESTIC_HEAD
        domestic_profile.save(update_fields=["role"])
        headmaster = User.objects.create_user(
            username="sms_nav_headmaster", password="password123"
        )
        headmaster_profile = get_user_profile(headmaster)
        headmaster_profile.role = StaffRole.ADMIN
        headmaster_profile.save(update_fields=["role"])

        for user in (headmaster, domestic_head):
            self.client.force_login(user)
            response = self.client.get("/", follow=True)
            self.assertTrue(response.context["can_send_guardian_sms"])
            self.assertContains(response, "Message Guardians")
            self.assertContains(response, 'href="/reports/sms-group/"')

        for user in (senior, self.hm_user, self.gate_user, self.tutor_user):
            self.client.force_login(user)
            response = self.client.get("/", follow=True)
            self.assertFalse(response.context["can_send_guardian_sms"])
            self.assertNotContains(response, "Message Guardians")

    def test_exeat_subpage_keeps_main_sidebar_entry_active(self):
        self.client.force_login(self.hm_user)
        response = self.client.get("/exeats/new/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            'href="/exeats/"',
        )
        self.assertContains(response, 'aria-current="page"', count=1)

    def test_housemaster_reports_and_printable_output_stay_in_assigned_house(self):
        for student, suffix in ((self.student_a, "A"), (self.student_b, "B")):
            DisciplinaryRecord.objects.create(
                student=student,
                academic_term=self.term,
                offense=f"Incident {suffix}",
                description="House-scoped report test",
                severity=DisciplinaryRecord.Severity.MINOR,
                action_taken="Follow-up",
            )
        DisciplinaryRecord.objects.create(
            student=self.student_a,
            academic_term=self.term,
            offense="Incident A",
            description="Second occurrence",
            severity=DisciplinaryRecord.Severity.MAJOR,
            action_taken="Committee review",
        )

        self.client.force_login(self.hm_user)
        response = self.client.get(
            f"/reports/?report=discipline&term={self.term.pk}&house={self.house_b.pk}"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["metrics"]["total_boarders"], 1)
        self.assertTrue(self.client.get("/").context["can_view_reports"])
        self.assertContains(response, "Amber House")
        self.assertNotContains(response, "Cobalt House")
        self.assertContains(response, "Incident A")
        self.assertNotContains(response, "Incident B")
        self.assertEqual(response.context["report"]["record_count"], 2)
        self.assertIn(
            ("Students with 2+ recorded incidents", 1),
            response.context["report"]["summary"],
        )
        self.assertEqual(
            response.context["report"]["sections"][1]["rows"][0][0],
            "Amber Student",
        )
        self.assertEqual(
            response.context["report"]["sections"][0]["rows"][0][0],
            f"{timezone.now().year}-{timezone.now().month:02d}",
        )
        self.assertContains(
            response, "The system records actions taken but not intervention outcomes"
        )

        housing_response = self.client.get("/reports/?report=housing")
        self.assertContains(housing_response, "Amber Block")
        self.assertNotContains(housing_response, "Cobalt Block")
        housing_report = housing_response.context["report"]
        self.assertIn(("Boarders", 1), housing_report["summary"])
        self.assertIn(("Configured beds", 10), housing_report["summary"])
        self.assertIn(("Occupied capacity", "10.0%"), housing_report["summary"])
        # The printed report answers the same question as the dashboard: how
        # many beds are free, and for whom.
        self.assertIn(("Free beds", 9), housing_report["summary"])
        self.assertEqual(
            housing_report["verdict"]["headline"],
            "9 free beds — 9 boys' (10.0% full)",
        )
        print_response = self.client.get("/reports/print/?report=housing")
        self.assertEqual(print_response.status_code, 200)
        self.assertTemplateUsed(print_response, "core/reports/print.html")
        self.assertContains(print_response, "9 free beds — 9 boys&#x27;")
        self.assertContains(print_response, "Amber Block")

        self.create_boarder(
            "SCOPE-A-OVER", "Additional Amber Student", self.house_a, self.dorm_a
        )
        # Simulate a dormitory whose recorded bed count was later corrected to
        # zero while boarders remained assigned. This exercises the report's
        # unrecorded-bed path without bypassing the normal placement guard.
        Dormitory.objects.filter(pk=self.dorm_a.pk).update(capacity=0)
        self.dorm_a.refresh_from_db()
        over_capacity_response = self.client.get("/reports/?report=housing")
        # A block holding boarders with no recorded capacity is reported as
        # unrecorded beds, not as a known capacity that has been exceeded.
        self.assertIn(
            ("Over-capacity dormitories", 0),
            over_capacity_response.context["report"]["summary"],
        )
        unrecorded_report = over_capacity_response.context["report"]
        self.assertIn(
            "Beds unrecorded",
            [row[-1] for row in unrecorded_report["rows"]],
        )
        self.assertIn(
            -2,
            [row[5] for row in unrecorded_report["rows"] if row[1] == "Amber Block"],
        )
        self.assertIn(
            "Beds unrecorded",
            [item["label"] for item in unrecorded_report["attention"]],
        )

        report_day = timezone.now().date().isoformat()
        attendance_response = self.client.get(
            f"/reports/?report=attendance&date_from={report_day}&date_to={report_day}"
        )
        self.assertContains(attendance_response, "Amber House")
        self.assertNotContains(attendance_response, "Cobalt House")
        self.assertEqual(attendance_response.context["report"]["record_count"], 1)
        # Use a distinct session type: two separate musters on the same day
        # count as two absences for the report. Starting a duplicate evening
        # session for the same house/date is now deliberately prevented.
        additional_session = create_roll_call_session(
            house=self.house_a,
            session_type=RollCallSession.SessionType.MORNING,
            conducted_by=self.hm_a,
        )
        self.session_a.entries.filter(student=self.student_a).update(
            status=RollCallEntry.Status.ABSENT
        )
        additional_session.entries.filter(student=self.student_a).update(
            status=RollCallEntry.Status.ABSENT
        )
        attendance_response = self.client.get(
            f"/reports/?report=attendance&date_from={report_day}&date_to={report_day}"
        )
        self.assertIn(
            ("Students with 2+ absences", 1),
            attendance_response.context["report"]["summary"],
        )
        self.assertEqual(
            attendance_response.context["report"]["sections"][0]["rows"][0][0],
            "Amber Student",
        )

        exeat_response = self.client.get(
            f"/reports/?report=exeats&date_from={report_day}&date_to={report_day}"
        )
        self.assertContains(exeat_response, "SCOPE-EX-A")
        self.assertNotContains(exeat_response, "SCOPE-EX-B")
        self.assertEqual(exeat_response.context["report"]["record_count"], 1)

        print_response = self.client.get(
            f"/reports/print/?report=discipline&term={self.term.pk}"
        )
        self.assertEqual(print_response.status_code, 200)
        self.assertContains(print_response, "Incident A")
        self.assertNotContains(print_response, "Cobalt House")
        self.assertNotContains(print_response, "COLLAPSIBLE UTILITY SIDEBAR")
        self.assertContains(print_response, "Students with multiple recorded incidents")
        self.assertContains(
            print_response, "actions taken but not intervention outcomes"
        )
        self.assertTemplateUsed(print_response, "core/reports/print.html")

    def test_admin_and_senior_housemaster_reports_are_school_wide(self):
        SchoolConfiguration.objects.update_or_create(
            defaults={
                "name": "EDEN SENIOR HIGH SCHOOL",
                "address": "School Road, Atebubu",
                "contact_number": "+233 20 123 4567",
            }
        )
        DisciplinaryRecord.objects.create(
            student=self.student_a,
            academic_term=self.term,
            offense="Amber report incident",
            severity=DisciplinaryRecord.Severity.MINOR,
            action_taken="Follow-up",
        )
        DisciplinaryRecord.objects.create(
            student=self.student_b,
            academic_term=self.term,
            offense="Cobalt report incident",
            severity=DisciplinaryRecord.Severity.MAJOR,
            action_taken="Committee review",
        )
        senior = User.objects.create_user(
            username="school_senior", password="password123"
        )
        senior_profile = get_user_profile(senior)
        senior_profile.role = StaffRole.SENIOR_HOUSEMASTER
        senior_profile.save(update_fields=["role"])
        admin = User.objects.create_superuser(
            username="reports_admin",
            email="reports-admin@example.com",
            password="password123",
        )

        for user in (senior, admin):
            self.client.force_login(user)
            response = self.client.get(
                "/reports/?report=discipline&term=" + str(self.term.pk)
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context["metrics"]["total_boarders"], 2)
            self.assertContains(response, "Amber report incident")
            self.assertContains(response, "Cobalt report incident")
            self.assertContains(response, "Amber House")
            self.assertContains(response, "Cobalt House")
            print_response = self.client.get(
                f"/reports/print/?report=discipline&term={self.term.pk}"
            )
            self.assertContains(print_response, "Cobalt report incident")
            self.assertContains(print_response, "EDEN SENIOR HIGH SCHOOL")
            self.assertContains(print_response, "School Road, Atebubu")
            self.assertContains(print_response, "+233 20 123 4567")
            self.assertContains(print_response, "LOGO")

    def test_invalid_report_date_range_is_reported_and_cannot_be_printed(self):
        self.client.force_login(self.hm_user)
        response = self.client.get(
            "/reports/?report=attendance&date_from=2026-10-10&date_to=2026-10-01"
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["report_filters_valid"])
        self.assertContains(response, "End date must be on or after the start date.")
        self.assertContains(response, "The selected report filters are invalid.")
        self.assertContains(response, 'aria-disabled="true"')

        print_response = self.client.get(
            "/reports/print/?report=attendance&date_from=2026-10-10&date_to=2026-10-01"
        )
        self.assertEqual(print_response.status_code, 400)

    def test_house_tutor_keeps_house_scope_without_gaining_approval_authority(self):
        self.client.force_login(self.gate_user)
        response = self.client.post(f"/exeats/{self.exeat_a.pk}/action/approve/")
        self.assertEqual(response.status_code, 302)
        self.exeat_a.refresh_from_db()
        self.assertEqual(self.exeat_a.status, Exeat.Status.PENDING)

        self.client.force_login(self.tutor_user)
        response = self.client.post(f"/exeats/{self.exeat_a.pk}/action/approve/")
        self.assertEqual(response.status_code, 302)
        self.exeat_a.refresh_from_db()
        self.assertEqual(self.exeat_a.status, Exeat.Status.PENDING)

        self.assertEqual(get_user_profile(self.gate_user).role, StaffRole.GATE_OFFICER)
        self.assertEqual(get_user_profile(self.tutor_user).role, StaffRole.HOUSE_TUTOR)

    def test_unassigned_gate_officer_has_gate_access_but_not_house_workspaces(self):
        user = User.objects.create_user(
            username="unassigned_gate", password="password123"
        )
        profile = get_user_profile(user)
        profile.role = StaffRole.GATE_OFFICER
        profile.save(update_fields=["role"])
        self.client.force_login(user)

        gate_response = self.client.get("/operations/gate/")
        self.assertEqual(gate_response.status_code, 200)
        self.assertTrue(gate_response.context["can_access_gate"])
        self.assertFalse(gate_response.context["can_view_houses"])
        self.assertFalse(gate_response.context["can_view_exeats"])
        self.assertEqual(self.client.get("/reports/").status_code, 302)
        self.assertEqual(self.client.get("/reports/print/").status_code, 302)

        unassigned_housemaster = User.objects.create_user(
            username="unassigned_housemaster",
            password="password123",
        )
        housemaster_profile = get_user_profile(unassigned_housemaster)
        housemaster_profile.role = StaffRole.HOUSEMASTER
        housemaster_profile.save(update_fields=["role"])
        self.client.force_login(unassigned_housemaster)
        self.assertEqual(self.client.get("/reports/").status_code, 403)
        self.assertEqual(self.client.get("/reports/print/").status_code, 403)

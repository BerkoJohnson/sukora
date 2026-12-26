"""Staff who only teach never see a dormitory on the exeat pages (D40)."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AcademicTerm,
    AcademicYear,
    Dormitory,
    Exeat,
    House,
    HouseMaster,
    Programme,
    StaffRole,
    Student,
    get_user_profile,
)

DORMITORY = "Volta Hidden Block"


class ExeatDormitoryVisibilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        today = timezone.localdate()
        AcademicTerm.objects.create(
            academic_year=AcademicYear.objects.create(
                start_date=today,
                end_date=today + timezone.timedelta(days=300),
                is_current=True,
            ),
            term=AcademicTerm.TermChoice.TERM_1,
            level=AcademicTerm.LevelChoice.ALL,
            start_date=today,
            end_date=today + timezone.timedelta(days=90),
            is_current=True,
        )
        cls.house = House.objects.create(name="Volta House")
        cls.student = Student.objects.create(
            admission_no="DORM-001",
            index_number="IDX-DORM-001",
            full_name="Kwabena Osei",
            gender=Student.Gender.MALE,
            programme=Programme.objects.create(name="General Arts", code="GA"),
            residency=Student.ResidencyStatus.BOARDING,
            house=cls.house,
            dormitory=Dormitory.objects.create(
                house=cls.house,
                name=DORMITORY,
                gender=Dormitory.GenderBlock.MALE,
                capacity=60,
            ),
        )

    def sign_in(self, role, *, is_teacher=False, house=None, workspace=None):
        username = f"{role.lower()}-{int(is_teacher)}"
        user = get_user_model().objects.create_user(username, password="test-password")
        profile = get_user_profile(user)
        profile.role = role
        profile.is_teacher = is_teacher
        profile.save(update_fields=["role", "is_teacher"])
        if house or role == StaffRole.SENIOR_HOUSEMASTER:
            HouseMaster.objects.create(
                user=user,
                full_name=f"Mr {username}",
                staff_id=f"HM-{username}",
                phone_number="0244000001",
                house=house,
                is_senior_housemaster=role == StaffRole.SENIOR_HOUSEMASTER,
            )
        self.client.force_login(user)
        if workspace:
            session = self.client.session
            session["active_workspace"] = workspace
            session.save()
        return user

    def search(self, **params):
        return self.client.get(
            reverse("core:student_search"), {"q": "Kwabena", **params}
        )

    def create_pages(self):
        url = reverse("core:exeat_create")
        params = {"student_id": self.student.pk}
        return {
            "create page": self.client.get(url, params),
            "create modal": self.client.get(url, params, HTTP_HX_REQUEST="true"),
        }

    def detail(self, user, exeat_type=Exeat.ExeatType.TOWN):
        exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=exeat_type,
            expected_departure=timezone.now() + timezone.timedelta(hours=1),
            expected_return=timezone.now() + timezone.timedelta(hours=4),
            destination="Town",
            reason="Weekend leave",
            created_by=user,
        )
        return self.client.get(reverse("core:exeat_detail", args=[exeat.pk]))

    def request_pages(self, user):
        return {
            "search": self.search(),
            **self.create_pages(),
            "detail": self.detail(user),
        }

    def assert_shown(self, pages):
        for name, response in pages.items():
            with self.subTest(page=name):
                self.assertContains(response, "Kwabena Osei")
                self.assertContains(response, DORMITORY)

    def test_staff_who_only_teach_see_the_house_but_not_the_dormitory(self):
        for role, is_teacher, workspace in (
            (StaffRole.TEACHER, True, None),
            (StaffRole.FORM_MASTER, False, None),
            (StaffRole.HOD, True, "teaching"),
        ):
            with self.subTest(role=role):
                user = self.sign_in(
                    role, is_teacher=is_teacher, workspace=workspace
                )
                for name, response in self.request_pages(user).items():
                    with self.subTest(page=name):
                        self.assertContains(response, "Kwabena Osei")
                        self.assertContains(response, "Volta House")
                        self.assertNotContains(response, DORMITORY)
                        self.assertNotContains(response, "House / dormitory")
                        self.assertNotContains(response, "No Dorm")
                        # A draft saved before D40 may still hold a dormitory.
                        self.assertNotContains(response, "+ selectedStudent.dorm")

    def test_boarding_staff_and_administrators_still_see_the_dormitory(self):
        for role, house in (
            (StaffRole.HEADMASTER, None),
            (StaffRole.ADMIN, None),
            (StaffRole.DOMESTIC_HEAD, None),
            (StaffRole.SENIOR_HOUSEMASTER, None),
            (StaffRole.HOUSEMASTER, self.house),
            (StaffRole.HOUSE_TUTOR, self.house),
        ):
            with self.subTest(role=role):
                self.assert_shown(self.request_pages(self.sign_in(role, house=house)))

    def test_a_housemaster_who_teaches_keeps_it_in_the_teaching_workspace(self):
        user = self.sign_in(
            StaffRole.HOUSEMASTER,
            is_teacher=True,
            house=self.house,
            workspace="teaching",
        )
        self.assert_shown(self.request_pages(user))

    def test_an_academic_head_who_teaches_keeps_it(self):
        self.sign_in(
            StaffRole.ACADEMIC_HEAD, is_teacher=True, workspace="teaching"
        )
        self.assert_shown({"search": self.search(), **self.create_pages()})

    def test_the_medical_lead_and_gate_officers_keep_it(self):
        medic = self.sign_in(StaffRole.MEDICAL)
        self.assert_shown(
            {
                "sick bay search": self.search(mode="sick_bay"),
                "detail": self.detail(medic, Exeat.ExeatType.MEDICAL),
            }
        )
        self.sign_in(StaffRole.GATE_OFFICER)
        self.assert_shown({"gate search": self.search()})

    def test_teachers_cannot_open_the_approval_pages_that_name_it(self):
        exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=timezone.now() + timezone.timedelta(hours=1),
            expected_return=timezone.now() + timezone.timedelta(hours=4),
            destination="Town",
            reason="Weekend leave",
        )
        urls = {
            "approvals hub": reverse("core:exeat_approvals"),
            "review": reverse("core:exeat_review", args=[exeat.pk]),
        }
        self.sign_in(StaffRole.HOUSEMASTER, house=self.house)
        self.assert_shown({name: self.client.get(url) for name, url in urls.items()})

        self.sign_in(StaffRole.TEACHER, is_teacher=True)
        for name, url in urls.items():
            with self.subTest(page=name):
                self.assertRedirects(
                    self.client.get(url),
                    reverse("core:dashboard"),
                    fetch_redirect_response=False,
                )

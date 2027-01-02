"""Tests for the reopening-day list of boarders who have not come back (D47)."""

from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import (
    create_guardian,
    create_house,
    create_school,
    create_staff,
    create_student,
)
from core.models import (
    ArrivalCheck,
    ArrivalRecord,
    AuditEvent,
    Exeat,
    ExeatMovement,
    SchoolConfiguration,
    SMSConfiguration,
    SMSDelivery,
    StaffRole,
    Student,
)

NOT_REPORTED = "has not yet reported back to school"


class ArrivalTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_school()
        cls.house = create_house("Unity House")
        cls.other_house = create_house("Aggrey House")
        cls.head = create_staff("arrival-head", role=StaffRole.DOMESTIC_HEAD)
        cls.senior = create_staff("arrival-senior", role=StaffRole.SENIOR_HOUSEMASTER)
        cls.housemaster = create_staff(
            "arrival-hm", role=StaffRole.HOUSEMASTER, house=cls.house
        )
        cls.tutor = create_staff(
            "arrival-tutor", role=StaffRole.HOUSE_TUTOR, house=cls.house
        )
        cls.teacher = create_staff("arrival-teacher", role=StaffRole.TEACHER)
        cls.ama = cls.boarder("AR-1", "Ama Serwaa", cls.house, "+233200000401")
        cls.kofi = cls.boarder("AR-2", "Kofi Antwi", cls.other_house, "+233200000402")
        cls.day = create_student(
            "AR-3",
            full_name="Esi Day",
            residency=Student.ResidencyStatus.DAY,
        )

    @staticmethod
    def boarder(number, name, house, phone):
        return create_student(
            number,
            full_name=name,
            house=house,
            guardian=create_guardian(f"Parent of {name}", phone),
        )

    def setUp(self):
        cache.clear()
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})

    def open_check(self, user=None):
        self.client.force_login(user or self.head)
        return self.client.post(reverse("core:arrival_check_open"), follow=True)

    def arrive(self, student, user):
        self.client.force_login(user)
        return self.client.post(
            reverse("core:arrival_check_arrive", args=[student.pk]), follow=True
        )

    def page(self, user, **query):
        self.client.force_login(user)
        return self.client.get(reverse("core:arrival_check"), query)

    def names(self, response):
        return [row["student"].full_name for row in response.context["rows"]]

    def texts(self):
        return SMSDelivery.objects.filter(
            event_type=SMSDelivery.EventType.NOT_REPORTED
        )


class OpenAndCloseTests(ArrivalTestCase):
    def test_senior_staff_open_one_check_at_a_time(self):
        self.open_check()
        self.open_check(self.senior)

        check = ArrivalCheck.objects.get()
        self.assertTrue(check.is_open)
        self.assertEqual(check.opened_by, self.head)
        self.assertEqual(
            AuditEvent.objects.filter(action=AuditEvent.Action.ARRIVAL_CHECK).count(),
            1,
        )

    def test_house_staff_and_teachers_cannot_open_one(self):
        for user in (self.housemaster, self.tutor, self.teacher):
            with self.subTest(user.username):
                self.open_check(user)
                self.assertFalse(ArrivalCheck.objects.exists())

    def test_a_closed_check_takes_no_more_arrivals(self):
        self.open_check()
        self.client.post(reverse("core:arrival_check_close"), follow=True)

        self.arrive(self.ama, self.head)

        self.assertFalse(ArrivalCheck.objects.get().is_open)
        self.assertFalse(ArrivalRecord.objects.exists())

    def test_teachers_cannot_see_the_list(self):
        self.open_check()

        self.assertEqual(self.page(self.teacher).status_code, 302)

    def test_a_basic_school_has_no_reopening_list(self):
        SchoolConfiguration.objects.update(enabled_levels=["PRIMARY"])
        cache.clear()

        self.assertEqual(self.page(self.head).status_code, 403)


class ArrivalListTests(ArrivalTestCase):
    def setUp(self):
        super().setUp()
        self.open_check()

    def test_only_boarders_are_expected(self):
        response = self.page(self.head)

        self.assertEqual(self.names(response), ["Kofi Antwi", "Ama Serwaa"])
        self.assertContains(response, "+233200000401")
        self.assertEqual(
            (response.context["expected"], response.context["arrived"]), (2, 0)
        )

    def test_house_staff_see_and_tick_their_own_house_only(self):
        for user in (self.housemaster, self.tutor):
            with self.subTest(user.username):
                self.assertEqual(self.names(self.page(user)), ["Ama Serwaa"])

        response = self.arrive(self.kofi, self.housemaster)

        self.assertEqual(response.status_code, 404)
        self.assertFalse(ArrivalRecord.objects.exists())

    def test_ticking_moves_the_student_off_the_missing_list(self):
        self.arrive(self.ama, self.tutor)
        self.arrive(self.ama, self.housemaster)

        record = ArrivalRecord.objects.get()
        self.assertEqual(record.recorded_by, self.tutor)
        self.assertEqual(self.names(self.page(self.head)), ["Kofi Antwi"])
        arrived = self.page(self.head, show="arrived")
        self.assertEqual(self.names(arrived), ["Ama Serwaa"])

    def test_a_wrong_tick_can_be_undone(self):
        self.arrive(self.ama, self.tutor)

        self.client.post(reverse("core:arrival_check_undo", args=[self.ama.pk]))

        self.assertFalse(ArrivalRecord.objects.exists())
        self.assertTrue(
            AuditEvent.objects.filter(summary__contains="Ama Serwaa").exists()
        )

    def test_senior_staff_can_look_at_one_house(self):
        response = self.page(self.head, house=str(self.house.pk))

        self.assertEqual(self.names(response), ["Ama Serwaa"])
        self.assertEqual(response.context["expected"], 1)

    def test_a_made_up_house_shows_every_house(self):
        response = self.page(self.head, house="not-a-house")

        self.assertEqual(len(self.names(response)), 2)

    def test_a_student_can_be_found_by_name_or_number(self):
        for search in ("antwi", "AR-2"):
            with self.subTest(search):
                response = self.page(self.head, q=search)
                self.assertEqual(self.names(response), ["Kofi Antwi"])


class MessageParentsTests(ArrivalTestCase):
    def setUp(self):
        super().setUp()
        self.open_check()

    def send(self, user=None):
        self.client.force_login(user or self.head)
        return self.client.post(reverse("core:arrival_check_message"), follow=True)

    def test_parents_of_missing_students_get_one_text_a_day(self):
        self.arrive(self.ama, self.head)

        self.send()
        response = self.send()

        text = self.texts().get()
        self.assertEqual(text.phone_number, "+233200000402")
        self.assertIn(f"'Kofi Antwi' {NOT_REPORTED}", text.message)
        self.assertContains(response, "already messaged today")

    def test_only_the_headmaster_and_domestic_head_may_send(self):
        for user in (self.senior, self.housemaster, self.tutor):
            with self.subTest(user.username):
                self.send(user)
                self.assertFalse(self.texts().exists())

    def test_a_student_still_out_on_an_exeat_is_not_reported_missing(self):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.kofi,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timedelta(hours=1),
            expected_return=now + timedelta(days=2),
            destination="Kumasi",
            reason="Family",
        )
        Exeat.objects.filter(pk=exeat.pk).update(status=Exeat.Status.APPROVED)
        ExeatMovement.objects.bulk_create(
            [ExeatMovement(exeat=exeat, actual_departure=now - timedelta(hours=1))]
        )

        response = self.page(self.head)
        self.send()

        self.assertContains(response, "On exeat until")
        self.assertEqual(
            [text.phone_number for text in self.texts()], ["+233200000401"]
        )

    def test_nothing_is_sent_when_sms_is_off(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        cache.clear()

        response = self.send()

        self.assertFalse(self.texts().exists())
        self.assertContains(response, "SMS is switched off")

    def test_students_without_a_usable_number_are_counted(self):
        self.kofi.guardian.__class__.objects.filter(pk=self.kofi.guardian_id).update(
            phone_number=""
        )

        response = self.send()

        self.assertEqual(self.texts().count(), 1)
        self.assertContains(response, "1 with no usable number")

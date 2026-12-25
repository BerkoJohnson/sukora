"""One set of rules for approvals, reviews, alerts and extra beds (D37)."""

from datetime import timedelta

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Campus,
    DisputeCase,
    DormitoryCapacityException,
    Exeat,
    ExeatMovement,
    ExeatReview,
    RollCallEntry,
    RollCallSession,
    SchoolConfiguration,
    StaffNotification,
    StaffRole,
    get_approvable_pending_for_user,
)
from core.services.disputes import open_dispute
from core.services.exeat_workflow import (
    approve_exeat,
    approve_with_override,
    decide_exeat_review,
)
from core.services.late_returns import open_late_return_incident
from core.services.roll_call_corrections import request_roll_call_correction
from core.test_headmaster_role import HeadmasterFixture, fresh

OWN_REQUEST = "You made this request"


class RulesFixture(HeadmasterFixture):
    def setUp(self):
        super().setUp()
        self.housemaster = self.staff(
            "hm", StaffRole.HOUSEMASTER, house=self.house
        )
        self.senior = self.staff(
            "senior", StaffRole.SENIOR_HOUSEMASTER, senior=True
        )
        self.domestic = self.staff("domestic", StaffRole.DOMESTIC_HEAD)

    def status(self, exeat):
        return Exeat.objects.get(pk=exeat.pk).status

    def request(self, created_by, exeat_type=Exeat.ExeatType.TOWN):
        exeat = self.make_exeat(created_by)
        # Night-time test runs must not trip the departure window rule.
        departure = (timezone.localtime() + timedelta(days=1)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        Exeat.objects.filter(pk=exeat.pk).update(
            exeat_type=exeat_type,
            expected_departure=departure,
            expected_return=departure + timedelta(hours=4),
        )
        exeat.refresh_from_db()
        return exeat


class OwnRequestTests(RulesFixture):
    def test_a_housemaster_cannot_approve_their_own_request(self):
        exeat = self.request(self.housemaster)
        client = self.signed_in(self.housemaster)

        response = client.post(
            reverse("core:exeat_action", args=[exeat.pk, "approve"]), follow=True
        )
        self.assertContains(response, OWN_REQUEST)
        review = client.get(reverse("core:exeat_review", args=[exeat.pk]), follow=True)
        self.assertContains(review, OWN_REQUEST)
        client.post(reverse("core:exeat_bulk_approve"), {"exeat_ids": [exeat.pk]})

        app = self.send(self.housemaster, "post", "exeat_approve", {}, [exeat.pk])
        self.assertEqual(app.status_code, 403, app.content)
        self.assertEqual(app.json()["error"]["code"], "own_request")
        bulk = self.send(
            self.housemaster,
            "post",
            "exeat_bulk_approve",
            {"exeat_ids": [str(exeat.pk)]},
        )
        self.assertEqual(bulk.json()["data"]["counts"]["not_approvable"], 1)
        self.assertEqual(self.status(exeat), Exeat.Status.PENDING)

        approve_exeat(exeat, actor=self.senior)
        self.assertEqual(self.status(exeat), Exeat.Status.APPROVED)

    def test_the_page_says_who_must_act_and_offers_to_withdraw(self):
        exeat = self.request(self.housemaster)
        page = reverse("core:exeat_detail", args=[exeat.pk])
        mine = self.signed_in(self.housemaster).get(page)
        self.assertContains(mine, "Waiting for someone else to approve")
        self.assertContains(mine, reverse("core:exeat_withdraw", args=[exeat.pk]))
        self.assertNotContains(mine, "AWAITING YOUR DECISION")
        self.assertNotContains(mine, "Emergency Override</a>")
        theirs = self.signed_in(self.senior).get(page)
        self.assertContains(theirs, "AWAITING YOUR DECISION")
        listing = self.signed_in(self.housemaster).get(reverse("core:exeat_list"))
        self.assertNotContains(
            listing, reverse("core:exeat_action", args=[exeat.pk, "approve"])
        )

    def test_the_queue_leaves_out_own_requests(self):
        own = self.request(self.housemaster)
        self.assertNotIn(own, get_approvable_pending_for_user(self.housemaster))
        self.assertIn(own, get_approvable_pending_for_user(self.senior))
        nobody = self.request(None)
        self.assertIn(nobody, get_approvable_pending_for_user(self.housemaster))

    def test_other_senior_staff_cannot_approve_their_own_either(self):
        for user in (self.senior, self.domestic):
            exeat = self.request(user)
            with self.subTest(user.username):
                with self.assertRaisesMessage(ValueError, OWN_REQUEST):
                    approve_exeat(exeat, actor=user)
                self.assertNotIn(exeat, get_approvable_pending_for_user(user))
            exeat.delete()

    def test_the_final_decision_maker_may_and_the_pass_says_so(self):
        exeat = self.request(self.admin)
        self.assertIn(exeat, get_approvable_pending_for_user(fresh(self.admin)))
        approve_exeat(exeat, actor=fresh(self.admin))
        page = self.signed_in(self.senior).get(
            reverse("core:exeat_detail", args=[exeat.pk])
        )
        self.assertContains(page, "The same person requested and approved it.")
        Exeat.objects.filter(pk=exeat.pk).delete()

        head = self.name_headmaster()
        by_head = self.request(head)
        approve_exeat(by_head, actor=head)
        self.assertEqual(self.status(by_head), Exeat.Status.APPROVED)

    def test_a_pass_someone_approved_for_themselves_earlier_still_works(self):
        exeat = self.request(self.housemaster)
        approve_exeat(exeat, actor=self.senior)
        Exeat.objects.filter(pk=exeat.pk).update(
            approved_by=self.housemaster.housemaster,
            approved_by_user=self.housemaster,
        )
        old = Exeat.objects.get(pk=exeat.pk)
        old.approval_remarks = "Checked at the gate"
        old.save()
        self.assertEqual(self.status(old), Exeat.Status.APPROVED)
        self.assertTrue(ExeatMovement.objects.filter(exeat=old).exists())
        response = self.signed_in(self.housemaster).post(
            reverse("core:exeat_action", args=[old.pk, "cancel"])
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.status(old), Exeat.Status.CANCELLED)

    def test_an_emergency_does_not_wait_but_someone_else_reviews_it(self):
        exeat = self.request(self.senior, Exeat.ExeatType.EMERGENCY)
        self.assertIn(exeat, get_approvable_pending_for_user(self.senior))
        _approved, review = approve_with_override(
            exeat, actor=self.senior, reason="Bereavement"
        )
        self.assertEqual(self.status(exeat), Exeat.Status.APPROVED)
        self.assertEqual(review.status, ExeatReview.Status.PENDING)

    def test_an_urgent_medical_request_offers_the_override(self):
        exeat = self.request(self.senior, Exeat.ExeatType.MEDICAL)
        page = self.signed_in(self.senior).get(
            reverse("core:exeat_detail", args=[exeat.pk])
        )
        self.assertContains(page, "Waiting for someone else to approve")
        self.assertContains(page, reverse("core:exeat_override", args=[exeat.pk]))


class OverrideReviewTests(RulesFixture):
    def test_a_senior_housemaster_authorizes_but_never_reviews(self):
        exeat = self.request(self.housemaster, Exeat.ExeatType.EMERGENCY)
        _approved, review = approve_with_override(
            exeat, actor=self.domestic, reason="Bereavement"
        )
        outcome = {"outcome": ExeatReview.Outcome.UPHELD, "notes": "Checked"}
        web = self.signed_in(self.senior)
        for name, args in (
            ("core:exeat_review_queue", []),
            ("core:exeat_review_decision", [review.pk]),
        ):
            page = web.get(reverse(name, args=args))
            self.assertRedirects(page, reverse("core:dashboard"), msg_prefix=name)
        for method, name, args in (
            ("get", "exeat_review_queue", []),
            ("post", "exeat_review_decision", [review.pk]),
            ("post", "exeat_review_decide", [exeat.pk]),
        ):
            data = outcome if method == "post" else None
            response = self.send(self.senior, method, name, data, args)
            self.assertEqual(response.status_code, 403, (name, response.content))
        with self.assertRaisesMessage(ValueError, "Only the Headmaster or Assistant"):
            decide_exeat_review(
                review, reviewer=self.senior, outcome=outcome["outcome"]
            )

        reviewer = self.staff("domestic2", StaffRole.DOMESTIC_HEAD)
        response = self.send(
            reviewer, "post", "exeat_review_decision", outcome, [review.pk]
        )
        self.assertEqual(response.status_code, 200, response.content)


class CampusAlertTests(RulesFixture):
    def setUp(self):
        super().setUp()
        self.north = Campus.objects.create(name="North", code="N", is_main=True)
        self.south = Campus.objects.create(name="South", code="S")
        self.boarder.campus = self.north
        self.boarder.save(update_fields=["campus"])
        self.on(self.senior, self.north)
        self.on(self.domestic, self.south)

    def on(self, user, campus):
        user.profile.campus = campus
        user.profile.save(update_fields=["campus"])

    def told(self, title):
        return sorted(
            StaffNotification.objects.filter(title=title).values_list(
                "user__username", flat=True
            )
        )

    def late(self, hours):
        exeat = self.make_exeat(self.housemaster)
        Exeat.objects.filter(pk=exeat.pk).update(
            expected_return=timezone.now() - timedelta(hours=hours)
        )
        exeat.refresh_from_db()
        open_late_return_incident(exeat)
        return self.told("Late-return incident opened")

    def test_late_returns_reach_the_students_campus_only(self):
        self.assertEqual(self.late(3), ["hm", "senior"])

    def test_staff_without_a_campus_are_still_told(self):
        self.on(self.domestic, None)
        self.assertEqual(self.late(3), ["domestic", "hm", "senior"])

    def test_the_administrator_is_told_when_nobody_senior_covers_the_campus(self):
        self.on(self.senior, self.south)
        self.assertEqual(self.late(3), ["admin", "admin2", "hm"])

    def test_the_last_stage_still_reaches_the_final_decision_maker(self):
        self.assertEqual(self.late(7), ["admin", "admin2", "hm", "senior"])

    def test_override_alerts_stay_on_campus(self):
        exeat = self.request(self.housemaster, Exeat.ExeatType.EMERGENCY)
        approve_with_override(exeat, actor=self.senior, reason="Urgent")
        title = "Emergency exeat review required"
        self.assertEqual(self.told(title), ["admin", "admin2"])

    def test_dispute_alerts_stay_on_campus(self):
        open_dispute(
            student=self.boarder,
            category=DisputeCase.Category.OTHER,
            details="He says he was in the library.",
            actor=self.housemaster,
        )
        self.assertEqual(
            self.told("Formal dispute opened"), ["admin", "admin2", "senior"]
        )

    def test_roll_call_correction_alerts_stay_on_campus(self):
        session = RollCallSession.objects.create(
            house=self.house,
            dormitory=self.dormitory,
            academic_term=self.request(None).academic_term,
            session_type=RollCallSession.SessionType.EVENING,
            date=timezone.localdate(),
            status=RollCallSession.Status.IN_PROGRESS,
        )
        entry = RollCallEntry.objects.create(
            session=session, student=self.boarder, status=RollCallEntry.Status.ABSENT
        )
        session.status = RollCallSession.Status.COMPLETED
        session.save(update_fields=["status", "updated_at"])
        entry.refresh_from_db()
        request_roll_call_correction(
            entry,
            requested_status=RollCallEntry.Status.PRESENT,
            reason="He was in the study room",
            evidence="Prep register",
            actor=self.housemaster,
        )
        self.assertEqual(
            self.told("Roll-call correction needs approval"),
            ["admin", "admin2", "senior"],
        )


class ExtraBedTests(RulesFixture):
    def setUp(self):
        super().setUp()
        self.start = timezone.now().replace(microsecond=0)

    def add(self, first_day, days, approved_by=None, dormitory=None):
        starts_at = self.start + timedelta(days=first_day)
        return DormitoryCapacityException.objects.create(
            dormitory=dormitory or self.dormitory,
            approved_by=approved_by or fresh(self.domestic),
            starts_at=starts_at,
            ends_at=starts_at + timedelta(days=days),
            additional_capacity=2,
            reason="Roof repair",
        )

    def refused(self, *args, **kwargs):
        with self.assertRaisesMessage(ValidationError, "more than seven days"):
            self.add(*args, **kwargs)

    def test_a_second_week_needs_the_final_decision_maker(self):
        first = self.add(0, 7)
        self.refused(7, 1)
        self.add(7, 7, approved_by=fresh(self.admin))
        head = self.name_headmaster()
        self.refused(14, 1)
        self.add(14, 7, approved_by=head)
        # What was already approved can still be saved.
        first.reason = "Roof repair, block A"
        first.save()

    def test_seven_days_may_be_split(self):
        self.add(0, 3)
        self.add(4, 4)
        self.refused(9, 1)

    def test_a_short_break_does_not_start_the_count_again(self):
        self.add(0, 3)
        self.add(6, 3)
        self.refused(12, 2)
        self.add(16, 7)

    def test_adding_the_earlier_part_later_is_caught_too(self):
        self.add(7, 5)
        self.refused(0, 5)

    def test_cancelled_ones_and_other_dormitories_do_not_count(self):
        first = self.add(0, 7)
        DormitoryCapacityException.objects.filter(pk=first.pk).update(
            cancelled_at=self.start
        )
        self.add(7, 7)
        other = type(self.dormitory).objects.create(
            house=self.house,
            name="Dorm B",
            gender=self.dormitory.gender,
            capacity=10,
        )
        self.add(7, 7, dormitory=other)

    def test_the_page_and_the_app_explain_the_refusal(self):
        self.add(0, 7)
        fields = {
            "dormitory": str(self.dormitory.pk),
            "starts_at": (self.start + timedelta(days=8)).strftime("%Y-%m-%dT%H:%M"),
            "ends_at": (self.start + timedelta(days=9)).strftime("%Y-%m-%dT%H:%M"),
            "additional_capacity": 1,
            "reason": "Repairs are late",
        }
        page = self.signed_in(self.domestic).post(
            reverse("core:dormitory_capacity_exceptions"), fields
        )
        self.assertContains(page, "Only an administrator can approve that.")
        self.name_headmaster()
        app = self.send(self.domestic, "post", "capacity_exceptions", fields)
        self.assertEqual(app.status_code, 400, app.content)
        self.assertIn(
            "Only the Headmaster can approve that.",
            app.json()["error"]["fields"]["ends_at"][0],
        )
        self.assertEqual(DormitoryCapacityException.objects.count(), 1)


class SignInPageTests(RulesFixture):
    def test_every_school_sees_a_school_management_system(self):
        page = self.client.get(reverse("core:login"))
        self.assertContains(page, "School Management")
        self.assertNotContains(page, "Boarding")

    def test_a_school_without_a_name_is_not_called_eden(self):
        SchoolConfiguration.objects.update(name="")
        cache.clear()
        page = self.client.get(
            reverse("core:password_reset_confirm", args=["x", "y"])
        )
        self.assertContains(page, "Your school", status_code=400)
        self.assertNotContains(page, "Eden High School", status_code=400)

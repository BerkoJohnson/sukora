"""The Headmaster makes the final decisions; the administrator runs the system (D36)."""

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest import skipIf
from unittest.mock import patch

from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.api.auth import capabilities
from core.api.tests.factories import (
    create_school,
    create_staff,
    login,
    token_from,
)
from core.models import (
    AcademicTerm,
    ClassGroup,
    DormitoryCapacityException,
    Exeat,
    ExeatReview,
    GroupSMSCampaign,
    SMSConfiguration,
    StaffInvite,
    StaffNotification,
    StaffRole,
    Student,
    StudentContact,
    StudentStatusRequest,
    UserProfile,
    get_approvable_pending_for_user,
    staff_role_choices,
)
from core.services.exeat_workflow import (
    approve_with_override,
    decide_exeat_review,
    notify_overdue_reviews,
)
from core.services.group_sms import (
    decide_emergency_sms_review,
    decide_group_sms_campaign,
    send_emergency_sms_campaign,
)
from core.services.headmaster import can_manage_headmasters, has_final_say
from core.services.mark_approval import approve_marks, can_approve, waiting_for_approval
from core.services.student_status import open_status_request
from core.test_mark_approval import MarkFixture
from core.test_role_flows import RoleFlowFixture
from finance import services as finance
from finance.models import FeePrice, FeeRequest

User = get_user_model()
ADMIN = StaffRole.ADMIN
HEADMASTER = StaffRole.HEADMASTER


def fresh(user):
    """The account as the next request loads it."""
    return User.objects.get(pk=user.pk)


class HeadmasterFixture(RoleFlowFixture):
    def setUp(self):
        super().setUp()
        self.admin = self.staff("admin", ADMIN)
        self.other_admin = self.staff("admin2", ADMIN)
        User.objects.filter(profile__role=ADMIN).update(is_staff=True)

    def name_headmaster(self, username="head"):
        head = self.staff(username, HEADMASTER)
        User.objects.filter(pk=head.pk).update(
            is_staff=True, email=f"{username}@school.test"
        )
        return fresh(head)

    def api(self, user):
        token = token_from(login(self.client_class(), user.username))
        return self.client_class(headers={"Authorization": f"Bearer {token}"})

    def send(self, user, method, name, data=None, args=()):
        return getattr(self.api(user), method)(
            reverse(f"core_api:{name}", args=args),
            data=data,
            content_type="application/json",
        )

    def titles(self, user):
        return list(
            StaffNotification.objects.filter(user=user).values_list("title", flat=True)
        )


class HeadmasterAccessTests(HeadmasterFixture):
    def test_the_role_suits_every_school_and_does_not_teach(self):
        self.assertIn((HEADMASTER, "Headmaster"), staff_role_choices())
        head = self.name_headmaster()
        head.profile.is_teacher = True
        head.profile.save()
        self.assertFalse(head.profile.is_teacher)

    def test_a_headmaster_opens_every_administrator_page(self):
        client = self.signed_in(self.name_headmaster())
        for name in (
            "core:dashboard", "core:configuration", "core:student_registry",
            "core:student_create", "core:exeat_list", "core:exeat_approvals",
            "core:exeat_review_queue", "core:gate_dashboard", "core:reports",
            "core:group_sms", "core:roll_call_sessions", "core:dispute_cases",
            "core:dormitory_capacity_exceptions", "core:gate_duty_assignments",
            "core:sick_bay_visits", "core:admissions", "core:sms_usage",
            "finance:fees_dashboard", "finance:fees_price_create",
        ):
            with self.subTest(name):
                self.assertEqual(client.get(reverse(name)).status_code, 200)
        home = client.get(reverse("core:dashboard"))
        self.assertContains(home, "Headmaster")
        self.assertContains(home, "School Administration Dashboard")

    def test_the_app_treats_a_headmaster_as_an_administrator(self):
        head = self.name_headmaster()
        home = self.api(head).get(reverse("core_api:dashboard")).json()["data"]
        self.assertIn("exeats", home)
        self.assertEqual(
            self.send(head, "get", "staff_accounts").status_code, 200
        )
        allowed = capabilities(head)
        self.assertTrue(allowed["is_admin"])
        self.assertTrue(allowed["is_headmaster"])
        self.assertTrue(allowed["final_approvals"])
        self.assertTrue(allowed["exeats_approve"])
        # Apps installed before this role existed still ask for ADMIN.
        for role, status in ((ADMIN, 200), (HEADMASTER, 200), ("TEACHER", 403)):
            response = login(self.client_class(), "head", role=role)
            self.assertEqual(response.status_code, status, role)

    def test_an_administrator_keeps_running_the_school(self):
        self.name_headmaster()
        client = self.signed_in(self.admin)
        for name in (
            "core:dashboard", "core:configuration", "core:student_create",
            "core:exeat_list", "core:group_sms", "core:admissions",
            "core:student_status_requests", "finance:fees_prices",
            "finance:fees_requests",
        ):
            with self.subTest(name):
                self.assertEqual(client.get(reverse(name)).status_code, 200)
        allowed = capabilities(fresh(self.admin))
        self.assertTrue(allowed["is_admin"])
        self.assertFalse(allowed["final_approvals"])
        self.assertFalse(allowed["exeats_approve"])

    def test_without_an_active_headmaster_administrators_decide(self):
        self.assertTrue(has_final_say(fresh(self.admin)))
        head = self.name_headmaster()
        self.assertFalse(has_final_say(fresh(self.admin)))
        User.objects.filter(pk=head.pk).update(is_active=False)
        self.assertTrue(has_final_say(fresh(self.admin)))
        # Switching the account off does not let them name the next one.
        self.assertFalse(can_manage_headmasters(fresh(self.admin)))


class BasicSchoolHeadmasterTests(RoleFlowFixture):
    levels = ("PRIMARY", "JHS")

    def test_a_primary_school_can_have_a_headmaster(self):
        self.assertIn((HEADMASTER, "Headmaster"), staff_role_choices())
        client = self.signed_in(self.staff("head", HEADMASTER))
        self.assertEqual(client.get(reverse("core:dashboard")).status_code, 200)
        page = client.get(reverse("core:configuration"))
        self.assertContains(page, "refunds, fee prices, transfers and results")


class ExeatDecisionTests(HeadmasterFixture):
    def setUp(self):
        super().setUp()
        self.tutor = self.staff("tutor", StaffRole.HOUSE_TUTOR, house=self.house)
        self.exeat = self.make_exeat(self.tutor)
        Exeat.objects.filter(pk=self.exeat.pk).update(
            exeat_type=Exeat.ExeatType.MEDICAL
        )
        self.exeat.refresh_from_db()

    def status(self, exeat=None):
        return Exeat.objects.get(pk=(exeat or self.exeat).pk).status

    def test_only_the_headmaster_decides_on_the_web_and_in_the_app(self):
        head = self.name_headmaster()
        client = self.signed_in(self.admin)
        for action in ("approve", "reject", "cancel"):
            client.post(
                reverse("core:exeat_action", args=[self.exeat.pk, action]),
                {"approval_remarks": "No"},
            )
            self.assertEqual(self.status(), Exeat.Status.PENDING, action)
        override = reverse("core:exeat_override", args=[self.exeat.pk])
        self.assertEqual(client.post(override, {"reason": "x"}).status_code, 403)
        for name, status in (
            ("exeat_approve", 403),
            ("exeat_reject", 403),
            ("exeat_override", 409),
        ):
            response = self.send(
                self.admin, "post", name, {"reason": "x"}, [self.exeat.pk]
            )
            self.assertEqual(response.status_code, status, (name, response.content))
        self.assertEqual(self.status(), Exeat.Status.PENDING)
        with self.assertRaisesMessage(ValueError, "not authorized"):
            approve_with_override(self.exeat, actor=fresh(self.admin), reason="x")

        waiting = get_approvable_pending_for_user
        self.assertEqual(waiting(fresh(self.admin)).count(), 0)
        self.assertEqual(waiting(head).get(), self.exeat)
        approve_with_override(self.exeat, actor=head, reason="Family emergency")
        self.assertEqual(self.status(), Exeat.Status.APPROVED)

    def test_an_administrator_is_not_offered_the_buttons(self):
        self.name_headmaster()
        client = self.signed_in(self.admin)
        detail = client.get(reverse("core:exeat_detail", args=[self.exeat.pk]))
        self.assertNotContains(detail, "AWAITING YOUR DECISION")
        home = client.get(reverse("core:dashboard"))
        self.assertNotContains(home, reverse("core:exeat_approvals"))
        self.assertNotContains(home, "exeat request to decide")

    def test_a_pass_an_administrator_approved_earlier_still_works(self):
        with patch("core.services.exeat_workflow.enqueue_exeat_event_sms"):
            approve_with_override(self.exeat, actor=self.admin, reason="Urgent")
        self.name_headmaster()
        approved = Exeat.objects.get(pk=self.exeat.pk)
        approved.approval_remarks = "Checked at the gate"
        approved.save()
        self.assertEqual(self.status(), Exeat.Status.APPROVED)

    def review(self, authorized_by):
        review = ExeatReview.objects.create(
            exeat=self.make_exeat(self.tutor),
            review_type=ExeatReview.ReviewType.EMERGENCY_OVERRIDE,
            reason="Emergency",
            authorized_by=authorized_by,
            due_at=timezone.now() + timedelta(hours=1),
        )
        ExeatReview.objects.filter(pk=review.pk).update(
            authorized_at=timezone.now() - timedelta(hours=25),
            due_at=timezone.now() - timedelta(hours=1),
        )
        return review

    def test_an_administrator_reviews_only_what_the_headmaster_authorised(self):
        head = self.name_headmaster()
        senior = self.staff("senior", StaffRole.SENIOR_HOUSEMASTER, senior=True)
        by_senior, by_head = self.review(senior), self.review(head)
        queue = reverse("core:exeat_review_queue")
        client = self.signed_in(self.admin)
        self.assertEqual(list(client.get(queue).context["pending_reviews"]), [by_head])
        items = self.send(self.admin, "get", "exeat_review_queue").json()["data"]["items"]
        self.assertEqual([item["id"] for item in items], [str(by_head.pk)])
        self.assertEqual(
            set(self.signed_in(head).get(queue).context["pending_reviews"]),
            {by_senior, by_head},
        )
        page = reverse("core:exeat_review_decision", args=[by_senior.pk])
        self.assertEqual(client.get(page).status_code, 403)

        notify_overdue_reviews()
        title = "Emergency exeat review overdue"
        self.assertEqual(self.titles(self.admin).count(title), 1)
        self.assertEqual(self.titles(head).count(title), 1)

        upheld = ExeatReview.Outcome.values[0]
        with self.assertRaisesMessage(ValueError, "Only the Headmaster"):
            decide_exeat_review(
                by_senior, reviewer=fresh(self.admin), outcome=upheld
            )
        with self.assertRaisesMessage(ValueError, "their own"):
            decide_exeat_review(by_head, reviewer=head, outcome=upheld)
        decide_exeat_review(by_head, reviewer=fresh(self.admin), outcome=upheld)
        decide_exeat_review(by_senior, reviewer=head, outcome=upheld)

    def test_the_review_alert_goes_to_whoever_can_act(self):
        head = self.name_headmaster()
        senior = self.staff("senior", StaffRole.SENIOR_HOUSEMASTER, senior=True)
        title = "Emergency exeat review required"
        approve_with_override(self.exeat, actor=senior, reason="Urgent")
        self.assertIn(title, self.titles(head))
        self.assertNotIn(title, self.titles(self.admin))


class BedDecisionTests(HeadmasterFixture):
    def fields(self):
        now = timezone.now()
        return {
            "dormitory": str(self.dormitory.pk),
            "starts_at": (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"),
            "ends_at": (now + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"),
            "additional_capacity": 2,
            "reason": "Visiting team",
        }

    def test_only_the_headmaster_approves_extra_beds(self):
        page = reverse("core:dormitory_capacity_exceptions")
        self.signed_in(self.admin).post(page, self.fields())
        early = DormitoryCapacityException.objects.get()
        head = self.name_headmaster()

        client = self.signed_in(self.admin)
        self.assertEqual(client.post(page, self.fields()).status_code, 403)
        response = self.send(
            self.admin, "post", "capacity_exceptions", self.fields()
        )
        self.assertEqual(response.status_code, 403)
        with self.assertRaises(ValidationError):
            DormitoryCapacityException(
                **{**self.fields(), "dormitory": self.dormitory},
                approved_by=fresh(self.admin),
            ).full_clean()
        # The one already approved stays valid.
        early.refresh_from_db()
        early.reason = "Visiting team, two nights"
        early.save()

        DormitoryCapacityException.objects.all().delete()
        self.signed_in(head).post(page, self.fields())
        self.assertEqual(DormitoryCapacityException.objects.get().approved_by, head)


class StudentDecisionTests(HeadmasterFixture):
    def request_exit(self):
        return open_status_request(
            self.day_student,
            kind=StudentStatusRequest.Kind.TRANSFER_OUT,
            reason=StudentStatusRequest.Reason.RELOCATION,
            effective_on=timezone.localdate(),
            destination_school="Another School",
            actor=self.other_admin,
        )

    def test_only_the_headmaster_finalises_a_transfer(self):
        head = self.name_headmaster()
        leaving = self.request_exit()
        self.assertIn("to finalise", " ".join(self.titles(head)))
        self.assertEqual(self.titles(self.admin), [])
        decide = reverse("core:student_status_request_decide", args=[leaving.pk])
        client = self.signed_in(self.admin)
        for action in ("finalise", "reject", "cancel"):
            response = client.post(decide, {"action": action, "note": "No"})
            self.assertEqual(response.status_code, 403, action)
        detail = reverse("core:student_status_request_detail", args=[leaving.pk])
        shown = client.get(detail)
        self.assertFalse(shown.context["can_finalise"])
        self.assertContains(shown, "The Headmaster will finalise or reject")
        self.signed_in(head).post(decide, {"action": "finalise"})
        self.day_student.refresh_from_db()
        self.assertEqual(
            self.day_student.status, Student.EnrollmentStatus.TRANSFERRED
        )

    def test_without_a_headmaster_an_administrator_still_finalises(self):
        leaving = self.request_exit()
        self.assertIn("to finalise", " ".join(self.titles(self.admin)))
        decide = reverse("core:student_status_request_decide", args=[leaving.pk])
        self.signed_in(self.admin).post(decide, {"action": "finalise"})
        self.day_student.refresh_from_db()
        self.assertTrue(self.day_student.has_left)

    def test_an_administrator_can_block_but_not_unblock(self):
        head = self.name_headmaster()
        page = reverse("core:student_contacts", args=[self.day_student.pk])
        client = self.signed_in(self.admin)
        client.post(
            page,
            {
                "action": "block_new",
                "full_name": "Kojo Stranger",
                "phone_number": "+233240009999",
                "reason": "Court order",
            },
        )
        blocked = StudentContact.objects.get(guardian__full_name="Kojo Stranger")
        self.assertTrue(blocked.is_blocked)
        shown = client.get(page)
        self.assertNotContains(shown, 'value="unblock"')
        self.assertContains(shown, "Only the Headmaster can remove this block.")
        self.assertContains(self.signed_in(head).get(page), 'value="unblock"')
        form = {"action": "unblock", "guardian": str(blocked.guardian_id)}
        response = client.post(page, form, follow=True)
        self.assertContains(response, "Only the Headmaster can remove a block.")
        blocked.refresh_from_db()
        self.assertTrue(blocked.is_blocked)
        self.signed_in(head).post(page, form)
        self.assertFalse(
            StudentContact.objects.filter(
                pk=blocked.pk, is_blocked=True
            ).exists()
        )


class FeeDecisionTests(HeadmasterFixture):
    def setUp(self):
        super().setUp()
        self.bursar = self.staff("bursar", StaffRole.BURSAR)
        self.active_term = AcademicTerm.objects.get(is_current=True)
        self.price = finance.save_price(
            FeePrice(term=self.active_term, amount=Decimal("100")),
            fee_name="Tuition",
            actor=self.admin,
        )

    def test_only_the_headmaster_sets_prices(self):
        head = self.name_headmaster()
        client = self.signed_in(self.admin)
        new = reverse("finance:fees_price_create")
        remove = reverse("finance:fees_price_delete", args=[self.price.pk])
        self.assertEqual(client.get(new).status_code, 403)
        self.assertEqual(client.post(new, {}).status_code, 403)
        self.assertEqual(client.post(remove).status_code, 403)
        self.assertNotContains(client.get(reverse("finance:fees_prices")), new)
        self.signed_in(head).post(remove)
        self.assertFalse(FeePrice.objects.exists())

    def test_only_the_headmaster_approves_a_refund(self):
        head = self.name_headmaster()
        request = FeeRequest.objects.bulk_create(
            [
                FeeRequest(
                    kind=FeeRequest.Kind.REFUND,
                    student=self.day_student,
                    amount=Decimal("5"),
                    reason="Overpaid",
                    refund_method="cash",
                    requested_by=self.bursar,
                    requested_by_name="Bursar",
                )
            ]
        )[0]
        decide = reverse("finance:fees_request_decide", args=[request.pk])
        client = self.signed_in(self.admin)
        for action in ("approve", "reject"):
            response = client.post(decide, {"action": action, "note": "No"})
            self.assertEqual(response.status_code, 403, action)
        listing = reverse("finance:fees_requests")
        self.assertNotContains(client.get(listing), 'value="approve"')
        home = client.get(reverse("core:dashboard"))
        self.assertNotContains(home, "fee request to approve")
        client = self.signed_in(head)
        self.assertContains(client.get(listing), 'value="approve"')
        self.assertContains(
            client.get(reverse("core:dashboard")), "fee request to approve"
        )
        client.post(decide, {"action": "reject", "note": "Not yet"})
        request.refresh_from_db()
        self.assertEqual(request.status, FeeRequest.Status.REJECTED)


class MessageDecisionTests(HeadmasterFixture):
    def campaign(self, created_by, **fields):
        return GroupSMSCampaign.objects.bulk_create(
            [
                GroupSMSCampaign(
                    scope=GroupSMSCampaign.Scope.ALL_BOARDERS,
                    message="Visiting day is on Sunday.",
                    created_by=created_by,
                    recipient_count=1,
                    **fields,
                )
            ]
        )[0]

    def test_only_the_headmaster_approves_group_messages(self):
        head = self.name_headmaster()
        waiting = self.campaign(self.other_admin)
        admin_user = fresh(self.admin)
        with self.assertRaises(PermissionDenied):
            decide_group_sms_campaign(
                campaign_id=waiting.pk, actor=admin_user, approve=True
            )
        page = reverse("core:group_sms")
        shown = self.signed_in(admin_user).get(page)
        self.assertFalse(shown.context["can_approve_campaigns"])
        self.assertNotContains(shown, 'value="approve"')
        self.assertContains(self.signed_in(head).get(page), 'value="approve"')
        response = self.send(
            self.admin, "post", "sms_campaign_decision", {"approve": True}, [waiting.pk]
        )
        self.assertEqual(response.status_code, 403)
        decide_group_sms_campaign(
            campaign_id=waiting.pk, actor=head, approve=False, decision_note="No"
        )

    def test_an_administrator_seconds_the_headmasters_own_message(self):
        head = self.name_headmaster()
        waiting = self.campaign(head)
        page = reverse("core:group_sms")
        self.assertNotContains(self.signed_in(head).get(page), 'value="approve"')
        self.assertContains(self.signed_in(self.admin).get(page), 'value="approve"')
        with self.assertRaises(ValidationError):
            decide_group_sms_campaign(
                campaign_id=waiting.pk, actor=head, approve=True
            )
        decide_group_sms_campaign(
            campaign_id=waiting.pk,
            actor=fresh(self.admin),
            approve=False,
            decision_note="Wrong date",
        )

    def test_emergency_messages(self):
        SMSConfiguration.objects.update_or_create(defaults={"enabled": True})
        cache.clear()
        page = reverse("core:group_sms")
        send = 'value="emergency_send"'
        self.assertContains(self.signed_in(self.admin).get(page), send)
        head = self.name_headmaster()
        admin_user = fresh(self.admin)
        self.assertContains(self.signed_in(head).get(page), send)
        client = self.signed_in(admin_user)
        self.assertNotContains(client.get(page), send)
        response = client.post(page, {"action": "emergency_send"}, follow=True)
        self.assertContains(response, "Nothing was sent.")
        with self.assertRaises(PermissionDenied):
            send_emergency_sms_campaign(
                actor=admin_user,
                scope=GroupSMSCampaign.Scope.ALL_BOARDERS,
                house=None,
                message="Storm",
                reason="Storm",
            )
        sent = {
            "status": GroupSMSCampaign.Status.EMERGENCY_SENT,
            "emergency_reason": "Storm",
        }
        by_domestic = self.campaign(
            self.staff("domestic", StaffRole.DOMESTIC_HEAD), **sent
        )
        by_head = self.campaign(head, **sent)
        page = self.signed_in(admin_user).get(reverse("core:group_sms"))
        self.assertEqual(list(page.context["pending_reviews"]), [by_head])
        upheld = GroupSMSCampaign.ReviewOutcome.UPHELD
        with self.assertRaises(PermissionDenied):
            decide_emergency_sms_review(
                campaign_id=by_domestic.pk, actor=admin_user, outcome=upheld
            )
        decide_emergency_sms_review(
            campaign_id=by_head.pk, actor=admin_user, outcome=upheld
        )
        decide_emergency_sms_review(
            campaign_id=by_domestic.pk, actor=head, outcome=upheld
        )


class ResultDecisionTests(MarkFixture):
    def test_only_the_headmaster_approves_results(self):
        self.submitted()
        self.book.refresh_from_db()
        self.assertTrue(can_approve(self.admin_user, self.book))
        head = create_staff("headmaster", role=HEADMASTER)
        admin_user = fresh(self.admin_user)
        self.assertFalse(can_approve(admin_user, self.book))
        self.assertEqual(
            waiting_for_approval(admin_user, self.year, ClassGroup.objects.all()), []
        )
        with self.assertRaises(PermissionDenied):
            approve_marks(self.book, admin_user)
        # Reading the marks is still part of running the system.
        client = self.client_class()
        client.force_login(admin_user)
        page = client.get(
            reverse(
                "core:subject_assessment", args=[self.science.pk, self.physics.pk]
            )
        )
        self.assertEqual(page.status_code, 200)
        self.assertFalse(page.context["can_approve_marks"])
        self.assertEqual(approve_marks(self.book, head).approval_state, "approved")


class HeadmasterAccountTests(HeadmasterFixture):
    """An administrator must not be able to take the role or the account over."""

    def account(self, user, **changes):
        return {
            "username": user.username,
            "first_name": "Efua",
            "last_name": "Head",
            "email": user.email,
            "phone_number": "+233240001111",
            "role": user.profile.role,
            "is_active": "on",
            **changes,
        }

    def save(self, actor, data, *args):
        name = "update" if args else "create"
        return self.signed_in(actor).post(
            reverse(f"core:configuration_entity_{name}", args=["staff", *args]), data
        )

    def role_of(self, user):
        return UserProfile.objects.get(user=user).role

    def test_an_administrator_names_the_first_headmaster_only(self):
        teacher = self.staff("teacher", StaffRole.TEACHER)
        second = self.staff("second", StaffRole.TEACHER)
        self.save(self.admin, self.account(teacher, role=HEADMASTER), teacher.pk)
        self.assertEqual(self.role_of(teacher), HEADMASTER)

        self.save(self.admin, self.account(second, role=HEADMASTER), second.pk)
        self.assertEqual(self.role_of(second), StaffRole.TEACHER)
        self.save(self.admin, self.account(self.admin, role=HEADMASTER), self.admin.pk)
        self.assertEqual(self.role_of(self.admin), ADMIN)
        new = self.account(second, username="third", role=HEADMASTER)
        self.save(self.admin, {**new, "password": "StrongPassw0rd!2026"})
        self.assertFalse(User.objects.filter(username="third").exists())

        self.save(fresh(teacher), self.account(second, role=HEADMASTER), second.pk)
        self.assertEqual(self.role_of(second), HEADMASTER)

    def test_an_administrator_cannot_touch_the_account_on_the_web(self):
        head = self.name_headmaster()
        before = User.objects.filter(pk=head.pk).values().get()
        client = self.signed_in(self.admin)
        for changes in (
            {"email": "me@school.test"},
            {"role": StaffRole.TEACHER},
            {"is_active": ""},
        ):
            self.save(self.admin, self.account(head, **changes), head.pk)
        client.post(reverse("core:configuration_entity_delete", args=["staff", head.pk]))
        client.post(reverse("core:send_staff_password_reset", args=[head.pk]))
        self.assertEqual(User.objects.filter(pk=head.pk).values().get(), before)
        self.assertEqual(self.role_of(head), HEADMASTER)
        self.assertEqual(mail.outbox, [])

        page = client.get(reverse("core:configuration"))
        self.assertContains(page, "Protected account")
        self.assertNotContains(
            page, reverse("core:send_staff_password_reset", args=[head.pk])
        )
        roles = dict(page.context["config_staff_form"].fields["role"].choices)
        self.assertNotIn(HEADMASTER, roles)

    def test_a_switched_off_headmaster_account_stays_protected(self):
        head = self.name_headmaster()
        User.objects.filter(pk=head.pk).update(is_active=False)
        self.save(self.admin, self.account(head, email="me@school.test"), head.pk)
        self.assertEqual(fresh(head).email, "head@school.test")

    def test_an_administrator_cannot_touch_the_account_in_the_app(self):
        head = self.name_headmaster()
        teacher = self.staff("teacher", StaffRole.TEACHER)
        User.objects.filter(pk=teacher.pk).update(is_staff=True)
        before = User.objects.filter(pk=head.pk).values().get()
        tries = [
            ("patch", {"email": "me@school.test"}, head),
            ("patch", {"password": "An0therPassw0rd!"}, head),
            ("patch", {"is_active": False}, head),
            ("patch", {"role": ADMIN}, head),
            ("delete", None, head),
            (
                "patch",
                {
                    "role": HEADMASTER,
                    "is_teacher": False,
                    "first_name": "Tutu",
                    "last_name": "Teacher",
                    "email": "tutu@school.test",
                    "phone_number": "+233240001111",
                },
                teacher,
            ),
        ]
        for method, data, target in tries:
            response = self.send(
                self.admin, method, "staff_account_detail", data, [target.pk]
            )
            self.assertEqual(response.status_code, 403, (method, data, response.content))
        response = self.send(
            self.admin,
            "post",
            "staff_accounts",
            {
                "username": "third", "first_name": "A", "last_name": "B",
                "email": "", "phone_number": "+233240001112",
                "role": HEADMASTER, "password": "StrongPassw0rd!2026",
            },
        )
        self.assertEqual(response.status_code, 403)
        after = User.objects.filter(pk=head.pk).values().get()
        before.pop("last_login"), after.pop("last_login")
        self.assertEqual(after, before)
        self.assertEqual(self.role_of(teacher), StaffRole.TEACHER)
        self.assertFalse(User.objects.filter(username="third").exists())

    def invite(self, actor):
        return self.send(
            actor, "post", "staff_invites",
            {"role": HEADMASTER, "first_name": "New", "last_name": "Head"},
        )

    def redeem(self, code, username):
        return self.client_class().post(
            reverse("core_api:redeem_invite"),
            data={
                "code": code, "username": username,
                "password": "StrongPassw0rd!2026",
                "first_name": "New", "last_name": "Head",
            },
            content_type="application/json",
        )

    def test_invitations(self):
        early = self.invite(self.admin).json()["data"]["code"]
        head = self.name_headmaster()
        self.assertEqual(self.invite(self.admin).status_code, 403)
        # Sent while the school had none, used after it had one.
        self.assertEqual(self.redeem(early, "sneaky").status_code, 403)
        self.assertFalse(User.objects.filter(username="sneaky").exists())
        code = self.invite(head).json()["data"]["code"]
        self.assertEqual(self.redeem(code, "acting").status_code, 201)
        self.assertEqual(self.role_of(User.objects.get(username="acting")), HEADMASTER)
        self.assertEqual(StaffInvite.objects.filter(accepted_at=None).count(), 1)

    def test_django_admin(self):
        head = self.name_headmaster()
        user = fresh(self.admin)
        user.user_permissions.set(
            Permission.objects.filter(content_type__model__in=("user", "userprofile"))
        )
        client = self.signed_in(user)
        pages = [
            reverse("admin:auth_user_change", args=[head.pk]),
            reverse("admin:auth_user_password_change", args=[head.pk]),
            reverse("admin:auth_user_delete", args=[head.pk]),
            reverse("admin:core_userprofile_change", args=[head.profile.pk]),
            reverse("admin:core_userprofile_delete", args=[head.profile.pk]),
        ]
        for page in pages:
            with self.subTest(page):
                client.post(page, {"email": "me@school.test", "post": "yes"})
        client.post(
            reverse("admin:auth_user_changelist"),
            {
                "action": "delete_selected",
                "_selected_action": [head.pk],
                "post": "yes",
            },
        )
        self.assertEqual(fresh(head).email, "head@school.test")
        self.assertEqual(self.role_of(head), HEADMASTER)

        profile = self.admin.profile
        profile.role = HEADMASTER
        request = self.client.request().wsgi_request
        request.user = user
        with self.assertRaises(PermissionDenied):
            admin.site._registry[UserProfile].save_model(request, profile, None, True)

    def test_an_administrator_cannot_take_over_a_superadmin_instead(self):
        owner = User.objects.create_superuser("owner", "owner@eden.test", "x")
        self.save(self.admin, self.account(owner, email="me@school.test"), owner.pk)
        self.signed_in(self.admin).post(
            reverse("core:send_staff_password_reset", args=[owner.pk])
        )
        response = self.send(
            self.admin, "patch", "staff_account_detail",
            {"email": "me@school.test"}, [owner.pk],
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(fresh(owner).email, "owner@eden.test")
        self.assertEqual(mail.outbox, [])

    def test_a_headmaster_manages_every_account(self):
        head = self.name_headmaster()
        other = self.name_headmaster("acting")
        self.save(head, self.account(other, role=StaffRole.TEACHER), other.pk)
        self.assertEqual(self.role_of(other), StaffRole.TEACHER)
        self.save(head, self.account(self.admin, is_active=""), self.admin.pk)
        self.assertFalse(fresh(self.admin).is_active)


@skipIf(settings.TENANCY_ENABLED, "The command needs a school name when tenancy is on.")
class HeadmasterCommandTests(TestCase):
    def test_eden_sys_can_name_a_headmaster(self):
        call_command(
            "create_school_user",
            "--username=head",
            "--role=headmaster",
            "--unusable-password",
            stdout=StringIO(),
        )
        self.assertEqual(User.objects.get(username="head").profile.role, HEADMASTER)


class HeadmasterMigrationTests(TestCase):
    def test_no_account_changes_and_it_can_be_undone(self):
        create_school()
        user = create_staff("admin")
        before = UserProfile.objects.filter(user=user).values().get()
        executor = MigrationExecutor(connection)
        with connection.schema_editor() as editor:
            for direction in ("unapply", "apply"):
                migration = executor.loader.get_migration("core", "0116_headmaster_role")
                state = executor.loader.project_state(
                    ("core", "0115_concern_reviews")
                )
                getattr(migration, direction)(state, editor)
        self.assertEqual(
            UserProfile.objects.filter(user=user).values().get(), before
        )

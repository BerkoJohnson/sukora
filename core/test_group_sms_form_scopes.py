"""Tests for sending to the guardians of one form, day and boarding.

A form is a real unit of assembly in this school: the morning notice for Form 3
is read by the whole class, not only by the boarders in it. The existing
recipient groups could not express that, so every Form 3 tutor had to pick each
house by hand and still missed the day students.

Approved 2026-11-05 with three deliberate constraints: "All active boarders" and
"Boarders in one house" keep their exact old meaning, a form is recognised by
the leading digit of the class name (the convention
``core.services.student_progression`` already relies on), and the opt-out
register is still applied to a form send.
"""

import re
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from core.forms import EmergencySMSForm, GroupSMSForm
from core.models import (
    ClassGroup,
    Dormitory,
    GroupSMSCampaign,
    Guardian,
    House,
    Programme,
    SMSConfiguration,
    StaffRole,
    Student,
    UserProfile,
)
from core.services.group_sms import (
    count_unreachable_for_form,
    create_group_sms_campaign,
    decide_group_sms_campaign,
    describe_recipient_group,
    get_group_sms_recipients,
    get_group_sms_recipients_with_holdbacks,
    send_emergency_sms_campaign,
)
from core.services.sms_optout import record_opt_out
from core.testing import create_active_calendar

User = get_user_model()

MESSAGE = "Report to the main hall at 7 am on Monday for the mock beginning."
REASON = "Storm closed the dormitory roof - the whole form has to be moved today."

DAY_FORM3_LIONS = "+233240000101"
BOARDER_FORM3_LIONS = "+233240000102"
BOARDER_FORM3_EAGLES = "+233240000103"
DAY_FORM1_LIONS = "+233240000104"
BOARDER_WITHOUT_CLASS = "+233240000105"


class _FormRosterFixture(TestCase):
    """Five students across two houses, two forms, and one unassigned boarder."""

    def setUp(self):
        cache.clear()
        patcher = patch("core.services.group_sms.enqueue_sms_delivery_task")
        self.queue_task = patcher.start()
        self.addCleanup(patcher.stop)
        create_active_calendar()
        self.programme = Programme.objects.create(name="General Arts", code="GA")
        self.lions = House.objects.create(name="Lions")
        self.eagles = House.objects.create(name="Eagles")
        self.block_a = Dormitory.objects.create(
            house=self.lions,
            name="Block A",
            gender=Dormitory.GenderBlock.MALE,
            capacity=20,
        )
        self.block_b = Dormitory.objects.create(
            house=self.eagles,
            name="Block B",
            gender=Dormitory.GenderBlock.MALE,
            capacity=20,
        )
        self.form3_a = ClassGroup.objects.create(name="3A1", programme=self.programme)
        self.form3_b = ClassGroup.objects.create(name="3B2", programme=self.programme)
        self.form1_a = ClassGroup.objects.create(name="1C1", programme=self.programme)

        self._student(
            "FS001",
            "Ama Day",
            Student.Gender.FEMALE,
            Student.ResidencyStatus.DAY,
            self.form3_a,
            self.lions,
            None,
            DAY_FORM3_LIONS,
        )
        self._student(
            "FS002",
            "Kofi Boarder",
            Student.Gender.MALE,
            Student.ResidencyStatus.BOARDING,
            self.form3_a,
            self.lions,
            self.block_a,
            BOARDER_FORM3_LIONS,
        )
        self._student(
            "FS003",
            "Yaw Eagles",
            Student.Gender.MALE,
            Student.ResidencyStatus.BOARDING,
            self.form3_b,
            self.eagles,
            self.block_b,
            BOARDER_FORM3_EAGLES,
        )
        self._student(
            "FS004",
            "Efua Junior",
            Student.Gender.FEMALE,
            Student.ResidencyStatus.DAY,
            self.form1_a,
            self.lions,
            None,
            DAY_FORM1_LIONS,
        )
        self.unassigned = self._student(
            "FS005",
            "Siya Unplaced",
            Student.Gender.MALE,
            Student.ResidencyStatus.BOARDING,
            None,
            self.lions,
            self.block_a,
            BOARDER_WITHOUT_CLASS,
        )
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})

    def _student(
        self,
        admission_no,
        full_name,
        gender,
        residency,
        class_group,
        house,
        dormitory,
        phone,
    ):
        guardian = Guardian.objects.create(
            full_name=f"Guardian of {full_name}",
            phone_number=phone[1:],
        )
        return Student.objects.create(
            admission_no=admission_no,
            index_number=f"I{admission_no}",
            full_name=full_name,
            gender=gender,
            programme=self.programme,
            class_group=class_group,
            house=house,
            dormitory=dormitory,
            residency=residency,
            guardian=guardian,
        )

    def _headmaster(self, username="fs-headmaster"):
        return User.objects.create_superuser(username=username, password="password123")

    def _senior_housemaster(self, username="fs-senior"):
        user = User.objects.create_user(username=username, password="password123")
        UserProfile.objects.update_or_create(
            user=user, defaults={"role": StaffRole.SENIOR_HOUSEMASTER}
        )
        return user

    def _domestic_head(self, username="fs-domestic"):
        user = User.objects.create_user(username=username, password="password123")
        UserProfile.objects.update_or_create(
            user=user, defaults={"role": StaffRole.DOMESTIC_HEAD}
        )
        return user


class FormScopeResolverTests(_FormRosterFixture):
    def test_a_form_reaches_day_and_boarding_guardians_alike(self):
        recipients = get_group_sms_recipients(GroupSMSCampaign.Scope.FORM, form="3")

        self.assertEqual(
            set(recipients),
            {DAY_FORM3_LIONS, BOARDER_FORM3_LIONS, BOARDER_FORM3_EAGLES},
        )

    def test_a_form_in_a_house_reaches_only_that_intersection(self):
        recipients = get_group_sms_recipients(
            GroupSMSCampaign.Scope.FORM_IN_HOUSE,
            house=self.lions,
            form="3",
        )

        self.assertEqual(set(recipients), {DAY_FORM3_LIONS, BOARDER_FORM3_LIONS})

    def test_all_students_reaches_every_guardian(self):
        recipients = get_group_sms_recipients(GroupSMSCampaign.Scope.ALL_STUDENTS)

        self.assertEqual(
            set(recipients),
            {
                DAY_FORM3_LIONS, BOARDER_FORM3_LIONS, BOARDER_FORM3_EAGLES,
                DAY_FORM1_LIONS, BOARDER_WITHOUT_CLASS,
            },
        )
        self.assertEqual(
            describe_recipient_group(GroupSMSCampaign.Scope.ALL_STUDENTS),
            "All students",
        )

    def test_the_boarder_groups_keep_excluding_day_students(self):
        all_boarders = get_group_sms_recipients(GroupSMSCampaign.Scope.ALL_BOARDERS)
        lions_boarders = get_group_sms_recipients(
            GroupSMSCampaign.Scope.HOUSE, house=self.lions
        )

        self.assertEqual(
            set(all_boarders),
            {BOARDER_FORM3_LIONS, BOARDER_FORM3_EAGLES, BOARDER_WITHOUT_CLASS},
        )
        self.assertEqual(
            set(lions_boarders), {BOARDER_FORM3_LIONS, BOARDER_WITHOUT_CLASS}
        )

    def test_a_student_with_no_class_group_is_not_reached_by_a_form_send(self):
        recipients = get_group_sms_recipients(GroupSMSCampaign.Scope.FORM, form="3")

        self.assertNotIn(BOARDER_WITHOUT_CLASS, recipients)

    def test_a_form_group_needs_a_form(self):
        for scope in (
            GroupSMSCampaign.Scope.FORM,
            GroupSMSCampaign.Scope.FORM_IN_HOUSE,
        ):
            with self.subTest(scope=scope):
                with self.assertRaisesMessage(ValidationError, "Choose a class year"):
                    get_group_sms_recipients_with_holdbacks(scope, house=self.lions)

    def test_a_form_in_a_house_needs_a_house(self):
        with self.assertRaisesMessage(ValidationError, "Choose a house"):
            get_group_sms_recipients_with_holdbacks(
                GroupSMSCampaign.Scope.FORM_IN_HOUSE, form="3"
            )

    def test_a_form_with_no_guardians_is_refused_instead_of_sending_nothing(self):
        with self.assertRaisesMessage(ValidationError, "no valid guardian phone numbers"):
            get_group_sms_recipients(GroupSMSCampaign.Scope.FORM, form="2")

    def test_the_boarder_groups_ignore_the_form(self):
        recipients = get_group_sms_recipients(
            GroupSMSCampaign.Scope.ALL_BOARDERS, form="3"
        )

        self.assertNotIn(DAY_FORM3_LIONS, recipients)

    def test_an_opted_out_guardian_is_left_out_of_a_form_send(self):
        record_opt_out(
            phone_number=BOARDER_FORM3_LIONS,
            reason="Guardian asked to stop all SMS.",
            actor=self._headmaster("fs-registrar"),
        )

        recipients, withheld = get_group_sms_recipients_with_holdbacks(
            GroupSMSCampaign.Scope.FORM, form="3"
        )

        self.assertEqual(set(recipients), {DAY_FORM3_LIONS, BOARDER_FORM3_EAGLES})
        self.assertEqual(withheld, {BOARDER_FORM3_LIONS})


class FormScopeCampaignTests(_FormRosterFixture):
    def test_duplicate_campaign_submission_returns_the_existing_campaign(self):
        creator = self._headmaster("form-idempotency-creator")
        kwargs = {
            "actor": creator,
            "scope": GroupSMSCampaign.Scope.FORM,
            "house": None,
            "message": MESSAGE,
            "form": "3",
        }

        first = create_group_sms_campaign(**kwargs)
        duplicate = create_group_sms_campaign(**kwargs)

        self.assertEqual(duplicate.pk, first.pk)
        self.assertEqual(GroupSMSCampaign.objects.count(), 1)

    def test_approving_a_form_campaign_reaches_the_form_it_was_submitted_for(self):
        creator = self._headmaster("form-approver-creator")
        approver = self._headmaster("form-approver-second")
        campaign = create_group_sms_campaign(
            actor=creator,
            scope=GroupSMSCampaign.Scope.FORM,
            house=None,
            message=MESSAGE,
            form="3",
        )

        with self.captureOnCommitCallbacks(execute=True):
            decide_group_sms_campaign(
                campaign_id=campaign.pk,
                actor=approver,
                approve=True,
            )

        approved = GroupSMSCampaign.objects.get(pk=campaign.pk)
        self.assertEqual(approved.status, GroupSMSCampaign.Status.APPROVED)
        self.assertEqual(
            set(approved.deliveries.values_list("phone_number", flat=True)),
            {DAY_FORM3_LIONS, BOARDER_FORM3_LIONS, BOARDER_FORM3_EAGLES},
        )

    def test_the_preview_reports_students_no_form_send_can_reach(self):
        self.assertEqual(count_unreachable_for_form(), 1)
        self.assertEqual(count_unreachable_for_form(house=self.eagles), 0)

    def test_an_ordinary_form_campaign_remembers_its_form(self):
        campaign = create_group_sms_campaign(
            actor=self._headmaster(),
            scope=GroupSMSCampaign.Scope.FORM_IN_HOUSE,
            house=self.lions,
            message=MESSAGE,
            form="3",
        )

        self.assertEqual(campaign.form, "3")
        self.assertEqual(campaign.scope, GroupSMSCampaign.Scope.FORM_IN_HOUSE)
        self.assertEqual(campaign.recipient_count, 2)

    def test_an_emergency_form_broadcast_remembers_its_form(self):
        with self.captureOnCommitCallbacks(execute=True):
            campaign = send_emergency_sms_campaign(
                actor=self._domestic_head(),
                scope=GroupSMSCampaign.Scope.FORM,
                house=None,
                message=MESSAGE,
                reason=REASON,
                form="3",
            )

        self.assertEqual(campaign.form, "3")
        self.assertEqual(campaign.recipient_count, 3)


class GroupScopeFieldMatrixTests(_FormRosterFixture):
    """One recipient group picks exactly the extra fields it can use."""

    def _bound(self, scope, **overrides):
        data = {
            "scope": scope,
            "house": "",
            "form": "",
            "message": MESSAGE,
        }
        data.update(overrides)
        return GroupSMSForm(data)

    def test_the_form_options_come_from_the_classes_that_exist(self):
        choices = list(GroupSMSForm().fields["form"].choices)

        self.assertEqual(
            choices,
            [("", "Choose a class year"), ("1", "SHS 1"), ("3", "SHS 3")],
        )

    def test_a_class_name_without_a_leading_digit_offers_no_form(self):
        ClassGroup.objects.create(name="Nursery", programme=self.programme)

        self.assertEqual(
            [value for value, _label in GroupSMSForm().fields["form"].choices],
            ["", "1", "3"],
        )

    def test_a_form_group_cannot_be_chosen_without_a_form(self):
        bound = self._bound(GroupSMSCampaign.Scope.FORM)

        self.assertFalse(bound.is_valid())
        self.assertIn("form", bound.errors)

    def test_a_form_in_a_house_needs_the_form_and_the_house(self):
        bound = self._bound(GroupSMSCampaign.Scope.FORM_IN_HOUSE)

        self.assertFalse(bound.is_valid())
        self.assertIn("form", bound.errors)
        self.assertIn("house", bound.errors)

    def test_the_boarder_groups_clear_a_form_left_behind_by_the_previous_choice(self):
        for scope, extra in (
            (GroupSMSCampaign.Scope.ALL_BOARDERS, {}),
            (GroupSMSCampaign.Scope.HOUSE, {"house": self.lions.pk}),
        ):
            with self.subTest(scope=scope):
                bound = self._bound(scope, form="3", **extra)

                self.assertTrue(bound.is_valid(), bound.errors)
                self.assertEqual(bound.cleaned_data["form"], "")

    def test_the_boarder_groups_still_ignore_a_form_they_were_handed(self):
        bound = self._bound(GroupSMSCampaign.Scope.ALL_BOARDERS, form="3")

        self.assertTrue(bound.is_valid(), bound.errors)
        self.assertIsNone(bound.cleaned_data["house"])

    def test_a_form_scope_drops_a_house_it_was_handed(self):
        bound = self._bound(
            GroupSMSCampaign.Scope.FORM, form="3", house=self.eagles.pk
        )

        self.assertTrue(bound.is_valid(), bound.errors)
        self.assertIsNone(bound.cleaned_data["house"])

    def test_the_emergency_lane_validates_the_same_groups(self):
        emergency = EmergencySMSForm(
            {
                "emergency-scope": GroupSMSCampaign.Scope.FORM,
                "emergency-house": "",
                "emergency-form": "",
                "emergency-message": MESSAGE,
                "emergency-reason": REASON,
            },
            prefix="emergency",
        )

        self.assertFalse(emergency.is_valid())
        self.assertIn("form", emergency.errors)


class GuardianSmsPageTests(_FormRosterFixture):
    """The compose page shows only the controls the chosen group can use."""

    DISABLED = ' disabled="disabled"'

    def _login(self, username):
        self.client.force_login(self._headmaster(username))
        return reverse("core:group_sms")

    def _preview(self, username, **overrides):
        data = {
            "scope": GroupSMSCampaign.Scope.ALL_BOARDERS,
            "house": "",
            "form": "",
            "message": MESSAGE,
            "action": "preview",
        }
        data.update(overrides)
        return self.client.post(self._login(username), data)

    def _select_tag(self, response, name):
        match = re.search(
            rf'<select[^>]*name="{name}"[^>]*>', response.content.decode()
        )
        self.assertIsNotNone(match, f'<select name="{name}"> was not rendered')
        return match.group(0)

    def test_the_default_group_disables_both_extra_selects_on_both_lanes(self):
        response = self.client.get(self._login("page-default-group"))

        for name in ("house", "form", "emergency-house", "emergency-form"):
            with self.subTest(field=name):
                self.assertIn(self.DISABLED, self._select_tag(response, name))

    def test_choosing_a_form_enables_its_own_select_and_leaves_the_house_disabled(self):
        response = self._preview(
            "page-form-group",
            scope=GroupSMSCampaign.Scope.FORM,
            form="3",
        )

        self.assertNotIn(self.DISABLED, self._select_tag(response, "form"))
        self.assertIn(self.DISABLED, self._select_tag(response, "house"))

    def test_choosing_a_house_enables_its_own_select_and_leaves_the_form_disabled(self):
        response = self._preview(
            "page-house-group",
            scope=GroupSMSCampaign.Scope.HOUSE,
            house=self.lions.pk,
        )

        self.assertIn(self.DISABLED, self._select_tag(response, "form"))
        self.assertNotIn(self.DISABLED, self._select_tag(response, "house"))

    def test_the_broadcast_lane_disables_the_same_extras_for_the_same_group(self):
        response = self.client.post(
            self._login("page-emergency-extras"),
            {
                "action": "emergency_send",
                "emergency-scope": GroupSMSCampaign.Scope.FORM_IN_HOUSE,
                "emergency-house": "",
                "emergency-form": "",
                "emergency-message": MESSAGE,
                "emergency-reason": REASON,
            },
        )

        self.assertNotIn(self.DISABLED, self._select_tag(response, "emergency-form"))
        self.assertNotIn(self.DISABLED, self._select_tag(response, "emergency-house"))

    def test_the_preview_names_the_group_and_who_it_cannot_reach(self):
        response = self._preview(
            "page-preview-wording",
            scope=GroupSMSCampaign.Scope.FORM,
            form="3",
        )

        self.assertContains(response, "SHS 3 (all houses)")
        self.assertContains(response, "1 active student has no class year")

    def test_a_boarder_preview_says_nothing_about_the_class_register(self):
        response = self._preview("page-boarder-preview")

        self.assertContains(response, "All boarders")
        self.assertNotContains(response, "no class year")

    def test_the_two_lanes_are_tabs_and_the_campaign_one_opens_first(self):
        response = self.client.get(self._login("page-tabs-default"))

        self.assertContains(response, 'role="tablist"', html=False)
        self.assertContains(response, "New campaign")
        self.assertContains(response, "Emergency broadcast")
        self.assertContains(response, "smsLane: 'campaign'", html=False)

    def test_guardian_communication_header_has_dark_mode_colors(self):
        response = self.client.get(self._login("page-dark-header"))

        self.assertContains(response, "dark:from-slate-900")
        self.assertContains(response, "dark:text-slate-50")
        self.assertContains(response, "dark:text-sky-300")
        self.assertContains(response, "dark:bg-sky-900")

    def test_a_broadcast_that_failed_validation_reopens_its_own_tab(self):
        response = self.client.post(
            self._login("page-tabs-emergency"),
            {
                "action": "emergency_send",
                "emergency-scope": GroupSMSCampaign.Scope.ALL_BOARDERS,
                "emergency-message": MESSAGE,
                "emergency-reason": "",
            },
        )

        self.assertContains(response, "smsLane: 'emergency'", html=False)

    def test_a_review_row_shows_which_form_the_broadcast_reached(self):
        with self.captureOnCommitCallbacks(execute=True):
            send_emergency_sms_campaign(
                actor=self._domestic_head("page-row-sender"),
                scope=GroupSMSCampaign.Scope.FORM,
                house=None,
                message=MESSAGE,
                reason=REASON,
                form="3",
            )

        response = self.client.get(self._login("page-row-reviewer"))

        self.assertContains(response, "Awaiting 24-hour review")
        self.assertContains(response, "SHS 3")

"""Who may invite staff, which codes work, and what a code can give (D38)."""

import re
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from core.models import AuditEvent, Campus, HouseMaster, StaffInvite, StaffRole
from core.permissions import get_campus_scope
from core.services.staff_invites import InviteDetails, create_invite, invite_role_choices
from core.test_headmaster_role import HeadmasterFixture

User = get_user_model()
PAGE = "core:staff_invites"
JOIN = "core:staff_join"
PASSWORD = "FreshPassw0rd!2026"
CODE = re.compile(r"EDEN-[A-Z2-9]{4}-[A-Z2-9]{4}")
INVALID = "That invite code is invalid, expired, or already used."


class InviteFixture(HeadmasterFixture):
    def invite(self, actor=None, **details):
        details.setdefault("role", StaffRole.TEACHER)
        return create_invite(
            InviteDetails(**details),
            actor=actor or self.admin,
            join_url="https://eden.example.com/join/",
        )

    def join(self, code, username="esi", client=None, **changes):
        return (client or self.client_class()).post(
            reverse(JOIN),
            {
                "step": "account", "code": code, "username": username,
                "first_name": "Esi", "last_name": "Mensah",
                "password": PASSWORD, "confirm_password": PASSWORD, **changes,
            },
        )

    def assert_stopped(self, code):
        """Neither the website nor the app accepts the code, and nobody is made."""
        people = User.objects.count()
        look = self.client_class().post(reverse(JOIN), {"code": code})
        self.assertContains(look, INVALID, status_code=400)
        self.assertContains(self.join(code, "blocked"), INVALID, status_code=400)
        for name in ("validate_invite", "redeem_invite"):
            response = self.client_class().post(
                reverse(f"core_api:{name}"),
                {"code": code, "username": "blocked", "password": PASSWORD},
                content_type="application/json",
            )
            self.assertEqual(response.status_code, 404, name)
        self.assertEqual(User.objects.count(), people)


class InvitePageTests(InviteFixture):
    def test_only_the_headmaster_and_administrators_invite(self):
        invite, _ = self.invite()
        addresses = [
            ("get", reverse(PAGE)),
            ("post", reverse(PAGE)),
            ("get", reverse("core:staff_invites_upload")),
            ("get", reverse("core:staff_invites_template")),
            ("post", reverse("core:staff_invite_cancel", args=[invite.pk])),
            ("post", reverse("core:staff_invite_send_again", args=[invite.pk])),
        ]
        for role in (
            StaffRole.DOMESTIC_HEAD, StaffRole.ACADEMIC_HEAD, StaffRole.TEACHER,
            StaffRole.BURSAR,
        ):
            client = self.signed_in(self.staff(role.lower(), role))
            for method, address in addresses:
                response = getattr(client, method)(address)
                self.assertNotEqual(response.status_code, 200, (role, address))
        invite.refresh_from_db()
        self.assertIsNone(invite.revoked_at)
        self.assertEqual(StaffInvite.objects.count(), 1)
        for user in (self.admin, self.name_headmaster()):
            self.assertEqual(self.signed_in(user).get(reverse(PAGE)).status_code, 200)
        hub = self.signed_in(self.admin).get(reverse("core:configuration"))
        self.assertContains(hub, reverse(PAGE))

    def test_a_shown_code_appears_once_and_is_not_saved(self):
        client = self.signed_in(self.admin)
        response = client.post(
            reverse(PAGE),
            {"role": "TEACHER", "first_name": "Esi", "send_by": "code"},
        )
        code = CODE.search(response.content.decode()).group()
        self.assertIn("no-store", response["Cache-Control"])
        self.assertNotContains(client.get(reverse(PAGE)), code)
        invite = StaffInvite.objects.get()
        self.assertNotIn(code, str(vars(invite)))
        event = AuditEvent.objects.get(action="staff_invite_created")
        self.assertEqual(event.summary, "Invited Esi as Teacher")
        self.assertNotIn(code[:9], str(vars(event)))

    def test_roles_that_are_never_invited(self):
        offered = dict(invite_role_choices())
        client = self.signed_in(self.name_headmaster())
        for role in (StaffRole.HEADMASTER, StaffRole.ADMIN, StaffRole.UNASSIGNED):
            self.assertNotIn(role, offered)
            client.post(reverse(PAGE), {"role": role, "send_by": "code"})
            response = self.send(
                self.admin, "post", "staff_invites", {"role": role}
            )
            self.assertEqual(response.status_code, 400)
            self.assertIn("role", response.json()["error"]["fields"])
        self.assertFalse(StaffInvite.objects.exists())

    def test_house_staff_need_a_house_and_a_phone_number(self):
        client = self.signed_in(self.admin)
        response = client.post(
            reverse(PAGE), {"role": "HOUSEMASTER", "send_by": "code"}
        )
        self.assertContains(response, "Choose a house for a Housemaster")
        self.assertContains(response, "A phone number is required for house staff.")
        response = client.post(
            reverse(PAGE),
            {"role": "SENIOR_HOUSEMASTER", "phone_number": "02441", "send_by": "code"},
        )
        self.assertContains(response, "Enter a full phone number")
        self.assertFalse(StaffInvite.objects.exists())

    def test_there_is_only_one_senior_housemaster(self):
        details = {"role": StaffRole.SENIOR_HOUSEMASTER, "phone_number": "0244123456"}
        _, code = self.invite(**details)
        with self.assertRaises(ValidationError):
            self.invite(**details)
        HouseMaster.objects.create(
            full_name="First", staff_id="S1", phone_number="+233244000000",
            is_senior_housemaster=True,
        )
        response = self.join(code)
        self.assertContains(response, "already has a Senior Housemaster")
        self.assertFalse(User.objects.filter(username="esi").exists())

    def test_cancelling_stops_the_code_and_is_recorded(self):
        invite, code = self.invite(first_name="Esi")
        client = self.signed_in(self.admin)
        client.post(reverse("core:staff_invite_cancel", args=[invite.pk]))
        self.assert_stopped(code)
        event = AuditEvent.objects.get(action="staff_invite_cancelled")
        self.assertEqual(event.summary, "Cancelled the invitation for Esi as Teacher")
        # Cancelling twice records nothing new, from the app either.
        self.send(self.admin, "delete", "revoke_invite", args=[invite.pk])
        self.assertEqual(
            AuditEvent.objects.filter(action="staff_invite_cancelled").count(), 1
        )

    def test_a_used_invitation_cannot_be_cancelled(self):
        invite, code = self.invite()
        self.join(code)
        client = self.signed_in(self.admin)
        client.post(reverse("core:staff_invite_cancel", args=[invite.pk]))
        invite.refresh_from_db()
        self.assertIsNone(invite.revoked_at)

    def test_the_list_shows_the_same_status_on_the_page_and_in_the_app(self):
        self.invite(first_name="Openperson")
        used, code = self.invite(first_name="Usedperson")
        self.join(code)
        old, _ = self.invite(first_name="Oldperson")
        StaffInvite.objects.filter(pk=old.pk).update(expires_at=timezone.now())
        self.invite(first_name="Stoppedperson", actor=self.other_admin)
        User.objects.filter(pk=self.other_admin.pk).update(is_active=False)
        client = self.signed_in(self.admin)
        for status, name in (
            ("open", "Openperson"), ("accepted", "Usedperson"),
            ("expired", "Oldperson"), ("revoked", "Stoppedperson"),
        ):
            page = client.get(reverse(PAGE), {"status": status})
            self.assertEqual(
                [invite.first_name for invite in page.context["invites"]], [name]
            )
            self.assertContains(page, name)
            app = self.api(self.admin).get(
                reverse("core_api:staff_invites"), {"status": status}
            )
            self.assertEqual(
                [(row["first_name"], row["status"]) for row in app.json()["data"]],
                [(name, status)],
            )
        self.assertEqual(len(client.get(reverse(PAGE)).context["invites"]), 4)


class StoppedCodeTests(InviteFixture):
    def test_wrong_used_and_expired_codes_get_the_same_answer(self):
        self.assert_stopped("EDEN-AAAA-BBBB")
        self.assert_stopped("")
        _, code = self.invite()
        self.assertEqual(self.join(code).status_code, 302)
        self.assert_stopped(code)
        invite, code = self.invite()
        StaffInvite.objects.filter(pk=invite.pk).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        self.assert_stopped(code)

    def test_a_code_stops_when_its_sender_may_no_longer_invite(self):
        _, code = self.invite(actor=self.other_admin)
        self.other_admin.profile.role = StaffRole.TEACHER
        self.other_admin.profile.save()
        self.assert_stopped(code)
        self.other_admin.profile.role = StaffRole.ADMIN
        self.other_admin.profile.save()
        User.objects.filter(pk=self.other_admin.pk).update(is_active=False)
        self.assert_stopped(code)
        User.objects.filter(pk=self.other_admin.pk).update(is_active=True)
        self.assertEqual(self.join(code).status_code, 302)

    def test_old_codes_for_protected_roles_have_stopped(self):
        for role in (StaffRole.HEADMASTER, StaffRole.ADMIN):
            _, code = StaffInvite.issue(role=role, created_by=self.name_headmaster(role))
            self.assert_stopped(code)

    def test_a_code_stops_when_the_school_no_longer_uses_the_role(self):
        _, code = self.invite(role=StaffRole.GATE_OFFICER)
        self.set_levels("PRIMARY")
        self.assert_stopped(code)

    def test_joining_is_closed_while_the_subscription_is_read_only(self):
        _, code = self.invite()
        with patch(
            "core.staff_invite_views.is_subscription_read_only", return_value=True
        ), patch("core.api.views.auth.is_subscription_read_only", return_value=True):
            page = self.client_class().get(reverse(JOIN))
            self.assertContains(page, "Joining is closed", status_code=403)
            self.assertEqual(self.join(code).status_code, 403)
            for name in ("validate_invite", "redeem_invite"):
                response = self.client_class().post(
                    reverse(f"core_api:{name}"),
                    {"code": code, "username": "esi", "password": PASSWORD},
                    content_type="application/json",
                )
                self.assertEqual(response.status_code, 403, name)
        self.assertFalse(User.objects.filter(username="esi").exists())
        self.assertEqual(self.join(code).status_code, 302)

    def test_guessing_is_stopped_after_thirty_tries(self):
        _, code = self.invite()
        client = self.client_class()
        for _ in range(30):
            wrong = client.post(reverse(JOIN), {"code": "EDEN-AAAA-BBBB"})
            self.assertEqual(wrong.status_code, 400)
        response = client.post(reverse(JOIN), {"code": code})
        self.assertContains(response, "Too many tries", status_code=429)


class JoinTests(InviteFixture):
    def test_a_code_opens_the_form_then_the_new_account(self):
        login_page = self.client_class().get(reverse("core:login"))
        self.assertContains(login_page, reverse(JOIN))
        _, code = self.invite(
            role=StaffRole.TEACHER, first_name="Esi", email="esi@school.test",
            phone_number="0244123456",
        )
        client = self.client_class()
        # Spaces and small letters are what people type.
        look = client.post(reverse(JOIN), {"code": f" {code.lower()} "})
        self.assertContains(look, "You are joining as <strong>Teacher</strong>")
        self.assertContains(look, 'value="Esi"')
        response = self.join(code, client=client)
        self.assertRedirects(
            response, reverse("core:dashboard"), fetch_redirect_response=False
        )
        user = User.objects.get(username="esi")
        self.assertEqual(int(client.session["_auth_user_id"]), user.pk)
        self.assertTrue(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertEqual(user.email, "esi@school.test")
        self.assertEqual(user.profile.phone_number, "+233244123456")
        self.assertEqual(user.profile.role, StaffRole.TEACHER)
        self.assertTrue(user.profile.is_teacher)
        self.assertEqual(client.get(reverse(PAGE)).status_code, 302)

    def test_house_staff_get_their_house_and_its_dormitories_only(self):
        _, code = self.invite(
            role=StaffRole.HOUSEMASTER, house=self.house, phone_number="0244123456",
            staff_id="STF-9",
        )
        self.join(
            code, role="ADMIN", house=str(self.other_house.pk), is_superuser="on"
        )
        user = User.objects.get(username="esi")
        self.assertEqual(user.profile.role, StaffRole.HOUSEMASTER)
        self.assertEqual(user.housemaster.house, self.house)
        self.assertEqual(user.housemaster.staff_id, "STF-9")
        self.assertEqual(
            list(user.profile.roll_call_dormitories.all()), [self.dormitory]
        )
        self.assertFalse(user.is_superuser)

    def test_mistakes_are_explained_and_the_code_still_works(self):
        _, code = self.invite()
        for changes, message in (
            ({"username": self.admin.username.upper()}, "That username is already taken."),
            ({"username": "two words"}, "Enter a valid username"),
            ({"confirm_password": "other"}, "The two passwords are not the same."),
            ({"password": "12345678", "confirm_password": "12345678"}, "too common"),
        ):
            response = self.join(code, **changes)
            self.assertContains(response, message)
            self.assertNotContains(response, PASSWORD)
        self.assertEqual(self.join(code).status_code, 302)

    def test_the_staff_limit_is_respected(self):
        invite, code = self.invite()
        with patch(
            "django.contrib.auth.models.User.save",
            side_effect=ValidationError("The tenant staff limit of 3 has been reached."),
        ):
            response = self.join(code)
        self.assertContains(response, "This school has reached its staff limit.")
        invite.refresh_from_db()
        self.assertIsNone(invite.accepted_at)

    def test_someone_signed_in_is_sent_home(self):
        response = self.signed_in(self.admin).get(reverse(JOIN))
        self.assertRedirects(response, reverse("core:dashboard"))


class CampusInviteTests(InviteFixture):
    def setUp(self):
        super().setUp()
        self.campus = Campus.objects.create(name="North", code="N")
        self.house.campus = self.campus
        self.house.save()

    def test_the_sender_must_choose_a_campus(self):
        client = self.signed_in(self.admin)
        fields = {"role": "TEACHER", "send_by": "code"}
        response = client.post(reverse(PAGE), fields)
        self.assertContains(response, "Choose a campus, or choose All campuses.")
        response = self.send(self.admin, "post", "staff_invites", {"role": "TEACHER"})
        self.assertIn("campus_id", response.json()["error"]["fields"])
        self.assertFalse(StaffInvite.objects.exists())

        client.post(reverse(PAGE), {**fields, "campus": str(self.campus.pk)})
        self.assertEqual(StaffInvite.objects.get().campus, self.campus)
        response = self.send(
            self.admin, "post", "staff_invites",
            {"role": "TEACHER", "all_campuses": True},
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()["data"]["all_campuses"])

    def test_the_new_account_gets_that_campus(self):
        _, code = self.invite(campus=self.campus)
        self.join(code)
        user = User.objects.get(username="esi")
        self.assertEqual(get_campus_scope(user), self.campus)
        _, code = self.invite(
            role=StaffRole.HOUSE_TUTOR, house=self.house, phone_number="0244123456"
        )
        self.join(code, "tutor")
        self.assertEqual(
            User.objects.get(username="tutor").profile.campus, self.campus
        )

    def test_a_code_never_opens_every_campus_by_accident(self):
        # Made before campuses had to be chosen.
        _, early = StaffInvite.issue(role=StaffRole.TEACHER, created_by=self.admin)
        self.assert_stopped(early)
        _, code = self.invite(campus=self.campus)
        self.campus.is_active = False
        self.campus.save()
        self.assert_stopped(code)
        Campus.objects.create(name="South", code="S")
        self.campus.delete()
        self.assert_stopped(code)

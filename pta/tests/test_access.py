"""Who can open what: PTA officers, school staff and everybody else."""

from uuid import uuid4

from django.contrib.messages import get_messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, RequestFactory
from django.urls import NoReverseMatch, reverse

from core import urls as core_urls
from core.api.tests.factories import PASSWORD, create_staff, login
from core.models import AuditEvent, StaffRole
from core.services.headmaster import (
    PTA_ACCOUNT_MESSAGE,
    can_change_account,
    require_account_change,
)
from finance import urls as finance_urls
from pta import urls as pta_urls
from pta.middleware import OPEN_ROUTES
from pta.models import PtaEvent, PtaOfficer, PtaReceipt, PtaSharedSummary
from pta.services import approvals, officers, reports
from pta.services.reports import default_period

from . import Kind, Position, PtaTestCase

STAFF_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.BURSAR,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.TEACHER,
)


class SchoolPagesTests(PtaTestCase):
    def school_addresses(self):
        """Every school page, with made-up record numbers where one is needed."""
        for namespace, module in (("core", core_urls), ("finance", finance_urls)):
            for pattern in module.urlpatterns:
                name = getattr(pattern, "name", None)
                if not name or name in OPEN_ROUTES:
                    continue
                converters = pattern.pattern.converters
                values = {
                    key: {"uuid": uuid4(), "int": 1}.get(
                        converter.__class__.__name__.lower().replace("converter", ""),
                        "x",
                    )
                    for key, converter in converters.items()
                }
                try:
                    yield name, reverse(f"{namespace}:{name}", kwargs=values)
                except NoReverseMatch:
                    self.fail(f"No address could be built for {name}.")

    def test_no_pta_officer_can_open_any_school_page(self):
        home = reverse("pta:pta_home")
        addresses = list(self.school_addresses())
        self.assertGreater(len(addresses), 100)
        for officer in (self.chairman, self.treasurer, self.secretary):
            self.sign_in(officer)
            for name, url in addresses:
                for method in ("get", "post"):
                    with self.subTest(officer=officer.position, page=name, way=method):
                        response = getattr(self.client, method)(url)
                        self.assertRedirects(
                            response, home, fetch_redirect_response=False
                        )

    def test_a_past_officer_who_is_still_signed_in_sees_nothing(self):
        self.sign_in(self.treasurer)
        officers.end_officer(self.treasurer, chairman=self.chairman)
        for name in ("pta:pta_home", "core:student_registry"):
            response = self.client.get(reverse(name))
            self.assertRedirects(
                response,
                f"{reverse('core:login')}?next={reverse(name)}",
                fetch_redirect_response=False,
            )

    def test_the_mobile_app_refuses_pta_officers(self):
        user = self.treasurer.user
        user.set_password(PASSWORD)
        user.save()
        response = login(self.client, "treasurer")
        self.assertGreaterEqual(response.status_code, 400)
        self.assertNotIn("token", response.content.decode())


class PtaPagesTests(PtaTestCase):
    def setUp(self):
        super().setUp()
        self.due = self.open_due()
        self.receipt = self.pay(self.ama, "40.00")
        self.donate("500.00")
        self.spending = self.spend("50.00")
        self.waiting = self.ask(Kind.REVERSE_RECEIPT, receipt=self.receipt)
        self.project = approvals.save_project(
            None, chairman=self.chairman, name="Borehole"
        )
        self.shared = reports.share_summary(
            default_period(), chairman=self.chairman, title="Term one"
        )

    def pages(self):
        """Every PTA page that can be opened, and who may open it."""
        everyone = {"chairman", "treasurer", "secretary"}
        names = {"chairman", "treasurer"}
        chairman, treasurer = {"chairman"}, {"treasurer"}
        charge = self.receipt.charge_id
        return {
            "pta_home": ([], everyone),
            "pta_history": ([], everyone),
            "pta_officers": ([], everyone),
            "pta_officer_create": (["secretary"], chairman),
            "pta_payment_details": ([], everyone),
            "pta_collection": ([], chairman),
            "pta_projects": ([], everyone),
            "pta_project_create": ([], chairman),
            "pta_project_edit": ([self.project.pk], chairman),
            "pta_dues": ([], everyone),
            "pta_due_create": ([], treasurer),
            "pta_due": ([self.due.pk], everyone),
            "pta_due_students": ([self.due.pk], names),
            "pta_charge": ([charge], names),
            "pta_dues_payment": ([charge], treasurer),
            "pta_receipts": ([], names),
            "pta_receipt": ([self.receipt.pk], names),
            "pta_donation_create": ([], treasurer),
            "pta_accounts": ([], everyone),
            "pta_opening_create": ([], treasurer),
            "pta_transfer_create": ([], treasurer),
            "pta_check_create": ([], treasurer),
            "pta_spending_list": ([], everyone),
            "pta_spending_create": ([], treasurer),
            "pta_spending": ([self.spending.pk], everyone),
            "pta_correction_create": (["refund", self.receipt.pk], treasurer),
            "pta_approvals": ([], names),
            "pta_report_summary": ([], everyone),
            "pta_report_modes": ([], everyone),
            "pta_report_classes": ([], everyone),
            "pta_report_year": ([], everyone),
            "pta_share": ([], chairman),
            "pta_shared_summary": ([self.shared.pk], everyone),
        }

    # These only accept a button press, or need a photo.
    BUTTONS = {
        "pta_officer_link": ("chairman", "secretary"),
        "pta_officer_end": ("chairman", "secretary"),
        "pta_due_add_students": ("treasurer", "due"),
        "pta_due_open": ("chairman", "due"),
        "pta_decide": ("chairman", "waiting"),
        "pta_withdraw": ("treasurer", "waiting"),
        "pta_share_withdraw": ("chairman", "shared"),
    }

    def button_url(self, name):
        target = getattr(self, self.BUTTONS[name][1]).pk
        args = ["request", target] if name in ("pta_decide", "pta_withdraw") else [target]
        return reverse(f"pta:{name}", args=args)

    def test_every_pta_page_is_covered_here(self):
        names = {
            pattern.name
            for pattern in pta_urls.urlpatterns
            if not pattern.name.startswith("pta_school")
        }
        self.assertEqual(
            names - {"pta_spending_photo"}, set(self.pages()) | set(self.BUTTONS)
        )

    def test_each_officer_opens_only_their_own_pages(self):
        for officer in (self.chairman, self.treasurer, self.secretary):
            self.sign_in(officer)
            for name, (args, allowed) in self.pages().items():
                with self.subTest(officer=officer.position, page=name):
                    response = self.client.get(reverse(f"pta:{name}", args=args))
                    expected = 200 if officer.position in allowed else 403
                    self.assertEqual(response.status_code, expected)

    def test_buttons_refuse_the_wrong_officer(self):
        for officer in (self.chairman, self.treasurer, self.secretary):
            self.sign_in(officer)
            for name, (owner, _target) in self.BUTTONS.items():
                if officer.position == owner:
                    continue
                with self.subTest(officer=officer.position, button=name):
                    response = self.client.post(self.button_url(name))
                    self.assertEqual(response.status_code, 403)

    def test_the_secretary_never_sees_a_student_or_payer_name(self):
        self.sign_in(self.secretary)
        for name, (args, allowed) in self.pages().items():
            if "secretary" not in allowed:
                continue
            with self.subTest(page=name):
                page = self.client.get(reverse(f"pta:{name}", args=args))
                self.assertNotContains(page, "Ama Mensah")
                self.assertNotContains(page, "Old Students")

    def test_school_staff_and_the_owner_cannot_open_pta_pages(self):
        staff = [create_staff(f"staff-{role}", role=role) for role in STAFF_ROLES]
        staff[0].is_superuser = staff[0].is_staff = True
        staff[0].save()
        for user in staff:
            self.sign_in(user)
            for name, (args, _allowed) in self.pages().items():
                with self.subTest(user=user.username, page=name):
                    response = self.client.get(reverse(f"pta:{name}", args=args))
                    self.assertEqual(response.status_code, 403)
            for name in self.BUTTONS:
                with self.subTest(user=user.username, button=name):
                    response = self.client.post(self.button_url(name))
                    self.assertEqual(response.status_code, 403)

    def test_visitors_are_asked_to_sign_in(self):
        for name, (args, _allowed) in self.pages().items():
            with self.subTest(page=name):
                url = reverse(f"pta:{name}", args=args)
                response = Client().get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse("core:login"), response["Location"])

    def test_the_receipt_photo_is_only_for_officers(self):
        url = reverse("pta:pta_spending_photo", args=[self.spending.pk])
        self.sign_in(self.admin)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.sign_in(self.secretary)
        self.assertEqual(self.client.get(url).status_code, 404)


class SchoolSideTests(PtaTestCase):
    def school_pages(self, shared):
        return [
            reverse("pta:pta_school"),
            reverse("pta:pta_school_chairman_create"),
            reverse("pta:pta_school_summary", args=[shared.pk]),
        ]

    def test_only_the_headmaster_and_administrators_open_the_school_pages(self):
        shared = reports.share_summary(
            default_period(), chairman=self.chairman, title="Term one"
        )
        for user in (self.admin, self.headmaster):
            self.sign_in(user)
            for url in self.school_pages(shared):
                with self.subTest(user=user.username, url=url):
                    self.assertEqual(self.client.get(url).status_code, 200)
        others = [create_staff("a-bursar", role=StaffRole.BURSAR), self.chairman]
        for person in others:
            self.sign_in(person)
            for url in self.school_pages(shared):
                with self.subTest(person=str(person), url=url):
                    self.assertNotEqual(self.client.get(url).status_code, 200)

    def test_the_school_sees_a_summary_only_while_it_is_shared(self):
        self.open_due()
        self.pay(self.ama, "40.00")
        self.sign_in(self.headmaster)
        home = reverse("pta:pta_school")
        self.assertNotContains(self.client.get(home), "40.00")
        shared = reports.share_summary(
            default_period(), chairman=self.chairman, title="Term one"
        )
        self.pay(self.kojo, "60.00")
        url = reverse("pta:pta_school_summary", args=[shared.pk])
        page = self.client.get(url)
        self.assertContains(page, "40.00")
        self.assertNotContains(page, "Ama Mensah")
        self.assertEqual(page.context["summary"]["closing"], "40.00")
        reports.withdraw_summary(shared, chairman=self.chairman)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertNotContains(self.client.get(home), "Term one")

    def test_switching_on_needs_the_box_ticked(self):
        officers.set_enabled(False, actor=self.admin)
        self.sign_in(self.headmaster)
        url = reverse("pta:pta_school")
        self.client.post(url, {"switch": "on"})
        self.assertFalse(officers.get_settings().enabled)
        self.client.post(url, {"switch": "on", "understood": "on"})
        self.assertTrue(officers.get_settings().enabled)
        # Sending the same page twice must not switch it off again.
        self.client.post(url, {"switch": "on", "understood": "on"})
        self.assertTrue(officers.get_settings().enabled)
        self.client.post(url, {"switch": "off"})
        self.assertFalse(officers.get_settings().enabled)
        self.assertTrue(
            AuditEvent.objects.filter(summary__contains="PTA portal").exists()
        )

    def test_when_the_portal_is_off_officers_read_but_do_not_write(self):
        self.open_due()
        officers.set_enabled(False, actor=self.admin)
        with self.assertRaisesMessage(ValidationError, "switched the PTA portal off"):
            self.pay(self.ama, "10.00")
        self.sign_in(self.treasurer)
        self.assertContains(self.client.get(reverse("pta:pta_home")), "switched")
        self.assertFalse(PtaReceipt.objects.exists())


class OfficerTests(PtaTestCase):
    def test_a_new_officer_chooses_a_password_and_starts_in_the_portal(self):
        officers.end_officer(self.secretary, chairman=self.chairman)
        self.sign_in(self.chairman)
        response = self.client.post(
            reverse("pta:pta_officer_create", args=["secretary"]),
            self.details("new.secretary", "Adwoa", "New"),
        )
        link = response.context["link"]
        visitor = Client()
        page = visitor.get(link)
        self.assertContains(page, 'name="new_password"')
        self.assertNotContains(page, "Staff")
        visitor.post(link, {"new_password": PASSWORD, "confirm_password": PASSWORD})
        used = Client().get(link, follow=True)
        self.assertNotIn('name="new_password"', used.content.decode())
        signed_in = visitor.post(
            reverse("core:login"),
            {"username": "new.secretary", "password": PASSWORD},
            follow=True,
        )
        self.assertEqual(signed_in.resolver_match.url_name, "pta_home")
        self.assertContains(signed_in, "Adwoa New")

    def test_making_a_new_link_stops_the_old_password(self):
        user = self.treasurer.user
        user.set_password(PASSWORD)
        user.save()
        request = RequestFactory().post("/")
        request.user = self.chairman.user
        officers.new_password_link(self.treasurer, request)
        user.refresh_from_db()
        self.assertFalse(user.has_usable_password())
        self.assertTrue(
            PtaEvent.objects.filter(summary__startswith="A new password link").exists()
        )

    def test_one_person_holds_each_position_and_one_position_each(self):
        with self.assertRaisesMessage(ValidationError, "term first"):
            self.appoint(Position.TREASURER, "second")
        officers.end_officer(self.secretary, chairman=self.chairman)
        with self.assertRaisesMessage(ValidationError, "already used"):
            self.appoint(Position.SECRETARY, "treasurer")

    def test_a_staff_login_can_never_become_a_pta_login(self):
        officers.end_officer(self.secretary, chairman=self.chairman)
        for username in ("pta-admin", "PTA-ADMIN"):
            with self.assertRaisesMessage(ValidationError, "already used"):
                self.appoint(Position.SECRETARY, username)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.has_usable_password())

    def test_staff_pages_cannot_change_a_pta_login(self):
        officers.end_officer(self.secretary, chairman=self.chairman)
        owner = create_staff("the-owner")
        owner.is_superuser = owner.is_staff = True
        owner.save()
        staff_form = {
            "username": "taken-over", "first_name": "Taken", "last_name": "Over",
            "email": "me@school.test", "phone_number": "+233240001111",
            "role": StaffRole.ADMIN, "is_active": "on",
            "password": PASSWORD, "confirm_password": PASSWORD,
        }
        admin_form = {
            "password1": PASSWORD, "password2": PASSWORD, "usable_password": "true",
        }
        # A past officer's login is protected too: it can be used again.
        for officer in (self.chairman, self.secretary):
            user = officer.user
            user.refresh_from_db()
            before = (user.username, user.email, user.password, user.is_staff)
            attempts = (
                ("core:configuration_entity_update", ["staff", user.pk], staff_form),
                ("core:configuration_entity_delete", ["staff", user.pk], {}),
                ("core:send_staff_password_reset", [user.pk], {}),
                ("admin:auth_user_password_change", [user.pk], admin_form),
                ("admin:auth_user_delete", [user.pk], {"post": "yes"}),
                ("admin:auth_user_change", [user.pk], {"is_staff": "on"}),
            )
            for actor in (self.admin, self.headmaster, owner):
                self.sign_in(actor)
                for name, args, data in attempts:
                    with self.subTest(
                        officer=officer.position, actor=actor.username, page=name
                    ):
                        self.client.post(reverse(name, args=args), data)
                        user.refresh_from_db()
                        user.profile.refresh_from_db()
                        after = (
                            user.username, user.email, user.password, user.is_staff
                        )
                        self.assertEqual(after, before)
                        self.assertEqual(user.profile.role, StaffRole.UNASSIGNED)

    def test_staff_pages_say_where_pta_logins_are_managed(self):
        user = self.chairman.user
        self.sign_in(self.admin)
        for name, args in (
            ("core:configuration_entity_delete", ["staff", user.pk]),
            ("core:send_staff_password_reset", [user.pk]),
        ):
            with self.subTest(page=name):
                reply = self.client.post(reverse(name, args=args))
                shown = [str(message) for message in get_messages(reply.wsgi_request)]
                self.assertEqual(shown[-1], PTA_ACCOUNT_MESSAGE)

    def test_staff_accounts_can_still_be_changed(self):
        teacher = create_staff("a-teacher", role=StaffRole.TEACHER)
        self.assertTrue(can_change_account(self.admin, teacher))
        self.assertFalse(can_change_account(self.admin, self.chairman.user))
        with self.assertRaisesMessage(PermissionDenied, "managed on the PTA page"):
            require_account_change(self.admin, target=self.chairman.user)

    def test_a_past_officer_can_serve_again(self):
        officers.end_officer(self.secretary, chairman=self.chairman)
        self.secretary.user.refresh_from_db()
        self.assertFalse(self.secretary.user.is_active)
        again = self.appoint(Position.SECRETARY, "secretary")
        self.assertEqual(again.user_id, self.secretary.user_id)
        self.assertTrue(again.user.is_active)
        self.assertEqual(PtaOfficer.objects.filter(user=again.user).count(), 2)

    def test_only_the_school_changes_the_chairman(self):
        with self.assertRaises(ValidationError):
            officers.end_officer(self.chairman, chairman=self.chairman)
        with self.assertRaises(ValidationError):
            self.appoint(Position.CHAIRMAN, "another")
        with self.assertRaises(ValidationError):
            officers.end_chairman(self.treasurer, actor=self.admin)
        self.sign_in(self.admin)
        url = reverse("pta:pta_school_chairman_end", args=[self.treasurer.pk])
        self.assertEqual(self.client.post(url).status_code, 404)

    def test_only_the_chairman_changes_where_to_pay(self):
        url = reverse("pta:pta_payment_details")
        details = {
            "name": "Test PTA", "momo_network": "mtn", "momo_number": "0241234567",
            "momo_name": "Test PTA",
        }
        self.sign_in(self.treasurer)
        self.client.post(url, details)
        self.assertEqual(officers.get_settings().momo_number, "")
        self.sign_in(self.chairman)
        self.client.post(url, {**details, "momo_name": ""})
        self.assertEqual(officers.get_settings().momo_number, "")
        self.client.post(url, details)
        self.assertEqual(officers.get_settings().momo_number, "0241234567")
        self.assertTrue(PtaEvent.objects.filter(summary__contains="0241234567").exists())

    def test_pta_logins_do_not_use_up_staff_places(self):
        # The staff limit counts active logins marked as staff.
        logins = PtaOfficer.objects.values_list("user__is_staff", flat=True)
        self.assertEqual(set(logins), {False})

    def test_shared_summaries_never_hold_names(self):
        self.open_due()
        self.pay(self.ama, "40.00")
        reports.share_summary(default_period(), chairman=self.chairman, title="One")
        self.assertNotIn("Mensah", str(PtaSharedSummary.objects.get().figures))

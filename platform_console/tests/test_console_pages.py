"""Pages that let the platform admin run everything from the console (D30)."""
import json
import re
import tempfile
import threading
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from django_pgschemas.schema import activate_public

from platform_console.tests.test_console_audit import (
    HOST,
    SCHEMA,
    SCHOOL_URL,
    ConsoleAuditTestCase,
)
from tenancy.models import (
    Domain,
    InvoiceStatus,
    OnboardingSession,
    OnboardingStatus,
    PlanTier,
    PlatformAPIToken,
    PlatformAuditLog,
    PlatformJob,
    PlatformJobStatus,
    TaxComponent,
    TaxConfiguration,
    TenantInvoice,
    TenantPayment,
    TenantSMSWallet,
    TenantSubscription,
)
from tenancy.services.backups import TenantBackupFailed, run_tenant_backup
from tenancy.services.jobs import (
    BACKUP_JOB,
    PROVISION_JOB,
    create_platform_job,
    process_platform_jobs,
)
from tenancy.services.lifecycle import subscription_lifecycle
from tenancy.services.operators import set_operator_active, update_operator
from tenancy.services.payments import record_payment
from tenancy.testing import create_public_tenant
from website.models import DemoRequest

NEW_PASSWORD = "Another-Strong-Pass-77"


class ConsolePageTestCase(ConsoleAuditTestCase):
    def setUp(self):
        super().setUp()
        self.owner.email = "owner@example.test"
        self.owner.save(update_fields=["email"])
        self.billing = self.operator("page-billing", "platform_billing")
        self.support = self.operator("page-support", "platform_support")
        self.enquiry = DemoRequest.objects.create(
            school_name="Hillside JHS",
            contact_name="Ama Contact",
            role="Head",
            phone="+233000000000",
            email="head@example.test",
            region="ashanti",
        )
        self.subscription = TenantSubscription.objects.get(tenant=self.tenant)

    def operator(self, username, role):
        user = get_user_model().objects.create_user(
            username=username,
            password=self.password,
            email=f"{username}@example.test",
        )
        user.groups.add(Group.objects.get_or_create(name=role)[0])
        return user

    def client_for(self, user):
        client = Client(HTTP_HOST=HOST)
        if user is not None:
            client.force_login(user)
        return client

    def last_event(self, action):
        return PlatformAuditLog.objects.filter(action=action).first()

    def reload(self):
        self.subscription.refresh_from_db()
        return self.subscription


class RoleTests(ConsolePageTestCase):
    def test_who_can_open_each_page(self):
        everyone = {"owner", "billing", "support"}
        pages = {
            "/enquiries/": everyone,
            f"/enquiries/{self.enquiry.pk}/": everyone,
            "/activity/": everyone,
            "/jobs/": everyone,
            "/billing/payments/": everyone,
            "/billing/tax/": everyone,
            "/password/": everyone,
            f"{SCHOOL_URL}?tab=plan": everyone,
            f"{SCHOOL_URL}?tab=domains": everyone,
            f"{SCHOOL_URL}?tab=backups": everyone,
            "/operators/": {"owner"},
            "/operators/new/": {"owner"},
            f"/operators/{self.billing.pk}/": {"owner"},
        }
        users = {"owner": self.owner, "billing": self.billing, "support": self.support}
        for path, allowed in pages.items():
            for name, user in users.items():
                with self.subTest(path=path, user=name):
                    response = self.client_for(user).get(path)
                    self.assertEqual(
                        response.status_code, 200 if name in allowed else 403
                    )
            with self.subTest(path=path, user="signed out"):
                response = self.client_for(None).get(path)
                self.assertEqual(response.status_code, 302)
                self.assertIn("/login/", response["Location"])

    def test_who_can_send_each_change(self):
        """Requests sent by hand are refused before anything is changed."""
        job = create_platform_job(kind=BACKUP_JOB, payload={}, tenant_schema=SCHEMA)
        invoice = self.invoice(status=InvoiceStatus.DRAFT)
        owner_only = [
            f"{SCHOOL_URL}subscription/",
            f"{SCHOOL_URL}subscription/state/",
            f"{SCHOOL_URL}domains/remove/",
            f"{SCHOOL_URL}backups/new/",
            f"/jobs/{job.pk}/cancel/",
            f"/jobs/{job.pk}/retry/",
            "/operators/new/",
            f"/operators/{self.support.pk}/",
            f"/operators/{self.support.pk}/status/",
            f"/operators/{self.support.pk}/password-link/",
            "/billing/tax/",
            f"/billing/invoices/{invoice.invoice_number}/cancel/",
        ]
        support_work = [
            f"/enquiries/{self.enquiry.pk}/status/",
            f"/enquiries/{self.enquiry.pk}/notes/",
        ]
        billing_work = [
            "/billing/generate/",
            f"/billing/invoices/{invoice.invoice_number}/issue/",
            f"/billing/invoices/{invoice.invoice_number}/paid/",
            f"{SCHOOL_URL}sms-topup/",
        ]
        before = PlatformAuditLog.objects.count()
        refused = (
            [(self.billing, path) for path in owner_only + support_work]
            + [(self.support, path) for path in owner_only + billing_work]
        )
        for user, path in refused:
            with self.subTest(path=path, user=user.username):
                self.assertEqual(self.client_for(user).post(path).status_code, 403)
        for path in owner_only + support_work + billing_work:
            with self.subTest(path=path, user="signed out"):
                response = self.client_for(None).post(path)
                self.assertEqual(response.status_code, 302)
                self.assertIn("/login/", response["Location"])
        self.assertEqual(PlatformAuditLog.objects.count(), before)

    def test_changing_pages_refuse_to_open_by_link(self):
        for path in (
            f"{SCHOOL_URL}subscription/state/",
            f"{SCHOOL_URL}domains/remove/",
            f"{SCHOOL_URL}backups/new/",
            f"/operators/{self.support.pk}/status/",
            f"/enquiries/{self.enquiry.pk}/status/",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.get(path).status_code, 405)

    def test_buttons_are_shown_only_to_people_who_can_use_them(self):
        Domain.objects.create(
            tenant=self.tenant,
            domain="old.example.test",
            is_primary=False,
            is_verified=True,
        )
        invoice = self.invoice()
        cases = [
            (f"{SCHOOL_URL}?tab=plan", "Edit subscription", {"owner"}),
            (f"{SCHOOL_URL}?tab=plan", "Credit SMS balance", {"owner", "billing"}),
            (f"{SCHOOL_URL}?tab=plan", "Grant exception", {"owner"}),
            (f"{SCHOOL_URL}?tab=domains", "Set primary</button>", {"owner"}),
            (f"{SCHOOL_URL}?tab=backups", "Back up now", {"owner"}),
            ("/billing/", "Generate invoice", {"owner", "billing"}),
            ("/billing/tax/", "Save tax settings", {"owner"}),
            (f"/enquiries/{self.enquiry.pk}/", "Save status", {"owner", "support"}),
            (f"/enquiries/{self.enquiry.pk}/", "Start school setup", {"owner"}),
            (
                f"/billing/invoices/{invoice.invoice_number}/",
                "Record as refund",
                {"owner"},
            ),
            (
                f"/billing/invoices/{invoice.invoice_number}/",
                "Payment reference",
                {"owner", "billing"},
            ),
            ("/", 'href="/operators/"', {"owner"}),
        ]
        users = {"owner": self.owner, "billing": self.billing, "support": self.support}
        for path, text, allowed in cases:
            for name, user in users.items():
                with self.subTest(path=path, text=text, user=name):
                    page = self.client_for(user).get(path).content.decode()
                    self.assertEqual(text in page, name in allowed)


class BillingRoleTests(ConsolePageTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.billing)

    def test_billing_staff_do_routine_billing(self):
        self.post(
            "/billing/generate/",
            tenant=self.tenant.pk,
            billing_start="2026-09-01",
            billing_end="2026-12-20",
        )
        invoice = TenantInvoice.objects.get()
        self.post(f"/billing/invoices/{invoice.invoice_number}/issue/")
        self.post(
            f"/billing/invoices/{invoice.invoice_number}/paid/",
            method="cash",
            payment_ref="R-1",
            amount="10.00",
        )
        self.post(f"{SCHOOL_URL}sms-topup/", segments="100", reference="S-1")

        invoice.refresh_from_db()
        self.assertEqual(invoice.status, InvoiceStatus.ISSUED)
        self.assertEqual(invoice.amount_paid, Decimal("10.00"))
        self.assertEqual(
            TenantSMSWallet.objects.get(tenant=self.tenant).balance_segments, 100
        )

    def test_billing_staff_cannot_refund(self):
        invoice = self.invoice()
        record_payment(invoice, amount=Decimal("100"), reference="P-1")

        response = self.post(
            f"/billing/invoices/{invoice.invoice_number}/paid/",
            method="cash",
            payment_ref="X-1",
            amount="50.00",
            is_refund="on",
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(TenantPayment.objects.filter(is_refund=True).exists())


class EnquiryTests(ConsolePageTestCase):
    def test_search_and_filter(self):
        DemoRequest.objects.create(
            school_name="Seaside SHS",
            contact_name="Kofi",
            role="Head",
            phone="1",
            email="k@example.test",
            region="volta",
            status="closed",
        )
        self.assertContains(self.get("/enquiries/?q=ama contact"), "Hillside JHS")
        self.assertNotContains(self.get("/enquiries/?q=ama"), "Seaside SHS")
        self.assertNotContains(self.get("/enquiries/?status=closed"), "Hillside JHS")
        self.assertEqual(self.get("/enquiries/?status=nonsense").status_code, 200)

    def test_status_and_notes_are_recorded_without_contact_details(self):
        self.client.force_login(self.support)
        url = f"/enquiries/{self.enquiry.pk}/"
        self.post(f"{url}status/", status="contacted")
        self.post(f"{url}notes/", note="Called <b>today</b>.")
        self.post(f"{url}notes/", note="Second call.")
        self.post(f"{url}notes/", note="   ")
        self.post(f"{url}status/", status="nonsense")

        self.enquiry.refresh_from_db()
        self.assertEqual(self.enquiry.status, "contacted")
        lines = self.enquiry.internal_notes.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertRegex(
            lines[0],
            r"^\[\d{4}-\d\d-\d\d \d\d:\d\d\] page-support: Called <b>today</b>\.$",
        )
        self.assertContains(self.get(url), "Called &lt;b&gt;today&lt;/b&gt;.")
        events = PlatformAuditLog.objects.filter(action__startswith="enquiry_")
        self.assertEqual(events.count(), 3)
        for event in events:
            saved = f"{event.detail} {event.metadata}"
            self.assertNotIn("head@example.test", saved)
            self.assertNotIn("+233000000000", saved)
            self.assertNotIn("today", saved)

    def test_setup_started_from_an_enquiry_is_linked_to_it(self):
        url = f"/onboarding/new/?lead={self.enquiry.pk}"
        self.assertContains(self.get(url), 'value="Hillside JHS"')
        self.assertFalse(OnboardingSession.objects.exists())

        response = self.post(
            url,
            step=1,
            school_name="Hillside JHS",
            schema_name="hillside",
            domain="hillside.example.test",
            confirmed="on",
            enabled_levels=["JHS"],
        )

        session = OnboardingSession.objects.get()
        self.assertRedirects(
            response, f"/onboarding/{session.pk}/", fetch_redirect_response=False
        )
        self.assertEqual(session.lead, self.enquiry)
        self.enquiry.refresh_from_db()
        self.assertEqual(self.enquiry.status, "onboarding")
        self.assertContains(self.get(f"/onboarding/{session.pk}/"), "enquiry by Ama")
        # A second start opens the same setup.
        self.assertRedirects(
            self.get(url), f"/onboarding/{session.pk}/", fetch_redirect_response=False
        )
        self.assertContains(
            self.get(f"/enquiries/{self.enquiry.pk}/"), "Open school setup"
        )

    def test_unknown_enquiry_is_not_found(self):
        for lead in ("999999", "99999999999999999999999"):
            self.assertEqual(self.get(f"/onboarding/new/?lead={lead}").status_code, 404)
        for lead in ("abc", "²", ""):
            self.assertEqual(self.get(f"/onboarding/new/?lead={lead}").status_code, 200)

    def test_long_enquiry_name_fits_the_setup_form(self):
        DemoRequest.objects.filter(pk=self.enquiry.pk).update(school_name="A" * 200)
        response = self.get(f"/onboarding/new/?lead={self.enquiry.pk}")
        self.assertContains(response, f'value="{"A" * 150}"')


class OperatorTests(ConsolePageTestCase):
    def password_link(self, message=None):
        message = message or mail.outbox[-1]
        return re.search(rf"http://{HOST}(/password/choose/\S+)", message.body)[1]

    def test_new_operator_chooses_a_password_and_signs_in(self):
        response = self.post(
            "/operators/new/",
            full_name="Efua Mensah",
            username="efua",
            email="efua@example.test",
            role="platform_support",
        )
        user = get_user_model().objects.get(username="efua")
        self.assertRedirects(
            response, f"/operators/{user.pk}/", fetch_redirect_response=False
        )
        self.assertFalse(user.has_usable_password())
        self.assertEqual(user.get_full_name(), "Efua Mensah")
        self.assertEqual(mail.outbox[0].to, ["efua@example.test"])
        self.assertContains(self.get("/operators/"), "Waiting for password")

        visitor = self.client_for(None)
        link = self.password_link()
        page = visitor.get(link, follow=True)
        self.assertContains(page, "Choose a password")
        form_url = page.redirect_chain[-1][0]
        weak = visitor.post(
            form_url, {"new_password1": "efua", "new_password2": "efua"}
        )
        self.assertEqual(weak.status_code, 200)
        self.assertRedirects(
            visitor.post(
                form_url,
                {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD},
            ),
            "/login/",
        )
        self.assertContains(
            self.client_for(None).get(link, follow=True), "no longer works"
        )
        self.assertRedirects(
            visitor.post("/login/", {"username": "efua", "password": NEW_PASSWORD}),
            "/",
        )
        for text in PlatformAuditLog.objects.values_list("detail", "metadata"):
            self.assertNotIn(link.split("/")[-2], str(text))
            self.assertNotIn(NEW_PASSWORD, str(text))

    def test_failed_email_keeps_the_operator_and_says_so(self):
        with patch(
            "tenancy.services.operators.EmailMultiAlternatives.send",
            side_effect=OSError("refused"),
        ), self.assertLogs("tenancy.services.operators", "ERROR"):
            response = self.post(
                "/operators/new/",
                username="kojo",
                email="kojo@example.test",
                role="platform_billing",
            )
        self.assertTrue(get_user_model().objects.filter(username="kojo").exists())
        self.assertIn("the link was not sent", self.messages_from(response))

    def test_names_and_emails_are_not_shared(self):
        for data in (
            {"username": "PAGE-BILLING", "email": "new@example.test"},
            {"username": "new-person", "email": "Page-Billing@example.test"},
            {"username": "bad name!", "email": "new@example.test"},
            {"username": "new-person", "email": "not-an-email"},
        ):
            with self.subTest(data=data):
                response = self.post(
                    "/operators/new/", role="platform_billing", **data
                )
                self.assertEqual(response.status_code, 200)
        self.assertEqual(get_user_model().objects.count(), 3)
        response = self.post(
            "/operators/new/", username="x", email="x@example.test", role="admin"
        )
        self.assertEqual(response.status_code, 200)

    def test_change_role_and_email(self):
        self.post(
            f"/operators/{self.support.pk}/",
            email="moved@example.test",
            role="platform_billing",
        )
        self.support.refresh_from_db()
        self.assertEqual(
            list(self.support.groups.values_list("name", flat=True)),
            ["platform_billing"],
        )
        self.assertEqual(self.support.email, "moved@example.test")
        event = self.last_event("platform_operator_update")
        self.assertEqual(event.operator, "audit-owner")
        self.assertNotIn("moved@example.test", f"{event.detail}{event.metadata}")

    def test_switching_off_ends_all_access_at_once(self):
        theirs = self.client_for(self.support)
        self.assertEqual(theirs.get("/").status_code, 200)
        _, raw_token = PlatformAPIToken.issue(self.support)

        self.post(f"/operators/{self.support.pk}/status/", is_active="false")

        self.assertEqual(theirs.get("/").status_code, 302)
        self.assertIsNone(PlatformAPIToken.resolve(raw_token))
        self.assertFalse(
            self.client.login(username="page-support", password=self.password)
        )
        self.client.force_login(self.owner)
        self.post(f"/operators/{self.support.pk}/status/", is_active="true")
        self.support.refresh_from_db()
        self.assertTrue(self.support.is_active)
        # Switching back on does not bring old API access back.
        self.assertIsNone(PlatformAPIToken.resolve(raw_token))

    def test_owner_cannot_lock_themselves_out(self):
        self.operator("second-owner", "platform_owner")
        url = f"/operators/{self.owner.pk}/"
        response = self.post(f"{url}status/", is_active="false")
        self.assertIn("your own account", self.messages_from(response))
        response = self.post(url, email="owner@example.test", role="platform_support")
        self.assertContains(response, "You cannot change your own role.")
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.is_active)
        self.assertTrue(self.owner.groups.filter(name="platform_owner").exists())

    def test_last_owner_who_can_sign_in_is_kept(self):
        waiting = self.operator("waiting-owner", "platform_owner")
        waiting.set_unusable_password()
        waiting.save()
        for change in (
            lambda: set_operator_active(
                self.owner.pk, is_active=False, acting_user=self.support
            ),
            lambda: update_operator(
                self.owner.pk,
                email="owner@example.test",
                role="platform_support",
                acting_user=self.support,
            ),
        ):
            with self.assertRaisesMessage(ValidationError, "last owner"):
                change()

    def test_school_accounts_and_superusers_are_protected(self):
        plain = get_user_model().objects.create_user("plain", password=self.password)
        root = get_user_model().objects.create_superuser(
            "root", "root@example.test", self.password
        )
        self.assertEqual(self.get(f"/operators/{plain.pk}/").status_code, 404)
        self.assertEqual(
            self.post(f"/operators/{plain.pk}/status/", is_active="false").status_code,
            404,
        )
        response = self.post(
            f"/operators/{root.pk}/", email="mine@example.test", role="platform_support"
        )
        self.assertEqual(response.status_code, 200)
        root.refresh_from_db()
        self.assertEqual(root.email, "root@example.test")


class PasswordTests(ConsolePageTestCase):
    def forgot(self, identity):
        response = self.client_for(None).post("/password/forgot/", {"identity": identity})
        for thread in threading.enumerate():
            if thread.name == "operator-password-mail":
                thread.join(5)
        return response

    def test_forgot_password_never_shows_whether_an_account_exists(self):
        get_user_model().objects.create_user(
            "plain", password=self.password, email="plain@example.test"
        )
        self.operator("off", "platform_support")
        get_user_model().objects.filter(username="off").update(is_active=False)

        def text(response):
            return re.sub(r'nonce="[^"]*"', "", response.content.decode())

        known = self.forgot("page-support")
        self.assertEqual(known.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["page-support@example.test"])
        for identity in ("nobody", "plain", "plain@example.test", "off"):
            with self.subTest(identity=identity):
                self.assertEqual(text(self.forgot(identity)), text(known))
        self.assertEqual(len(mail.outbox), 1)
        self.forgot("PAGE-support@example.test")
        self.assertEqual(len(mail.outbox), 2)

    def test_forgot_password_is_limited(self):
        for _ in range(5):
            self.assertContains(self.forgot("page-support"), "on its way")
        self.assertEqual(len(mail.outbox), 3)
        with override_settings(LOGIN_RATE_LIMIT=5):
            self.assertEqual(self.forgot("someone").status_code, 429)

    def test_link_stops_working_when_the_account_is_switched_off(self):
        self.forgot("page-support")
        link = re.search(r"(/password/choose/\S+)", mail.outbox[0].body)[1]
        get_user_model().objects.filter(pk=self.support.pk).update(is_active=False)
        self.assertContains(
            self.client_for(None).get(link, follow=True), "no longer works"
        )

    @override_settings(PASSWORD_RESET_TIMEOUT=-1)
    def test_link_expires(self):
        self.forgot("page-support")
        link = re.search(r"(/password/choose/\S+)", mail.outbox[0].body)[1]
        self.assertContains(
            self.client_for(None).get(link, follow=True), "no longer works"
        )

    def test_change_own_password_signs_out_other_devices(self):
        here, elsewhere = self.client_for(self.support), self.client_for(self.support)
        wrong = here.post(
            "/password/",
            {
                "old_password": "wrong",
                "new_password1": NEW_PASSWORD,
                "new_password2": NEW_PASSWORD,
            },
        )
        self.assertEqual(wrong.status_code, 200)
        here.post(
            "/password/",
            {
                "old_password": self.password,
                "new_password1": NEW_PASSWORD,
                "new_password2": NEW_PASSWORD,
            },
        )
        self.assertEqual(here.get("/").status_code, 200)
        self.assertEqual(elsewhere.get("/").status_code, 302)
        self.support.refresh_from_db()
        self.assertTrue(self.support.check_password(NEW_PASSWORD))
        self.assertIsNotNone(self.last_event("platform_operator_password_change"))


class SubscriptionTests(ConsolePageTestCase):
    def values(self, **changes):
        form = self.get(f"{SCHOOL_URL}?tab=plan").context["subscription_form"]
        data = {}
        for field in form:
            value = field.value()
            if value is None or value is False:
                continue
            data[field.name] = "on" if value is True else value
        data.update(changes)
        return {key: value for key, value in data.items() if value is not None}

    def save(self, **changes):
        return self.post(f"{SCHOOL_URL}subscription/", **self.values(**changes))

    def state(self, change, **data):
        return self.post(f"{SCHOOL_URL}subscription/state/", change=change, **data)

    def test_saving_without_changes_changes_nothing(self):
        TenantSubscription.objects.filter(pk=self.subscription.pk).update(
            base_fee=Decimal("777.00")
        )
        before = PlatformAuditLog.objects.count()
        response = self.save()
        self.assertIn("Nothing was changed", self.messages_from(response))
        self.assertEqual(self.reload().base_fee, Decimal("777.00"))
        self.assertEqual(PlatformAuditLog.objects.count(), before)

    def test_every_value_is_saved_and_can_be_cleared(self):
        self.save(
            plan_tier="enterprise",
            billing_cycle="annual",
            subscription_start="2026-09-01",
            subscription_end="2027-08-31",
            next_renewal_date="2027-09-01",
            extra_student_blocks="2",
            currency="usd",
            enterprise_contract_ref="C-9",
            custom_base_price="4500.50",
            custom_student_capacity="900",
            custom_staff_capacity="80",
            priority_support_enabled="on",
        )
        saved = self.reload()
        self.assertEqual(saved.plan_tier, "enterprise")
        self.assertEqual(saved.billing_cycle, "annual")
        self.assertEqual(saved.subscription_end, date(2027, 8, 31))
        self.assertEqual(saved.extra_student_blocks, 2)
        self.assertEqual(saved.currency, "USD")
        self.assertEqual(saved.custom_base_price, Decimal("4500.50"))
        self.assertEqual(saved.custom_student_capacity, 900)
        self.assertTrue(saved.priority_support_enabled)

        self.save(
            custom_base_price="",
            custom_student_capacity="",
            custom_staff_capacity="",
            next_renewal_date="",
            enterprise_contract_ref="",
            priority_support_enabled=None,
        )
        saved = self.reload()
        self.assertIsNone(saved.custom_base_price)
        self.assertIsNone(saved.custom_student_capacity)
        self.assertIsNone(saved.custom_staff_capacity)
        self.assertIsNone(saved.next_renewal_date)
        self.assertEqual(saved.enterprise_contract_ref, "")
        self.assertFalse(saved.priority_support_enabled)
        self.assertEqual(saved.plan_tier, "enterprise")

    def test_zero_is_a_limit_not_an_empty_box(self):
        self.save(custom_student_capacity="0")
        self.assertEqual(self.reload().custom_student_capacity, 0)
        self.assertIn(
            'value="0"',
            str(
                self.get(f"{SCHOOL_URL}?tab=plan").context["subscription_form"][
                    "custom_student_capacity"
                ]
            ),
        )

    def test_mistakes_keep_what_was_typed_and_save_nothing(self):
        for changes, message in (
            (
                {"subscription_start": "2027-01-10", "subscription_end": "2027-01-01"},
                "on or after the start date",
            ),
            ({"currency": "12"}, "3-letter currency code"),
            (
                {
                    "billing_cycle": "monthly",
                    "extra_student_blocks": "1",
                    "plan_tier": "standard",
                },
                "termly or annual only",
            ),
        ):
            with self.subTest(changes=changes):
                response = self.save(enterprise_contract_ref="KEEP-ME", **changes)
                self.assertContains(response, message)
                self.assertContains(response, "KEEP-ME")
                self.assertContains(response, "Nothing was saved.")
                saved = self.reload()
                self.assertEqual(saved.plan_tier, PlanTier.STARTER)
                self.assertEqual(saved.enterprise_contract_ref, "")
        self.assertIsNone(self.last_event("subscription_update"))

    def test_suspension_lasts_after_the_end_date_passes(self):
        today = timezone.localdate()
        for days in (30, 0, -5):
            with self.subTest(days=days):
                TenantSubscription.objects.filter(pk=self.subscription.pk).update(
                    lifecycle_status="active",
                    subscription_end=today + timedelta(days=days),
                    grace_ends_at=None,
                )
                self.state("suspend", reason="Not paid")
                for later in (0, 1, 31, 60):
                    with patch(
                        "tenancy.services.lifecycle.timezone.localdate",
                        return_value=today + timedelta(days=later),
                    ):
                        self.tenant.refresh_from_db()
                        self.tenant.subscription = self.reload()
                        subscription_lifecycle(self.tenant)
                    self.assertEqual(self.reload().lifecycle_status, "suspended")
        self.assertIn("Not paid", self.last_event("subscription_suspend").detail)

    def test_new_end_date_does_not_lift_a_suspension(self):
        self.state("suspend", reason="Not paid")
        self.save(subscription_end="2030-01-01")
        self.assertEqual(self.reload().lifecycle_status, "suspended")

    def test_reason_is_required(self):
        response = self.state("suspend")
        self.assertIn("Enter a reason", self.messages_from(response))
        self.assertEqual(self.reload().lifecycle_status, "active")

    def test_restart_needs_an_end_date_that_has_not_passed(self):
        today = timezone.localdate()
        self.state("cancel", reason="Closed")
        self.assertEqual(self.reload().lifecycle_status, "cancelled")
        for end in ("", (today - timedelta(days=1)).isoformat()):
            response = self.state("restart", end_date=end)
            self.assertIn("has not passed", self.messages_from(response))
            self.assertEqual(self.reload().lifecycle_status, "cancelled")

        self.state("restart", end_date=today.isoformat())
        saved = self.reload()
        self.assertEqual(saved.lifecycle_status, "active")
        self.assertEqual(saved.subscription_end, today)
        self.assertIsNone(saved.grace_ends_at)

    def test_impossible_changes_are_refused(self):
        self.assertIn("not possible", self.messages_from(self.state("restart")))
        self.assertIn("not possible", self.messages_from(self.state("delete")))
        self.state("cancel", reason="Closed")
        self.assertIn(
            "not possible", self.messages_from(self.state("suspend", reason="x"))
        )

    def test_new_end_date_moves_the_school_out_of_grace_at_once(self):
        today = timezone.localdate()
        TenantSubscription.objects.filter(pk=self.subscription.pk).update(
            lifecycle_status="grace",
            subscription_end=today - timedelta(days=2),
            grace_ends_at=today + timedelta(days=12),
        )
        self.save(subscription_end=(today + timedelta(days=90)).isoformat())
        saved = self.reload()
        self.assertEqual(saved.lifecycle_status, "active")
        self.assertEqual(saved.grace_ends_at, saved.subscription_end + timedelta(days=14))


class DomainTests(ConsolePageTestCase):
    def setUp(self):
        super().setUp()
        self.main = Domain.objects.create(
            tenant=self.tenant,
            domain="main.example.test",
            is_primary=True,
            is_verified=True,
        )
        self.extra = Domain.objects.create(
            tenant=self.tenant,
            domain="extra.example.test",
            is_primary=False,
            is_verified=True,
        )

    def remove(self, domain_id, confirmation):
        return self.post(
            f"{SCHOOL_URL}domains/remove/",
            domain_id=domain_id,
            confirmation=confirmation,
        )

    def test_remove_a_domain_after_typing_its_name(self):
        self.assertIn(
            "exact domain name",
            self.messages_from(self.remove(self.extra.pk, "extra")),
        )
        self.assertTrue(Domain.objects.filter(pk=self.extra.pk).exists())
        self.remove(self.extra.pk, " Extra.example.test ")
        self.assertFalse(Domain.objects.filter(pk=self.extra.pk).exists())
        self.assertEqual(
            self.last_event("tenant_domain_remove").metadata,
            {"domain": "extra.example.test"},
        )

    def test_main_domain_stays(self):
        response = self.remove(self.main.pk, "main.example.test")
        self.assertIn("main domain", self.messages_from(response))
        self.assertTrue(Domain.objects.filter(pk=self.main.pk).exists())

    def test_last_working_domain_of_an_active_school_stays(self):
        Domain.objects.filter(pk=self.main.pk).update(is_verified=False)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(is_active=True)
        response = self.remove(self.extra.pk, "extra.example.test")
        self.assertIn("only working domain", self.messages_from(response))
        self.assertTrue(Domain.objects.filter(pk=self.extra.pk).exists())

    def test_another_schools_domain_is_out_of_reach(self):
        other = create_public_tenant(self, name="Other", schema_name="other_school")
        domain = Domain.objects.create(
            tenant=other,
            domain="other.example.test",
            is_primary=False,
            is_verified=True,
        )
        for domain_id in (domain.pk, "abc", "²", ""):
            response = self.remove(domain_id, "other.example.test")
            self.assertIn("does not belong", self.messages_from(response))
        self.assertTrue(Domain.objects.filter(pk=domain.pk).exists())


class JobTests(ConsolePageTestCase):
    def test_backup_button_runs_the_same_backup_as_the_nightly_one(self):
        self.post(f"{SCHOOL_URL}backups/new/")
        response = self.post(f"{SCHOOL_URL}backups/new/")
        self.assertIn("already on its way", self.messages_from(response))
        job = PlatformJob.objects.get()
        self.assertEqual((job.kind, job.tenant_schema), (BACKUP_JOB, SCHEMA))

        def succeed(name, **options):
            self.options = {"name": name, **options}
            options["stdout"].write(json.dumps({"backups": [{"status": "success"}]}))

        with patch("tenancy.services.backups.call_command", side_effect=succeed):
            process_platform_jobs()

        job.refresh_from_db()
        self.assertEqual(job.status, PlatformJobStatus.SUCCEEDED, job.log)
        self.assertEqual(self.options["schema"], SCHEMA)
        for option in ("include_media", "allow_empty_media", "verify"):
            self.assertTrue(self.options[option])
        self.post(f"{SCHOOL_URL}backups/new/")
        self.assertEqual(PlatformJob.objects.count(), 2)

    def test_failed_backup_shows_its_reason_and_can_run_again(self):
        job = create_platform_job(kind=BACKUP_JOB, payload={}, tenant_schema=SCHEMA)

        def fail(name, **options):
            options["stdout"].write(
                json.dumps({"backups": [{"status": "failed", "error": "Disk <full>"}]})
            )

        with patch("tenancy.services.backups.call_command", side_effect=fail):
            process_platform_jobs()

        for url in ("/jobs/", f"{SCHOOL_URL}?tab=backups"):
            page = self.get(url)
            self.assertContains(page, "Disk &lt;full&gt;")
            self.assertContains(page, "Run again")
        self.post(f"/jobs/{job.pk}/retry/", next=f"{SCHOOL_URL}?tab=backups")
        self.assertEqual(
            PlatformJob.objects.filter(status=PlatformJobStatus.QUEUED).count(), 1
        )

    def test_interrupted_backup_does_not_block_a_new_one(self):
        job = create_platform_job(kind=BACKUP_JOB, payload={}, tenant_schema=SCHEMA)
        PlatformJob.objects.filter(pk=job.pk).update(
            status=PlatformJobStatus.RUNNING,
            updated_at=timezone.now() - timedelta(hours=1),
        )
        response = self.post(f"{SCHOOL_URL}backups/new/")
        self.assertIn("already on its way", self.messages_from(response))
        PlatformJob.objects.filter(pk=job.pk).update(
            updated_at=timezone.now() - timedelta(hours=3)
        )
        self.post(f"{SCHOOL_URL}backups/new/")
        job.refresh_from_db()
        self.assertEqual(job.status, PlatformJobStatus.FAILED)
        self.assertEqual(PlatformJob.objects.count(), 2)

    def setup_job(self, status):
        job = create_platform_job(
            kind=PROVISION_JOB, payload={}, tenant_schema="new_school"
        )
        job.status = status
        job.save(update_fields=["status"])
        session = OnboardingSession.objects.create(
            job=job,
            status=OnboardingStatus.PROVISIONING,
            completed_step=4,
            current_step=5,
            step_data={"schema_name": "new_school"},
        )
        return job, session

    def test_waiting_setup_can_be_cancelled_and_run_again_once(self):
        job, session = self.setup_job(PlatformJobStatus.QUEUED)
        self.post(f"/jobs/{job.pk}/cancel/")
        job.refresh_from_db()
        session.refresh_from_db()
        self.assertEqual(job.status, PlatformJobStatus.CANCELLED)
        self.assertEqual(session.status, OnboardingStatus.CANCELLED)
        self.assertEqual(process_platform_jobs(), 0)

        self.post(f"/jobs/{job.pk}/retry/")
        session.refresh_from_db()
        self.assertNotEqual(session.job_id, job.pk)
        self.assertEqual(session.status, OnboardingStatus.PROVISIONING)
        response = self.post(f"/jobs/{job.pk}/retry/")
        self.assertIn("cannot be run again", self.messages_from(response))
        self.assertEqual(PlatformJob.objects.count(), 2)

    def test_running_and_finished_jobs_cannot_be_cancelled_or_repeated(self):
        for status in (PlatformJobStatus.RUNNING, PlatformJobStatus.SUCCEEDED):
            job, _ = self.setup_job(status)
            for button in ("cancel", "retry"):
                self.post(f"/jobs/{job.pk}/{button}/")
            job.refresh_from_db()
            self.assertEqual(job.status, status)
        self.assertEqual(PlatformJob.objects.count(), 2)

    def test_page_warns_when_the_job_runner_has_stopped(self):
        job = create_platform_job(kind=BACKUP_JOB, payload={}, tenant_schema=SCHEMA)
        self.assertNotContains(self.get("/jobs/"), "may have stopped")
        PlatformJob.objects.filter(pk=job.pk).update(
            created_at=timezone.now() - timedelta(minutes=10)
        )
        self.assertContains(self.get("/jobs/"), "may have stopped")

    def test_job_buttons_only_return_to_this_site(self):
        for target in ("https://evil.example/", "//evil.example/", "javascript:1"):
            job = create_platform_job(kind=BACKUP_JOB, payload={})
            response = self.post(f"/jobs/{job.pk}/cancel/", next=target)
            self.assertEqual(response["Location"], "/jobs/")

    def test_backup_command_failure_carries_its_reason(self):
        command = "tenancy.management.commands.tenant_backup"
        with tempfile.TemporaryDirectory() as folder, patch(
            "django.conf.settings.BASE_DIR", Path(folder)
        ), patch(f"{command}.shutil.which", return_value="pg_dump"), patch(
            f"{command}.subprocess.run",
            return_value=SimpleNamespace(returncode=1, stderr="No space left"),
        ), self.assertRaisesMessage(TenantBackupFailed, "No space left"):
            run_tenant_backup(SCHEMA, operator="test")


class ActivityTests(ConsolePageTestCase):
    def setUp(self):
        super().setUp()
        PlatformAuditLog.objects.all().delete()
        for schema, action, detail, operator in (
            (SCHEMA, "tenant_status", "Activated school.", "ama"),
            ("all", "tax_settings_update", "=cmd|'/c calc'!A1", "kofi"),
            ("gone_school", "tenant_backup", "Backed up.", "system"),
        ):
            PlatformAuditLog.objects.create(
                tenant_schema=schema, action=action, detail=detail, operator=operator
            )

    def test_filters(self):
        today = timezone.localdate().isoformat()
        for query, count in (
            ("", 3),
            (f"school={SCHEMA}", 1),
            ("school=all", 1),
            ("operator=ama", 1),
            ("action=tenant_backup", 1),
            ("q=activated", 1),
            (f"from={today}&to={today}", 3),
            ("to=2020-01-01", 0),
            ("from=nonsense&to=2026-99-99&page=nonsense", 3),
        ):
            with self.subTest(query=query):
                page = self.get(f"/activity/?{query}").context["page"]
                self.assertEqual(page.paginator.count, count)

    def test_download_follows_the_filters_and_is_safe_to_open(self):
        response = self.get("/activity/?format=csv&operator=kofi")
        self.assertIn("attachment", response["Content-Disposition"])
        text = response.content.decode("utf-8-sig")
        self.assertIn("'=cmd|", text)
        self.assertNotIn("Activated school.", text)

    def test_too_large_a_download_is_refused(self):
        with patch("platform_console.views.activity.EXPORT_LIMIT", 2):
            response = self.get("/activity/?format=csv")
        self.assertRedirects(response, "/activity/?")

    def test_pages_keep_the_filters(self):
        PlatformAuditLog.objects.bulk_create(
            PlatformAuditLog(
                tenant_schema=SCHEMA, action="many", detail=f"n{i}", operator="ama"
            )
            for i in range(60)
        )
        page = self.get("/activity/?action=many")
        self.assertContains(page, "?action=many&amp;page=2")
        self.assertEqual(
            len(self.get("/activity/?action=many&page=2").context["page"].object_list),
            10,
        )


class PaymentAndTaxTests(ConsolePageTestCase):
    def setUp(self):
        super().setUp()
        for order, (code, rate) in enumerate((("NHIL", "2.5"), ("VAT", "15"))):
            TaxComponent.objects.update_or_create(
                code=code,
                defaults={
                    "name": code,
                    "rate_percent": Decimal(rate),
                    "display_order": order,
                    "is_active": True,
                },
            )

    def test_payment_totals_and_filters(self):
        invoice = self.invoice()
        record_payment(invoice, amount=Decimal("600"), reference="P-1", method="cash")
        record_payment(invoice, amount=Decimal("100"), reference="P-2", is_refund=True)
        TenantPayment.objects.create(
            tenant=self.tenant,
            amount=Decimal("999"),
            reference="P-3",
            status=TenantPayment.Status.PENDING,
        )
        context = self.get("/billing/payments/").context
        self.assertEqual(context["page"].paginator.count, 3)
        self.assertEqual(
            context["totals"],
            [
                {
                    "currency": "GHS",
                    "received": Decimal("600.00"),
                    "refunded": Decimal("100.00"),
                    "net": Decimal("500.00"),
                }
            ],
        )
        for query, count in (
            ("kind=refund", 1),
            ("method=cash", 1),
            (f"school={SCHEMA}", 3),
            ("q=INV-AUDIT", 2),
            ("school=nowhere", 0),
        ):
            with self.subTest(query=query):
                page = self.get(f"/billing/payments/?{query}").context["page"]
                self.assertEqual(page.paginator.count, count)
        text = self.get("/billing/payments/?format=csv&kind=refund").content.decode()
        self.assertIn(",-100.00,", text)
        self.assertNotIn("P-1", text)

    def tax_data(self, **changes):
        context = self.get("/billing/tax/").context
        formset = context["formset"]
        data = {
            "form-TOTAL_FORMS": len(formset.forms),
            "form-INITIAL_FORMS": len(formset.forms),
            "example_amount": "1000.00",
            "notes": context["form"]["notes"].value(),
        }
        for item in formset.forms:
            component = item.instance
            data[f"{item.prefix}-id"] = component.pk
            data[f"{item.prefix}-name"] = component.name
            data[f"{item.prefix}-rate_percent"] = str(component.rate_percent)
            data[f"{item.prefix}-calculation_mode"] = component.calculation_mode
            if component.is_active:
                data[f"{item.prefix}-is_active"] = "on"
        return {**data, **changes}

    def test_example_is_shown_without_saving(self):
        TaxComponent.objects.update(rate_percent=Decimal("0"))
        first = TaxComponent.objects.order_by("display_order", "code").first()
        response = self.post(
            "/billing/tax/",
            action="preview",
            **self.tax_data(**{"form-0-rate_percent": "10"}, example_amount="200"),
        )
        self.assertEqual(response.context["example"]["tax"], Decimal("20.00"))
        self.assertEqual(response.context["example"]["total"], Decimal("220.00"))
        first.refresh_from_db()
        self.assertEqual(first.rate_percent, Decimal("0"))
        self.assertIsNone(self.last_event("tax_settings_update"))

    def test_save_records_what_changed_and_leaves_old_invoices_alone(self):
        invoice = self.invoice()
        with override_settings(TAXABLE=False):
            self.post(
                "/billing/tax/",
                action="save",
                **self.tax_data(**{"form-0-rate_percent": "7.5"}, is_taxable="on"),
            )
            self.assertContains(
                self.get("/billing/tax/"), "New invoices do not include tax"
            )
        with override_settings(TAXABLE=True):
            self.assertContains(self.get("/billing/tax/"), "New invoices include tax")
        first = TaxComponent.objects.order_by("display_order", "code").first()
        self.assertEqual(first.rate_percent, Decimal("7.500"))
        self.assertTrue(TaxConfiguration.get_current().is_taxable)
        changes = self.last_event("tax_settings_update").metadata["changes"]
        self.assertEqual(set(changes), {first.code, "is_taxable"})
        self.assertEqual(changes[first.code]["rate_percent"]["new"], "7.5")
        invoice.refresh_from_db()
        self.assertEqual(invoice.total_amount, Decimal("1000.00"))

        response = self.post(
            "/billing/tax/", action="save", **self.tax_data(is_taxable="on")
        )
        self.assertIn("Nothing was changed", self.messages_from(response))

    def test_bad_rates_are_refused(self):
        for rate in ("-1", "101", "abc", "NaN"):
            with self.subTest(rate=rate):
                response = self.post(
                    "/billing/tax/",
                    action="save",
                    **self.tax_data(**{"form-0-rate_percent": rate}),
                )
                self.assertContains(response, "Nothing was saved.")
        self.assertIsNone(self.last_event("tax_settings_update"))

    def test_hand_written_request_cannot_add_a_tax(self):
        count = TaxComponent.objects.count()
        self.post(
            "/billing/tax/",
            action="save",
            **self.tax_data(
                **{
                    "form-TOTAL_FORMS": count + 1,
                    f"form-{count}-name": "Extra",
                    f"form-{count}-rate_percent": "50",
                    f"form-{count}-calculation_mode": "exclusive_on_subtotal",
                }
            ),
        )
        self.assertEqual(TaxComponent.objects.count(), count)


@override_settings(
    ALLOWED_HOSTS=["public.example.test"],
    PUBLIC_WEBSITE_DOMAIN="public.example.test",
    ROOT_URLCONF="schoolsystem.urls_public",
    TENANCY_ENABLED=True,
    AUTHENTICATION_BACKENDS=["django.contrib.auth.backends.ModelBackend"],
    MIDDLEWARE=["platform_console.tests.test_api.PublicPlatformAPIMarkerMiddleware"],
)
class BillingRoleAPITests(TestCase):
    def setUp(self):
        activate_public()
        self.tenant = create_public_tenant(
            self, name="North High", schema_name="north_high", is_active=True
        )
        TenantSubscription.objects.create(
            tenant=self.tenant, plan_tier=PlanTier.STARTER
        )
        activate_public()

    def call(self, role, path, **payload):
        user, created = get_user_model().objects.get_or_create(username=role)
        if created:
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        _, token = PlatformAPIToken.issue(user)
        return self.client.post(
            f"/platform-api/v1/{path}",
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_HOST="public.example.test",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )

    def test_api_follows_the_same_billing_rule(self):
        period = {
            "tenant": self.tenant.pk,
            "billing_start": "2026-09-01",
            "billing_end": "2026-12-20",
        }
        self.assertEqual(
            self.call(
                "platform_support", "billing/invoices/generate/", **period
            ).status_code,
            403,
        )
        response = self.call("platform_billing", "billing/invoices/generate/", **period)
        self.assertEqual(response.status_code, 201, response.content)
        base = f"billing/invoices/{TenantInvoice.objects.get().invoice_number}"
        self.assertEqual(
            self.call("platform_billing", f"{base}/issue/").status_code, 200
        )
        payment = {"method": "cash", "payment_ref": "A-1", "amount": "10.00"}
        self.assertEqual(
            self.call("platform_billing", f"{base}/paid/", **payment).status_code, 200
        )
        refund = {**payment, "payment_ref": "A-2", "is_refund": True}
        self.assertEqual(
            self.call("platform_billing", f"{base}/paid/", **refund).status_code, 403
        )
        self.assertEqual(
            self.call("platform_billing", f"{base}/cancel/").status_code, 403
        )
        self.assertEqual(
            self.call("platform_owner", f"{base}/paid/", **refund).status_code, 200
        )

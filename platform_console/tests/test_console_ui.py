"""The console works the same way on every page and offers only what a person can do."""
from datetime import date, timedelta
from decimal import Decimal
from html.parser import HTMLParser
from unittest.mock import patch
from urllib.parse import urljoin, urlsplit

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from platform_console.tests.test_console_audit import SCHEMA, SCHOOL_URL
from platform_console.tests.test_console_pages import ConsolePageTestCase
from tenancy.models import (
    Domain,
    HelpArticle,
    InvoiceStatus,
    OnboardingSession,
    OnboardingStatus,
    PlanTier,
    PlatformJob,
    PlatformJobStatus,
    ProfessionalServiceItem,
    SubscriptionPackageConfig,
    SupportTicket,
    Tenant,
    TenantCapacityException,
    TenantInvoice,
    TenantSubscription,
)
from tenancy.services.capacity import grant_capacity_exception
from tenancy.services.jobs import BACKUP_JOB, create_platform_job
from tenancy.services.support_access import generate_support_token
from website.models import DemoRequest

MANY = 210


class Page(HTMLParser):
    """What a person meets on a page: links, forms, boxes, headings and windows."""

    def __init__(self, response):
        super().__init__()
        self.links, self.forms, self.controls, self.opens = [], [], [], []
        self.ids, self.labels, self.classes, self.titles = [], set(), [], 0
        self.auto_open, self._label, self._off = [], 0, []
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if tag == "a" and "href" in attrs:
            self.links.append(attrs["href"])
        elif tag == "form":
            self.forms.append({**attrs, "hidden": {}, "can_send": False})
        elif tag == "label":
            self._label += 1
            self.labels.add(attrs.get("for"))
        elif tag in {"input", "select", "textarea"}:
            if attrs.get("type") == "hidden" and self.forms:
                self.forms[-1]["hidden"][attrs.get("name")] = attrs.get("value") or ""
            if attrs.get("type") != "hidden":
                self.controls.append((attrs, self._label > 0))
        elif tag == "fieldset":
            self._off.append("disabled" in attrs)
        elif tag == "button":
            # Buttons inside a form without a type also send it.
            if self.forms and attrs.get("type") != "button" and not any(self._off):
                self.forms[-1]["can_send"] = True
        elif tag == "table":
            self.classes.append(attrs.get("class") or "")
        elif tag == "h1":
            self.titles += 1
        elif tag == "dialog" and "data-modal-auto-open" in attrs:
            self.auto_open.append(attrs.get("id"))
        if "data-modal-open" in attrs:
            self.opens.append(attrs["data-modal-open"])

    def handle_endtag(self, tag):
        if tag == "label":
            self._label -= 1
        elif tag == "fieldset":
            self._off.pop()


class ConsoleUITestCase(ConsolePageTestCase):
    def fill(self):
        """One of everything, so every page and button has something to show."""
        Domain.objects.create(
            tenant=self.tenant, domain="main.example.test", is_verified=True
        )
        Domain.objects.create(
            tenant=self.tenant,
            domain="old.example.test",
            is_primary=False,
            is_verified=True,
        )
        for number, status in enumerate(InvoiceStatus.values):
            self.invoice(
                invoice_number=f"INV-UI-{number}",
                status=status,
                billing_period_start=date(2020 + number, 1, 1),
                billing_period_end=date(2020 + number, 4, 1),
            )
        SupportTicket.objects.create(tenant=self.tenant, subject="No SMS")
        HelpArticle.objects.create(title="Sign in", slug="sign-in", body="Open it.")
        generate_support_token(
            self.tenant, ttl_hours=1, reason="Checking", operator="audit-owner"
        )
        grant_capacity_exception(
            self.tenant,
            dimension="students",
            extra_allowance=5,
            ends_at=timezone.localdate() + timedelta(days=9),
            reason="Late batch",
            approved_by="audit-owner",
        )
        for status in PlatformJobStatus.values:
            job = create_platform_job(
                kind=BACKUP_JOB, payload={}, tenant_schema=SCHEMA
            )
            PlatformJob.objects.filter(pk=job.pk).update(status=status)
        for step, status in (
            (1, OnboardingStatus.DRAFT),
            (3, OnboardingStatus.DRAFT),
            (5, OnboardingStatus.READY),
        ):
            OnboardingSession.objects.create(
                operator="audit-owner",
                status=status,
                current_step=step,
                completed_step=step - 1,
                step_data={
                    "school_name": f"Setup {step}",
                    "schema_name": f"setup_{step}",
                    "domain": f"setup{step}.example.test",
                    "enabled_levels": ["SHS"],
                    "residency_mode": "day",
                },
            )

    def visit_everything(self, client):
        """Follow every link this person is shown, starting from the overview."""
        waiting, pages = ["/"], {}
        while waiting:
            path = waiting.pop()
            if path in pages:
                continue
            response = client.get(path)
            is_page = response.get("Content-Type", "").startswith("text/html")
            if response.status_code != 200 or not is_page:
                pages[path] = (response, None)
                if response.status_code == 302:
                    waiting.append(urljoin(path, response["Location"]))
                continue
            page = Page(response)
            pages[path] = (response, page)
            for link in page.links:
                target = urlsplit(urljoin(path, link))
                if target.scheme or target.netloc or link.startswith("#"):
                    continue
                address = target.path + (f"?{target.query}" if target.query else "")
                if address not in pages:
                    waiting.append(address)
        return pages


class EveryPageTests(ConsoleUITestCase):
    def test_no_visible_link_or_button_is_refused(self):
        self.fill()
        people = {"owner": self.owner, "billing": self.billing, "support": self.support}
        for name, user in people.items():
            client = self.client_for(user)
            pages = self.visit_everything(client)
            self.assertGreater(len(pages), 50)
            actions = {}
            for path, (response, page) in pages.items():
                with self.subTest(user=name, path=path):
                    self.assertIn(response.status_code, {200, 302})
                if page is None:
                    continue
                for form in page.forms:
                    if form.get("method") == "post" and form["can_send"]:
                        actions[form.get("action") or path] = form["hidden"]
            del actions["/logout/"]
            for action, hidden in actions.items():
                # Undone at once, so one button does not take away the next.
                with self.subTest(user=name, button=action), transaction.atomic():
                    response = client.post(action, hidden)
                    transaction.set_rollback(True)
                    self.assertIn(response.status_code, {200, 302})

    def test_every_page_is_built_the_same_way(self):
        self.fill()
        for path, (_, page) in self.visit_everything(self.client_for(self.owner)).items():
            if page is None:
                continue
            with self.subTest(path=path):
                self.assertEqual(page.titles, 1, "one main heading")
                repeated = {item for item in page.ids if page.ids.count(item) > 1}
                self.assertEqual(repeated, set())
                self.assertEqual(set(page.opens) - set(page.ids), set())
                for attrs, inside_label in page.controls:
                    self.assertTrue(
                        inside_label
                        or attrs.get("id") in page.labels
                        or attrs.get("aria-label"),
                        f"no label for {attrs}",
                    )
                for form in page.forms:
                    if form.get("method") == "post":
                        self.assertIn("data-lock-submit", form)
                for classes in page.classes:
                    self.assertIn("stack-table", classes)

    def test_addresses_that_only_receive_a_form_lead_back_to_their_page(self):
        invoice = self.invoice()
        for path, page in {
            "/billing/generate/": "/billing/",
            f"/billing/invoices/{invoice.invoice_number}/paid/": (
                f"/billing/invoices/{invoice.invoice_number}/"
            ),
            "/billing/sms-pricing/": "/billing/rates/",
            "/billing/fx-rate/": "/billing/rates/",
            "/billing/whatsapp-config/": "/billing/rates/",
            f"{SCHOOL_URL}domains/add/": f"{SCHOOL_URL}?tab=domains",
            f"{SCHOOL_URL}domains/remove/": f"{SCHOOL_URL}?tab=domains",
            f"{SCHOOL_URL}status/": f"{SCHOOL_URL}?tab=overview",
            f"{SCHOOL_URL}features/": f"{SCHOOL_URL}?tab=features",
            f"{SCHOOL_URL}subscription/": f"{SCHOOL_URL}?tab=plan",
            f"{SCHOOL_URL}subscription/state/": f"{SCHOOL_URL}?tab=plan",
            f"{SCHOOL_URL}sms-topup/": f"{SCHOOL_URL}?tab=plan",
            f"/enquiries/{self.enquiry.pk}/notes/": f"/enquiries/{self.enquiry.pk}/",
        }.items():
            with self.subTest(path=path):
                response = self.get(path)
                self.assertRedirects(response, page, fetch_redirect_response=False)
                self.assertEqual(self.get(page).status_code, 200)


class RefusedTests(ConsoleUITestCase):
    def test_refused_page_says_who_can_do_it_and_leads_back(self):
        client = self.client_for(self.support)
        for response in (
            client.get("/operators/"),
            client.get("/onboarding/new/"),
            client.post("/billing/tax/"),
        ):
            self.assertContains(
                response, "Only a platform owner can do this.", status_code=403
            )
            self.assertContains(response, 'href="/"', status_code=403)
            self.assertContains(response, "main-navigation", status_code=403)

    def test_account_without_a_role_sees_no_console(self):
        stranger = get_user_model().objects.create_user(
            username="stranger", password=self.password
        )
        response = self.client_for(stranger).get("/schools/")
        self.assertContains(response, "has not been given access", status_code=403)
        self.assertNotContains(response, "main-navigation", status_code=403)

    def test_others_read_the_features_a_school_has(self):
        for user in (self.billing, self.support):
            page = self.client_for(user).get(f"{SCHOOL_URL}?tab=features")
            self.assertContains(page, "Only a platform owner can change these.")
            self.assertNotContains(page, 'name="boolean_features"')
            self.assertContains(page, "Staff who can sign in")

    def test_others_look_at_a_setup_without_changing_it(self):
        session = OnboardingSession.objects.create(operator="audit-owner")
        page = self.client_for(self.billing).get(f"/onboarding/{session.pk}/")
        self.assertContains(page, "Only a platform owner can change it.")
        self.assertNotContains(page, "Save and continue")
        self.assertNotContains(
            self.client_for(self.billing).get("/onboarding/"), "/onboarding/new/"
        )


class FailedFormTests(ConsoleUITestCase):
    def failed(self, url, *, shows, keeps, window=None, **data):
        """Send a form with a mistake; the page returns with what was typed."""
        response = self.post(url, **data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, shows)
        for text in keeps:
            self.assertContains(response, text)
        if window:
            self.assertEqual(Page(response).auto_open, [window])
        return response

    def test_new_invoice(self):
        self.failed(
            "/billing/generate/",
            tenant=self.tenant.pk,
            billing_start="2026-12-20",
            billing_end="2026-09-01",
            due_date="2026-12-31",
            shows="The end date must be on or after the start date.",
            keeps=['value="2026-12-31"', f'value="{self.tenant.pk}" selected'],
            window="generate-invoice-dialog",
        )

    def test_same_period_twice(self):
        self.invoice()
        self.failed(
            "/billing/generate/",
            tenant=self.tenant.pk,
            billing_start="2026-09-01",
            billing_end="2026-12-20",
            shows="already exists for period",
            keeps=['value="2026-12-20"'],
            window="generate-invoice-dialog",
        )

    def test_payment(self):
        invoice = self.invoice()
        url = f"/billing/invoices/{invoice.invoice_number}/paid/"
        self.failed(
            url,
            method="bank_transfer",
            payment_ref="SLIP-9",
            amount="-5",
            shows="Nothing was saved.",
            keeps=['value="SLIP-9"', 'value="-5"'],
            window="mark-paid-dialog",
        )
        self.client.force_login(self.billing)
        page = self.failed(
            url,
            method="bank_transfer",
            payment_ref="SLIP-9",
            amount="-5",
            shows="Nothing was saved.",
            keeps=['value="SLIP-9"'],
            window="mark-paid-dialog",
        )
        self.assertNotContains(page, "This is a refund")

    def test_payment_on_an_invoice_paid_meanwhile(self):
        invoice = self.invoice(status=InvoiceStatus.CANCELLED)
        self.client.force_login(self.billing)
        response = self.post(
            f"/billing/invoices/{invoice.invoice_number}/paid/",
            method="manual",
            payment_ref="LATE-1",
            amount="10",
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "mark-paid-dialog")
        self.assertContains(response, 'role="alert"')

    def test_rate_card_forms(self):
        package = SubscriptionPackageConfig.objects.get_or_create(
            plan_tier=PlanTier.STARTER,
            defaults={
                "name": "Starter",
                "monthly_price": 350,
                "termly_price": 900,
                "annual_price": 2565,
            },
        )[0]
        self.failed(
            "/billing/rates/",
            package_tier="starter",
            base_student_capacity="600",
            base_staff_capacity="45",
            monthly_price="-4",
            termly_price="987.65",
            annual_price="2850",
            shows=f"The {package.name} package was not saved.",
            keeps=['value="987.65"', 'value="-4"'],
        )
        self.failed(
            "/billing/sms-pricing/",
            provider_unit_cost="0",
            markup_percent="37",
            shows="Nothing was saved.",
            keeps=['value="37"'],
            window="sms-pricing-dialog",
        )
        self.failed(
            "/billing/fx-rate/",
            currency="USD",
            ghs_per_unit="0",
            source="Market board",
            shows="Nothing was saved.",
            keeps=['value="Market board"'],
            window="whatsapp-rates-dialog",
        )
        self.failed(
            "/billing/whatsapp-config/",
            markup_percent="",
            provider_rate_currency="EUR",
            shows="Nothing was saved.",
            keeps=["EUR"],
            window="whatsapp-rates-dialog",
        )

    def test_school_plan_forms(self):
        self.failed(
            f"{SCHOOL_URL}sms-topup/",
            reference="MOMO-7",
            shows="Nothing was saved.",
            keeps=['value="MOMO-7"'],
        )
        self.failed(
            f"{SCHOOL_URL}capacity-exception/",
            dimension="staff",
            extra_allowance="12",
            ends_at="2020-01-01",
            reason="Exam help",
            shows="Nothing was saved.",
            keeps=['value="Exam help"', 'value="12"', 'value="2020-01-01"'],
        )
        self.failed(
            f"{SCHOOL_URL}services/add/",
            service_type="onsite_training",
            description="Two days on site",
            quantity="0",
            unit_price="100",
            shows="Nothing was saved.",
            keeps=['value="Two days on site"'],
        )
        self.assertFalse(TenantCapacityException.objects.exists())
        self.assertFalse(ProfessionalServiceItem.objects.exists())

    def test_school_windows(self):
        main = Domain.objects.create(
            tenant=self.tenant, domain="main.example.test", is_verified=True
        )
        extra = Domain.objects.create(
            tenant=self.tenant,
            domain="extra.example.test",
            is_primary=False,
            is_verified=True,
        )
        self.failed(
            f"{SCHOOL_URL}domains/add/",
            domain=main.domain,
            confirmed="on",
            shows="Nothing was saved.",
            keeps=[f'value="{main.domain}"'],
            window="add-domain-dialog",
        )
        self.failed(
            f"{SCHOOL_URL}domains/remove/",
            domain_id=extra.pk,
            confirmation="extra",
            shows="Nothing was changed.",
            keeps=['value="extra"', f'value="{extra.pk}"', extra.domain],
            window="remove-domain-dialog",
        )
        self.failed(
            f"{SCHOOL_URL}status/",
            is_active="true",
            schema_confirmation="audit",
            shows="Type audit_school exactly as shown.",
            keeps=['value="audit"'],
            window="toggle-status-dialog",
        )
        self.post(f"{SCHOOL_URL}subscription/state/", change="cancel", reason="Closed")
        yesterday = (timezone.localdate() - timedelta(days=1)).isoformat()
        self.failed(
            f"{SCHOOL_URL}subscription/state/",
            change="restart",
            end_date=yesterday,
            shows="has not passed",
            keeps=[f'value="{yesterday}"'],
            window="subscription-restart-dialog",
        )

    def test_feature_dates(self):
        page = self.failed(
            f"{SCHOOL_URL}features/",
            boolean_features=["student_identity"],
            starts_at="2026-12-20",
            expires_at="2026-12-01",
            max_students="321",
            shows="The last day must be on or after the first day.",
            keeps=['value="321"', 'value="2026-12-20"'],
        )
        self.assertContains(page, "Nothing was saved.")

    def test_support_and_enquiry_forms(self):
        self.failed(
            "/support/",
            tenant=self.tenant.pk,
            subject="",
            requester_name="Kofi Helper",
            shows="Nothing was saved.",
            keeps=['value="Kofi Helper"'],
            window="create-ticket-dialog",
        )
        self.failed(
            "/support/articles/new/",
            title="",
            slug="how-to",
            body="Keep this text",
            shows="Nothing was saved.",
            keeps=["Keep this text"],
        )
        self.failed(
            f"/enquiries/{self.enquiry.pk}/notes/",
            note="",
            shows="Write a note first.",
            keeps=[],
        )

    def test_first_setup_step(self):
        self.failed(
            "/onboarding/new/",
            step="1",
            school_name="Kept High",
            schema_name="kept_high",
            domain="kept.example.test",
            shows="Choose at least one school level.",
            keeps=['value="Kept High"', "Check who owns the domain"],
        )

    def test_problems_stay_on_the_page(self):
        response = self.client.post(
            "/support/access/",
            {"action": "revoke", "tenant": "999999", "reason": "x"},
            follow=True,
            HTTP_HOST="platform.example.test",
        )
        main = response.content.decode().split('id="main-content"')[1]
        self.assertIn("That school was not found.", main)
        self.assertIn('role="alert"', main)


class RevokeTests(ConsoleUITestCase):
    def test_revoke_ends_the_token_of_the_named_school(self):
        generate_support_token(
            self.tenant, ttl_hours=1, reason="Checking", operator="audit-owner"
        )
        self.client.force_login(self.support)
        self.assertContains(self.get("/support/access/"), self.tenant.name)
        response = self.post(
            "/support/access/", action="revoke", tenant=self.tenant.pk, reason="Done"
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("Audit School", self.messages_from(response))
        subscription = TenantSubscription.objects.get(tenant=self.tenant)
        self.assertEqual(subscription.support_token_hash, "")


class LongListTests(ConsoleUITestCase):
    def walk(self, url):
        """Open every page of a list and return each row's address."""
        found, number = [], 1
        while True:
            response = self.get(f"{url}{'&' if '?' in url else '?'}page={number}")
            page = response.context["page"]
            found.extend(page.object_list)
            if not page.has_next():
                return found
            self.assertContains(response, "Next")
            number += 1

    def test_invoices(self):
        TenantInvoice.objects.bulk_create(
            TenantInvoice(
                tenant=self.tenant,
                invoice_number=f"INV-MANY-{number:03}",
                status=InvoiceStatus.OVERDUE if number % 3 else InvoiceStatus.PAID,
                billing_period_start=date(2000, 1, 1) + timedelta(days=number),
                billing_period_end=date(2000, 1, 1) + timedelta(days=number),
                total_amount=Decimal("10"),
            )
            for number in range(MANY)
        )
        self.assertEqual(len({row.pk for row in self.walk("/billing/")}), MANY)
        self.assertEqual(len(self.walk("/billing/?status=unpaid")), 140)
        self.assertEqual(
            [row.invoice_number for row in self.walk("/billing/?q=many-207")],
            ["INV-MANY-207"],
        )
        self.assertEqual(len(self.walk("/billing/?q=audit&status=paid")), 70)
        page = self.get("/billing/?q=audit&status=paid")
        self.assertContains(page, "q=audit&amp;status=paid&amp;page=2")
        self.assertContains(page, ">Clear</a>")
        self.assertContains(self.get("/billing/?q=zzz"), "No invoices match.")

    def test_tickets(self):
        SupportTicket.objects.bulk_create(
            SupportTicket(
                tenant=self.tenant,
                subject=f"Question {number:03}",
                requester_name="Esi" if number == 5 else "",
                status="closed" if number % 2 else "open",
            )
            for number in range(MANY)
        )
        self.assertEqual(len({row.pk for row in self.walk("/support/")}), MANY)
        self.assertEqual(len(self.walk("/support/?status=unfinished")), 105)
        self.assertEqual(
            [row.subject for row in self.walk("/support/?q=esi")], ["Question 005"]
        )

    def test_schools(self):
        Tenant.objects.bulk_create(
            Tenant(
                name=f"School {number:03}",
                schema_name=f"many_{number:03}",
                is_active=bool(number % 2),
            )
            for number in range(MANY)
        )
        TenantSubscription.objects.create(
            tenant=Tenant.objects.get(schema_name="many_007"), plan_tier=PlanTier.PREMIUM
        )
        with patch("tenancy.services.tenants.get_tenant_student_count", return_value=1):
            names = {row["schema_name"] for row in self.walk("/schools/")}
            self.assertEqual(len(names), MANY + 1)
            self.assertEqual(len(self.walk("/schools/?status=active")), 105)
            self.assertEqual(
                {row["schema_name"] for row in self.walk("/schools/?plan=paid")},
                {SCHEMA, "many_007"},
            )
            page = self.get("/schools/?q=many_20")
            self.assertContains(page, "many_209")
            self.assertContains(page, ">Clear</a>")

    def test_setups(self):
        OnboardingSession.objects.bulk_create(
            OnboardingSession(
                status=OnboardingStatus.COMPLETED if number < 12 else "draft",
                step_data={"school_name": f"Setup {number:03}"},
            )
            for number in range(MANY)
        )
        page = self.get("/onboarding/")
        self.assertEqual(len(page.context["finished_sessions"]), 10)
        self.assertEqual(len(page.context["columns"][0]["sessions"]), MANY - 12)
        self.assertContains(page, "Show all 12")
        page = self.get("/onboarding/?finished=all")
        self.assertEqual(len(page.context["finished_sessions"]), 12)
        self.assertNotContains(page, "Show all")


class OverviewTests(ConsoleUITestCase):
    def test_each_number_matches_the_list_it_opens(self):
        self.fill()
        page = self.get("/")
        needs = {item["label"]: item for item in page.context["needs_attention"]}
        self.assertEqual(
            set(needs), {"overdue invoice", "failed job", "open ticket", "new enquiry"}
        )
        for item in needs.values():
            with self.subTest(url=item["url"]):
                self.assertContains(page, f'href="{item["url"]}"')
                rows = self.get(item["url"]).context["page"].paginator.count
                self.assertEqual(rows, item["count"])
        for url, name in {
            "/schools/": "total_tenant_count",
            "/schools/?status=inactive": "inactive_tenant_count",
            "/schools/?plan=paid": "paid_subscription_count",
            "/schools/?plan=free": "free_subscription_count",
            "/billing/?status=unpaid": "open_invoice_count",
        }.items():
            with self.subTest(url=url):
                self.assertContains(page, f'href="{url}"')
                rows = self.get(url).context["page"].paginator.count
                self.assertEqual(rows, page.context[name])

    def test_quiet_day(self):
        DemoRequest.objects.all().delete()
        self.assertContains(self.get("/"), "Nothing is waiting for you.")


class PlanLinkTests(ConsoleUITestCase):
    def test_change_plan_opens_the_editor_without_changing_anything(self):
        link = f"{SCHOOL_URL}?tab=plan&amp;edit=1#edit-subscription"
        self.assertContains(self.get("/billing/rates/"), link)
        self.assertNotContains(
            self.client_for(self.billing).get("/billing/rates/"), "edit-subscription"
        )
        self.assertRegex(
            self.get(f"{SCHOOL_URL}?tab=plan&edit=1").content.decode(),
            r'<details id="edit-subscription"[^>]* open>',
        )
        self.assertEqual(self.reload().plan_tier, PlanTier.STARTER)

    def test_only_owners_can_edit_package_prices(self):
        page = self.client_for(self.billing).get("/billing/rates/")
        for form in page.context["package_forms"]:
            self.assertTrue(all(field.disabled for field in form.fields.values()))
        self.assertNotContains(page, 'name="package_tier"')

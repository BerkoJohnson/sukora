"""Tests for mobile money payments through Paystack (D53). No network is used."""

import hashlib
import hmac
import json
import os
from decimal import Decimal
from unittest import mock

import requests
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.urls import reverse

from core.api.tests.factories import create_school, create_staff, create_student
from core.models import (
    AcademicTerm,
    Guardian,
    SchoolConfiguration,
    SMSConfiguration,
    StaffRole,
    Student,
)
from finance import online, services
from finance.models import OnlinePayment, Payment

LIVE_KEY = "sk_live_not_a_real_key"
PHONE = "+233244000222"


class Answer:
    """What Paystack would send back."""

    def __init__(self, data=None, *, ok=True, status_code=200):
        self.ok = ok
        self.status_code = status_code
        self._body = {"status": ok, "data": data}

    def json(self):
        return self._body


class OnlinePaymentTestCase(TestCase):
    key = LIVE_KEY

    @classmethod
    def setUpTestData(cls):
        create_school()
        SchoolConfiguration.objects.update_or_create(
            pk=1, defaults={"parent_sign_in_enabled": True}
        )
        cls.parent = Guardian.objects.create(full_name="Esi Boah", phone_number=PHONE)
        cls.child = create_student("OP-1", full_name="Kwame Boah")
        Student.objects.filter(pk=cls.child.pk).update(guardian=cls.parent)
        cls.child.refresh_from_db()
        cls.bursar = create_staff("op-bursar", role=StaffRole.BURSAR)
        cls.admin = create_staff("op-admin", role=StaffRole.ADMIN)
        services.record_opening_balance(
            cls.child,
            Decimal("500.00"),
            term=AcademicTerm.objects.get(is_current=True),
            actor=cls.admin,
        )

    def setUp(self):
        cache.clear()
        env = mock.patch.dict(os.environ, {online.env_name(): self.key})
        env.start()
        self.addCleanup(env.stop)
        sms = mock.patch.object(SMSConfiguration, "is_enabled", return_value=True)
        sms.start()
        self.addCleanup(sms.stop)
        call = mock.patch("finance.online.requests.request")
        self.paystack = call.start()
        self.addCleanup(call.stop)
        self.paystack.return_value = Answer(
            {"authorization_url": "https://checkout.paystack.com/abc"}
        )

    def sign_in(self):
        session = self.client.session
        session["parent_portal_phone"] = {
            "phone": PHONE,
            "schema": getattr(connection, "schema_name", "") or "",
        }
        session.save()

    def start(self, amount="200"):
        return online.start(
            self.child,
            amount,
            phone=PHONE,
            host="school.example.org",
            callback_url="https://school.example.org/parents/pay/done/",
        )[0]

    def verified(self, payment, **changes):
        data = {
            "status": "success",
            "reference": payment.reference,
            "amount": int(payment.amount * 100),
            "currency": "GHS",
            "domain": "live",
        }
        data.update(changes)
        self.paystack.return_value = Answer(data)

    def owing(self):
        return services.account_for(self.child).owing


class StartTests(OnlinePaymentTestCase):
    def test_paystack_is_asked_for_the_amount_in_pesewas(self):
        payment = self.start("150.50")

        method, url = self.paystack.call_args.args
        sent = self.paystack.call_args.kwargs["json"]
        self.assertEqual((method, url), ("POST", f"{online.API_URL}/transaction/initialize"))
        self.assertEqual(sent["amount"], 15050)
        self.assertEqual(sent["currency"], "GHS")
        self.assertEqual(sent["channels"], ["mobile_money"])
        self.assertEqual(sent["reference"], payment.reference)
        self.assertNotIn(PHONE, json.dumps(sent))
        self.assertNotIn("Kwame", json.dumps(sent))

    def test_amounts_outside_what_is_owed_are_refused(self):
        for amount in ("0", "-5", "abc", "NaN", "1.005", "500.01"):
            with self.subTest(amount):
                with self.assertRaises(online.ValidationError):
                    self.start(amount)
        self.assertFalse(OnlinePayment.objects.exists())

    def test_nothing_is_paid_when_paystack_cannot_be_reached(self):
        self.paystack.side_effect = requests.ConnectionError

        with self.assertRaises(online.ValidationError):
            self.start()

        self.assertEqual(OnlinePayment.objects.get().status, "failed")
        self.assertEqual(self.owing(), Decimal("500.00"))

    def test_a_checkout_address_that_is_not_paystack_is_refused(self):
        self.paystack.return_value = Answer(
            {"authorization_url": "https://paystack.com.evil.test/pay"}
        )

        with self.assertRaises(online.ValidationError):
            self.start()


class ConfirmTests(OnlinePaymentTestCase):
    def test_confirmed_money_is_entered_once(self):
        payment = self.start()
        self.verified(payment)

        online.confirm(payment)
        online.confirm(OnlinePayment.objects.get())

        row = OnlinePayment.objects.get()
        self.assertEqual(row.status, "paid")
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(row.payment.method, "mobile_money")
        self.assertEqual(row.payment.reference, payment.reference)
        self.assertEqual(self.owing(), Decimal("300.00"))

    def test_a_wrong_amount_or_currency_is_held_for_checking(self):
        payment = self.start("100")
        for changes in ({"amount": 9999}, {"currency": "NGN"}, {"reference": "x"}):
            with self.subTest(changes):
                self.verified(payment, **changes)

                self.assertEqual(online.confirm(payment).status, "review")

        self.assertFalse(Payment.objects.exists())

    def test_a_fee_added_on_top_still_counts_the_amount_asked(self):
        payment = self.start("100")
        self.verified(payment, amount=10200, requested_amount=10000)

        self.assertEqual(online.confirm(payment).status, "paid")
        self.assertEqual(Payment.objects.get().amount, Decimal("100.00"))

    def test_unfinished_and_failed_payments_change_nothing(self):
        payment = self.start()
        for provider, expected in (("abandoned", "pending"), ("failed", "failed")):
            with self.subTest(provider):
                self.verified(payment, status=provider)
                self.assertEqual(online.confirm(payment).status, expected)
        self.assertFalse(Payment.objects.exists())


class TestKeyTests(OnlinePaymentTestCase):
    key = "sk_test_not_a_real_key"

    def test_test_money_never_reaches_the_books(self):
        payment = self.start()
        self.verified(payment, domain="test")

        self.assertEqual(online.confirm(payment).status, "test")
        self.assertFalse(Payment.objects.exists())
        self.assertEqual(self.owing(), Decimal("500.00"))


class NoticeTests(OnlinePaymentTestCase):
    def notify(self, payment, *, signature=None, event="charge.success"):
        body = json.dumps(
            {"event": event, "data": {"reference": payment.reference}}
        ).encode()
        if signature is None:
            signature = hmac.new(LIVE_KEY.encode(), body, hashlib.sha512).hexdigest()
        return self.client_class(enforce_csrf_checks=True).post(
            reverse("core:paystack_webhook"),
            body,
            content_type="application/json",
            HTTP_X_PAYSTACK_SIGNATURE=signature,
        )

    def test_a_signed_notice_is_checked_with_paystack_then_recorded(self):
        payment = self.start()
        self.verified(payment)

        self.assertEqual(self.notify(payment).status_code, 200)

        self.assertEqual(self.paystack.call_args.args[0], "GET")
        self.assertEqual(Payment.objects.count(), 1)

    def test_a_notice_without_the_right_signature_does_nothing(self):
        payment = self.start()
        self.verified(payment)

        self.assertEqual(self.notify(payment, signature="0" * 128).status_code, 401)
        self.assertFalse(Payment.objects.exists())

    def test_a_notice_is_not_believed_when_paystack_disagrees(self):
        payment = self.start()
        self.verified(payment, status="abandoned")

        self.notify(payment)

        self.assertFalse(Payment.objects.exists())

    def test_paystack_is_asked_to_send_again_when_it_cannot_be_checked(self):
        payment = self.start()
        self.paystack.side_effect = requests.ConnectionError

        self.assertEqual(self.notify(payment).status_code, 503)

    def test_a_school_without_a_key_has_no_webhook(self):
        payment = self.start()
        with mock.patch.dict(os.environ, {online.env_name(): ""}):
            self.assertEqual(self.notify(payment).status_code, 404)


class PageTests(OnlinePaymentTestCase):
    def test_a_parent_pays_for_their_own_child_only(self):
        self.sign_in()
        home = self.client.get(reverse("core:parent_home"))
        self.assertContains(home, "Pay by mobile money")

        response = self.client.post(
            reverse("core:parent_pay", args=[self.child.pk]), {"amount": "50"}
        )
        self.assertContains(response, "https://checkout.paystack.com/abc")

        stranger = create_student("OP-2", full_name="Other Child")
        response = self.client.post(
            reverse("core:parent_pay", args=[stranger.pk]), {"amount": "50"}
        )
        self.assertEqual(response.status_code, 404)

    def test_paying_needs_a_signed_in_parent(self):
        response = self.client.post(
            reverse("core:parent_pay", args=[self.child.pk]), {"amount": "50"}
        )

        self.assertRedirects(
            response, reverse("core:parent_sign_in"), fetch_redirect_response=False
        )
        self.assertFalse(OnlinePayment.objects.exists())

    def test_coming_back_from_paystack_shows_the_receipt_not_the_child(self):
        payment = self.start()
        self.verified(payment)

        response = self.client.get(
            reverse("core:parent_pay_done"), {"reference": payment.reference}
        )

        self.assertContains(response, "Payment received")
        self.assertNotContains(response, "Kwame")

    def test_finance_staff_see_the_list_and_check_a_payment(self):
        payment = self.start()
        self.verified(payment)
        self.client.force_login(self.bursar)
        self.assertContains(
            self.client.get(reverse("finance:fees_online")), payment.reference
        )

        self.client.post(reverse("finance:fees_online_check", args=[payment.pk]))

        self.assertEqual(OnlinePayment.objects.get().status, "paid")

    def test_other_staff_cannot_see_online_payments(self):
        self.client.force_login(create_staff("op-teacher", role=StaffRole.TEACHER))

        response = self.client.get(reverse("finance:fees_online"))

        self.assertNotEqual(response.status_code, 200)

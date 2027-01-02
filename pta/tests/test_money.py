"""Dues, receipts, spending, approvals and corrections."""

import io
import tempfile
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from core.models import Student
from pta.forms import SpendingForm
from pta.models import (
    PtaCharge,
    PtaDue,
    PtaReceipt,
    PtaRequest,
    PtaSpending,
    PtaTransfer,
)
from pta.services import approvals, money, officers

from . import BANK, CASH, MOMO, Kind, Payer, Position, PtaTestCase

MOMO_DETAILS = {"network": "mtn", "payer_phone": "0241234567"}


def photo(image_format="JPEG", name="receipt.jpg"):
    data = io.BytesIO()
    Image.new("RGB", (20, 20), "white").save(data, image_format)
    return SimpleUploadedFile(name, data.getvalue())


class DuesTests(PtaTestCase):
    def test_nobody_is_asked_to_pay_before_the_chairman_approves(self):
        due = self.propose()
        self.assertFalse(PtaCharge.objects.exists())
        approvals.approve_due(due, chairman=self.chairman)
        self.assertEqual(PtaCharge.objects.count(), 3)
        with self.assertRaisesMessage(ValidationError, "already been decided"):
            approvals.approve_due(due, chairman=self.chairman)

    def test_a_form_1_due_never_reaches_form_3(self):
        due = self.open_due(form_codes=["SHS1"])
        self.assertEqual(
            set(due.charges.values_list("student_name", flat=True)),
            {"Ama Mensah", "Kojo Alone"},
        )
        self.make_student("PTA-4", "Late Three", class_group=self.form_3)
        self.make_student("PTA-5", "Late One")
        added = money.add_new_students(due, treasurer=self.treasurer)
        self.assertEqual(added, 1)
        self.assertFalse(due.charges.filter(student_name="Late Three").exists())
        self.assertEqual(money.add_new_students(due, treasurer=self.treasurer), 0)

    def test_last_years_form_1_due_is_not_offered_to_this_years_form_1(self):
        due = self.open_due(form_codes=["SHS1"])
        everyone = self.open_due(title="Gate")
        last_year = timezone.now() - timedelta(days=200)
        PtaDue.objects.update(decided_at=last_year)
        self.make_student("PTA-7", "New Form One")
        for old, expected in ((due, 0), (everyone, 1)):
            old.refresh_from_db()
            self.assertEqual(len(money.missing_students(old)), expected)

    def test_children_of_one_parent_each_have_their_own_due(self):
        self.make_student("PTA-6", "Abena Mensah", guardian=self.parent)
        self.open_due()
        children = PtaCharge.objects.filter(student__guardian=self.parent)
        self.assertEqual([c.amount for c in children], [Decimal("100.00")] * 2)

    def test_the_form_page_sends_the_chosen_forms(self):
        self.sign_in(self.treasurer)
        url = reverse("pta:pta_due_create")
        data = {
            "title": "Gate", "amount": "20", "everyone": "no",
            "agreed_on": self.today.isoformat(),
        }
        self.assertContains(self.client.post(url, data), "Choose at least one form.")
        self.client.post(url, {**data, "form_codes": ["SHS1", "SHS2"]})
        self.assertEqual(PtaDue.objects.get().form_codes, ["SHS1", "SHS2"])

    def test_a_student_who_is_removed_keeps_their_pta_records(self):
        self.open_due()
        self.pay(self.ama, "40.00")
        Student.all_objects.filter(pk=self.ama.pk).delete()
        charge = PtaCharge.objects.get(student_name="Ama Mensah")
        self.assertEqual(money.with_payments([charge])[0].paid, Decimal("40.00"))


class PaymentTests(PtaTestCase):
    def setUp(self):
        super().setUp()
        self.due = self.open_due()

    def test_a_student_with_no_parent_can_pay(self):
        self.sign_in(self.treasurer)
        charge = self.charge(self.kojo)
        url = reverse("pta:pta_dues_payment", args=[charge.pk])
        self.assertContains(self.client.get(url), "No parent linked")
        response = self.client.post(
            url,
            {
                "amount": "100", "paid_on": self.today.isoformat(),
                "payer_type": "student", "method": "cash",
                "submission_key": str(uuid4()),
            },
            follow=True,
        )
        receipt = PtaReceipt.objects.get()
        self.assertEqual(receipt.payer_name, "Kojo Alone")
        self.assertEqual(receipt.number, "PTA-000001")
        self.assertContains(response, "PTA-000001")
        self.assertContains(response, "Received from")
        self.assertEqual(self.left(self.kojo), 0)

    def test_part_payments_refunds_and_reversals_change_what_is_left(self):
        first = self.pay(self.ama, "40.00")
        self.assertEqual(self.left(self.ama), Decimal("60.00"))
        second = self.pay(self.ama, "60.00")
        self.assertEqual(self.left(self.ama), 0)
        self.refund(second, "25.00")
        self.assertEqual(self.left(self.ama), Decimal("25.00"))
        self.approve(self.ask(Kind.REVERSE_RECEIPT, receipt=first))
        self.assertEqual(self.left(self.ama), Decimal("65.00"))
        self.assertEqual(money.balances()[CASH], Decimal("35.00"))

    def test_nobody_pays_more_than_is_left(self):
        with self.assertRaisesMessage(ValidationError, "Only GH₵100.00"):
            self.pay(self.ama, "100.01")
        for amount in ("0", "-5", "1.005"):
            with self.subTest(amount=amount), self.assertRaises(ValidationError):
                self.pay(self.ama, amount)

    def test_mobile_money_and_bank_need_their_details(self):
        with self.assertRaises(ValidationError) as caught:
            self.pay(self.ama, "10.00", method=MOMO)
        self.assertEqual(
            set(caught.exception.message_dict), {"reference", "network", "payer_phone"}
        )
        with self.assertRaises(ValidationError) as caught:
            self.pay(self.ama, "10.00", method=BANK)
        self.assertEqual(set(caught.exception.message_dict), {"reference"})
        receipt = self.pay(
            self.ama, "10.00", method=MOMO, reference=" TX 1 ", **MOMO_DETAILS
        )
        self.assertEqual((receipt.reference, receipt.network), ("TX 1", "mtn"))

    def test_one_transfer_for_two_children_is_a_warning_not_a_wall(self):
        self.pay(self.ama, "50.00", method=MOMO, reference="TX1", **MOMO_DETAILS)
        again = {"method": MOMO, "reference": "tx1", **MOMO_DETAILS}
        with self.assertRaisesMessage(ValidationError, "already on PTA-000001"):
            self.pay(self.kojo, "50.00", **again)
        receipt = self.pay(self.kojo, "50.00", reference_checked=True, **again)
        self.assertEqual(receipt.number, "PTA-000002")

    def test_the_same_form_sent_twice_is_one_payment(self):
        key = uuid4()
        first = self.pay(self.ama, "40.00", submission_key=key)
        self.assertEqual(self.pay(self.ama, "40.00", submission_key=key), first)
        with self.assertRaises(ValidationError):
            self.pay(self.kojo, "40.00", submission_key=key)
        self.assertEqual(PtaReceipt.objects.count(), 1)

    def test_a_parent_or_someone_else_must_be_named(self):
        for payer in (Payer.PARENT, Payer.OTHER):
            with self.subTest(payer=payer), self.assertRaises(ValidationError):
                self.pay(self.ama, "10.00", payer_type=payer)

    def test_pausing_stops_new_dues_but_not_old_money_or_refunds(self):
        receipt = self.pay(self.ama, "40.00")
        approvals.pause_collection(chairman=self.chairman, reason="Court case")
        with self.assertRaisesMessage(ValidationError, "paused collection"):
            self.pay(self.kojo, "10.00")
        self.pay(self.kojo, "10.00", paid_on=self.today - timedelta(days=1))
        self.refund(receipt, "40.00")
        self.donate("5.00")
        approvals.resume_collection(chairman=self.chairman)
        self.pay(self.kojo, "10.00")

    def test_an_old_pause_page_cannot_start_collection_again(self):
        self.sign_in(self.chairman)
        url = reverse("pta:pta_collection")
        for _ in range(2):
            self.client.post(url, {"change": "pause", "reason": "Court case"})
        self.assertTrue(officers.get_settings().paused_on)
        self.client.post(url, {"change": "resume"})
        self.assertIsNone(officers.get_settings().paused_on)

    def test_closed_dues_and_future_dates_are_refused(self):
        with self.assertRaises(ValidationError):
            self.pay(self.ama, "10.00", paid_on=self.today + timedelta(days=1))
        approvals.set_due_open(self.due, False, chairman=self.chairman)
        with self.assertRaisesMessage(ValidationError, "not open"):
            self.pay(self.ama, "10.00")

    def test_an_excused_student_owes_nothing(self):
        self.approve(self.ask(Kind.EXCUSE, charge=self.charge(self.ama)))
        self.assertEqual(self.left(self.ama), 0)
        with self.assertRaisesMessage(ValidationError, "excused"):
            self.pay(self.ama, "10.00")

    def test_the_student_list_filters_work(self):
        self.pay(self.ama, "100.00")
        self.pay(self.esi, "30.00")
        self.sign_in(self.treasurer)
        url = reverse("pta:pta_due_students", args=[self.due.pk])
        expected = {
            "show=paid": {"Ama Mensah"},
            "show=part": {"Esi Final"},
            "show=none": {"Kojo Alone"},
            "show=no_parent": {"Kojo Alone", "Esi Final"},
            "show=excused": set(),
            "class=3S1": {"Esi Final"},
            "q=mensah": {"Ama Mensah"},
            "": {"Ama Mensah", "Kojo Alone", "Esi Final"},
        }
        for query, names in expected.items():
            with self.subTest(query=query):
                page = self.client.get(f"{url}?{query}").context["charges_page"]
                self.assertEqual({charge.student_name for charge in page}, names)


class SpendingTests(PtaTestCase):
    def setUp(self):
        super().setUp()
        self.donate("500.00")

    def test_spending_counts_only_after_the_chairman_approves(self):
        spending = self.spend("200.00", approve=False)
        self.assertEqual(money.balances()[CASH], Decimal("500.00"))
        approvals.decide_spending(spending, chairman=self.chairman, approve=True)
        self.assertEqual(money.balances()[CASH], Decimal("300.00"))
        self.approve(self.ask(Kind.REVERSE_SPENDING, spending=spending))
        self.assertEqual(money.balances()[CASH], Decimal("500.00"))

    def test_the_treasurer_cannot_approve_and_the_chairman_cannot_record(self):
        spending = self.spend("10.00", approve=False)
        with self.assertRaisesMessage(ValidationError, "Only the chairman"):
            approvals.decide_spending(spending, chairman=self.treasurer, approve=True)
        self.treasurer, treasurer = self.chairman, self.treasurer
        with self.assertRaisesMessage(ValidationError, "Only the treasurer"):
            self.donate("1.00")
        self.treasurer = treasurer
        self.sign_in(treasurer)
        url = reverse("pta:pta_decide", args=["spending", spending.pk])
        self.client.post(url, {"decision": "approve"})
        spending.refresh_from_db()
        self.assertEqual(spending.status, "pending")

    def test_a_treasurer_who_becomes_chairman_cannot_approve_their_own(self):
        spending = self.spend("10.00", approve=False)
        officers.end_officer(self.treasurer, chairman=self.chairman)
        officers.end_chairman(self.chairman, actor=self.admin)
        new_chairman = officers.appoint_chairman(
            actor=self.admin, **self.details("treasurer", "Efua")
        )
        with self.assertRaisesMessage(ValidationError, "yourself"):
            approvals.decide_spending(spending, chairman=new_chairman, approve=True)
        approvals.decide_spending(
            spending, chairman=new_chairman, approve=False, note="Send again"
        )

    def test_the_pta_cannot_spend_or_refund_money_it_does_not_have(self):
        with self.assertRaisesMessage(ValidationError, "only GH₵500.00 in cash"):
            self.spend("500.01")
        with self.assertRaisesMessage(ValidationError, "only GH₵0.00 in bank"):
            self.spend("1.00", method=BANK)
        receipt = PtaReceipt.objects.get()
        self.spend("450.00")
        with self.assertRaisesMessage(ValidationError, "only GH₵50.00"):
            self.refund(receipt, "60.00")

    def test_rejecting_needs_a_reason(self):
        spending = self.spend("10.00", approve=False)
        self.sign_in(self.chairman)
        url = reverse("pta:pta_decide", args=["spending", spending.pk])
        self.client.post(url, {"decision": "reject"})
        spending.refresh_from_db()
        self.assertEqual(spending.status, "pending")
        self.client.post(url, {"decision": "reject", "note": "No receipt"})
        spending.refresh_from_db()
        self.assertEqual(spending.decision_note, "No receipt")

    def test_phone_photos_with_a_second_picture_inside_are_accepted(self):
        data = io.BytesIO()
        picture = Image.new("RGB", (20, 20), "white")
        picture.save(data, "MPO", save_all=True, append_images=[picture])
        with Image.open(data) as opened:
            self.assertEqual(opened.format, "MPO")
        form = SpendingForm({}, {"photo": SimpleUploadedFile("a.jpg", data.getvalue())})
        self.assertNotIn("photo", form.errors)

    def test_receipt_photos_are_checked_and_kept_private(self):
        self.sign_in(self.treasurer)
        url = reverse("pta:pta_spending_create")

        def data(upload):
            return {
                "purpose": "Pump", "paid_to": "Shop", "amount": "10",
                "spent_on": self.today.isoformat(), "method": "cash",
                "submission_key": str(uuid4()), "photo": upload,
            }

        with tempfile.TemporaryDirectory() as folder, override_settings(
            MEDIA_ROOT=folder
        ):
            for bad in (
                SimpleUploadedFile("receipt.jpg", b"<script>alert(1)</script>"),
                photo("GIF", "receipt.jpg"),
            ):
                self.client.post(url, data(bad))
                self.assertFalse(PtaSpending.objects.exists())
            self.client.post(url, data(photo("PNG", "my home.jpg")))
            spending = PtaSpending.objects.get()
            self.assertNotIn("home", spending.photo.name)
            self.assertTrue(spending.photo.name.endswith(".png"))
            response = self.client.get(
                reverse("pta:pta_spending_photo", args=[spending.pk])
            )
            self.assertEqual(response["Content-Type"], "image/png")
            self.assertTrue(b"".join(response.streaming_content))
            self.assertEqual(
                self.client.get(f"/media/{spending.photo.name}").status_code, 404
            )


class CorrectionTests(PtaTestCase):
    def setUp(self):
        super().setUp()
        self.open_due()
        self.receipt = self.pay(self.ama, "40.00")

    def test_refunds_never_add_up_to_more_than_the_receipt(self):
        self.refund(self.receipt, "30.00")
        with self.assertRaisesMessage(ValidationError, "Only GH₵10.00"):
            self.refund(self.receipt, "10.01")
        with self.assertRaisesMessage(ValidationError, "cannot be reversed"):
            self.ask(Kind.REVERSE_RECEIPT, receipt=self.receipt)
        self.refund(self.receipt, "10.00")

    def test_a_request_is_decided_once(self):
        request = self.ask(Kind.REVERSE_RECEIPT, receipt=self.receipt)
        with self.assertRaisesMessage(ValidationError, "already waiting"):
            self.ask(Kind.REVERSE_RECEIPT, receipt=self.receipt)
        self.approve(request)
        with self.assertRaisesMessage(ValidationError, "already been decided"):
            self.approve(request)

    def test_the_treasurer_can_withdraw_a_waiting_request(self):
        request = self.ask(Kind.EXCUSE, charge=self.charge(self.kojo))
        self.sign_in(self.treasurer)
        self.client.post(reverse("pta:pta_withdraw", args=["request", request.pk]))
        self.assertEqual(PtaRequest.objects.get().status, "cancelled")
        self.ask(Kind.EXCUSE, charge=self.charge(self.kojo))

    def test_the_pages_send_each_kind_of_request(self):
        self.sign_in(self.treasurer)
        spending = self.spend("5.00")
        for kind, target, extra in (
            ("refund", self.receipt, {"amount": "5", "method": "cash"}),
            ("excuse", self.charge(self.kojo), {}),
            ("reverse-spending", spending, {}),
        ):
            with self.subTest(kind=kind):
                url = reverse("pta:pta_correction_create", args=[kind, target.pk])
                self.assertEqual(self.client.get(url).status_code, 200)
                response = self.client.post(url, {"reason": "Mistake", **extra})
                self.assertEqual(response.status_code, 302)
        self.assertEqual(PtaRequest.objects.count(), 3)
        self.sign_in(self.chairman)
        self.assertContains(self.client.get(reverse("pta:pta_approvals")), "Mistake")

    def test_records_cannot_be_deleted(self):
        with self.assertRaises(ValidationError):
            self.receipt.delete()


class CashAndBankTests(PtaTestCase):
    def transfer(self, amount, start=CASH, end=BANK):
        return money.record_transfer(
            treasurer=self.treasurer, from_method=start, to_method=end,
            amount=Decimal(amount), moved_on=self.today, submission_key=uuid4(),
        )

    def opening(self, amount, method=CASH):
        return money.record_opening_balance(
            treasurer=self.treasurer, amount=Decimal(amount), method=method,
            paid_on=self.today, submission_key=uuid4(),
        )

    def test_moving_money_keeps_the_total(self):
        self.opening("300.00")
        self.transfer("200.00")
        self.assertEqual(
            money.balances(),
            {CASH: Decimal("100.00"), MOMO: 0, BANK: Decimal("200.00")},
        )
        with self.assertRaises(ValidationError):
            self.transfer("100.01")
        with self.assertRaises(ValidationError):
            self.transfer("1.00", CASH, CASH)
        self.assertEqual(PtaTransfer.objects.count(), 1)

    def test_money_brought_forward_is_recorded_once_for_each_place(self):
        receipt = self.opening("300.00")
        self.opening("50.00", BANK)
        with self.assertRaisesMessage(ValidationError, "already recorded"):
            self.opening("10.00")
        self.approve(self.ask(Kind.REVERSE_RECEIPT, receipt=receipt))
        self.opening("310.00")
        self.assertEqual(money.balances()[CASH], Decimal("310.00"))

    def test_a_difference_needs_an_explanation(self):
        self.opening("300.00")
        check = {
            "treasurer": self.treasurer, "method": CASH, "checked_on": self.today,
        }
        with self.assertRaisesMessage(ValidationError, "GH₵20.00 less"):
            money.record_check(counted=Decimal("280.00"), **check)
        saved = money.record_check(
            counted=Decimal("280.00"), note="Change lost", **check
        )
        self.assertEqual(saved.difference, Decimal("-20.00"))
        self.sign_in(self.secretary)
        self.assertContains(self.client.get(reverse("pta:pta_accounts")), "20.00 less")

    def test_a_new_treasurer_carries_on_with_the_same_books(self):
        self.opening("300.00")
        officers.end_officer(self.treasurer, chairman=self.chairman)
        with self.assertRaises(ValidationError):
            self.treasurer.refresh_from_db()
            self.donate("1.00")
        self.treasurer = self.appoint(Position.TREASURER, "new-treasurer")
        self.assertEqual(self.donate("1.00").number, "PTA-000002")

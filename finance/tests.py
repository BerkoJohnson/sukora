import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import (
    create_house,
    create_school,
    create_staff,
    create_student,
)
from core.models import (
    AcademicTerm,
    AuditEvent,
    Campus,
    ClassGroup,
    Programme,
    SchoolConfiguration,
    StaffNotification,
    StaffRole,
    Student,
)
from core.services.student_status import exit_blockers, exit_warnings
from core.testing import ensure_active_calendar

from . import services
from .models import (
    BillLine,
    CashClosing,
    FeePrice,
    FeeRequest,
    Payment,
    PaymentMethod,
    StudentBill,
)

Kind = FeeRequest.Kind
Status = FeeRequest.Status
DAY = Student.ResidencyStatus.DAY
BOARDING = Student.ResidencyStatus.BOARDING


class FinanceFixture:
    """A school with one class, a price list helper and both kinds of staff."""

    def set_up_school(self):
        cache.clear()
        if SchoolConfiguration.objects.exists():
            ensure_active_calendar()
        else:
            create_school()
        self.today = timezone.localdate()
        self.term = AcademicTerm.objects.filter(is_current=True).first()
        self.programme = Programme.objects.create(name="General Science")
        self.class_group = ClassGroup.objects.create(
            name="1S1", programme=self.programme
        )
        self.admin = create_staff("fees-admin", first_name="Ama", last_name="Admin")
        self.bursar = create_staff(
            "fees-bursar", role=StaffRole.BURSAR, first_name="Kofi", last_name="Bursar"
        )
        self.student = self.make_student("FEE-001")

    def make_student(self, admission_no, **overrides):
        return create_student(
            admission_no,
            programme=self.programme,
            class_group=overrides.pop("class_group", self.class_group),
            residency=overrides.pop("residency", DAY),
            **overrides,
        )

    def price(self, name, amount, **overrides):
        return services.save_price(
            FeePrice(
                term=overrides.pop("term", self.term),
                amount=Decimal(amount),
                **overrides,
            ),
            fee_name=name,
            actor=self.admin,
        )

    def bill(self, *, term=None, due_on=None, students=None):
        term = term or self.term
        students = students or Student.objects.filter(class_group=self.class_group)
        total = sum(
            row.total
            for row in services.preview_bills(self.class_group, term, list(students))
        )
        return services.bill_class(
            self.class_group,
            term,
            students,
            due_on=due_on or self.today,
            expected_total=total,
            actor=self.bursar,
        )

    def pay(self, amount, *, student=None, method=PaymentMethod.CASH, **overrides):
        return services.record_payment(
            student or self.student,
            amount=Decimal(amount),
            method=method,
            paid_on=overrides.pop("paid_on", self.today),
            submission_key=overrides.pop("submission_key", None) or uuid4(),
            actor=overrides.pop("actor", self.bursar),
            **overrides,
        )

    def request(self, kind, **overrides):
        return services.open_request(
            overrides.pop("student", self.student),
            kind=kind,
            reason="Agreed with the family",
            actor=overrides.pop("actor", self.bursar),
            **overrides,
        )

    def approve(self, fee_request, actor=None):
        return services.approve_request(fee_request, actor=actor or self.admin)

    def account(self, student=None):
        return services.account_for(student or self.student)

    def later_term(self):
        return AcademicTerm.objects.create(
            academic_year=self.term.academic_year,
            term=AcademicTerm.TermChoice.TERM_3,
            start_date=self.term.start_date + timedelta(days=1),
            end_date=self.term.end_date,
        )


class FinanceTestCase(FinanceFixture, TestCase):
    def setUp(self):
        self.set_up_school()


class PriceAndBillTests(FinanceTestCase):
    def test_the_closest_price_is_used_for_each_student(self):
        self.price("Tuition", "500.00")
        self.price("Tuition", "650.50", level="SHS1")
        self.price("Tuition", "900.00", level="SHS2")
        self.price("Boarding", "300.25", residency=BOARDING)
        boarder = self.make_student(
            "FEE-002", residency=BOARDING, house=create_house("Unity House")
        )
        rows = {
            row.student.pk: row.total
            for row in services.preview_bills(
                self.class_group, self.term, [self.student, boarder]
            )
        }
        self.assertEqual(rows[self.student.pk], Decimal("650.50"))
        self.assertEqual(rows[boarder.pk], Decimal("950.75"))

    def test_a_level_price_beats_the_all_years_price(self):
        self.price("Tuition", "500.00")
        self.price("Tuition", "600.00", level="SHS")
        row = services.preview_bills(self.class_group, self.term, [self.student])[0]
        self.assertEqual(row.total, Decimal("600.00"))

    def test_the_same_fee_name_is_not_added_twice(self):
        first = self.price("Tuition", "500.00")
        second = self.price("  tuition ", "600.00", level="SHS1")
        self.assertEqual(first.item_id, second.item_id)

    def test_billing_twice_adds_only_new_fees(self):
        self.price("Tuition", "500.00")
        self.bill()
        with self.assertRaises(ValidationError):
            self.bill()
        self.price("Exams", "40.00")
        self.bill()
        self.assertEqual(self.account().billed, Decimal("540.00"))
        self.assertEqual(StudentBill.objects.count(), 2)

    def test_the_database_refuses_a_duplicate_charge(self):
        self.price("Tuition", "500.00")
        bill = self.bill()[0]
        line = bill.lines.get()
        with self.assertRaises(IntegrityError), transaction.atomic():
            BillLine.objects.create(
                bill=bill,
                student=self.student,
                term=self.term,
                item=line.item,
                amount=line.amount,
            )

    def test_a_changed_price_leaves_sent_bills_alone(self):
        price = self.price("Tuition", "500.00")
        self.bill()
        price.amount = Decimal("800.00")
        services.save_price(price, fee_name="Tuition", actor=self.admin)
        self.assertEqual(self.account().owing, Decimal("500.00"))

    def test_billing_stops_when_the_preview_is_out_of_date(self):
        self.price("Tuition", "500.00")
        with self.assertRaisesMessage(ValidationError, "changed after this preview"):
            services.bill_class(
                self.class_group,
                self.term,
                Student.objects.all(),
                due_on=self.today,
                expected_total=Decimal("450.00"),
                actor=self.bursar,
            )
        self.assertFalse(StudentBill.objects.exists())

    def test_a_term_for_another_level_cannot_be_billed(self):
        term = AcademicTerm.objects.create(
            academic_year=self.term.academic_year,
            term=AcademicTerm.TermChoice.TERM_3,
            level="SHS2",
            start_date=self.term.start_date,
            end_date=self.term.end_date,
        )
        self.price("Tuition", "500.00", term=term)
        with self.assertRaises(ValidationError):
            self.bill(term=term)

    def test_each_bill_has_its_own_number(self):
        self.make_student("FEE-002")
        self.price("Tuition", "500.00")
        numbers = [bill.number for bill in self.bill()]
        self.assertEqual(numbers, ["B-000001", "B-000002"])


class PaymentTests(FinanceTestCase):
    def test_exact_totals_and_oldest_bill_first(self):
        later = self.later_term()
        self.price("Tuition", "333.33")
        self.price("Tuition", "100.10", term=later)
        self.bill(term=later, due_on=self.today + timedelta(days=60))
        self.bill()
        self.pay("333.34")
        account = self.account()
        self.assertEqual(account.owing, Decimal("100.09"))
        self.assertEqual(
            [state.left for state in account.bills],
            [Decimal("0.00"), Decimal("100.09")],
        )

    def test_extra_money_pays_the_next_bill(self):
        self.price("Tuition", "200.00")
        self.bill()
        self.pay("250.00")
        self.assertEqual(self.account().credit, Decimal("50.00"))
        later = self.later_term()
        self.price("Tuition", "80.00", term=later)
        self.bill(term=later)
        account = self.account()
        self.assertEqual(account.credit, 0)
        self.assertEqual(account.owing, Decimal("30.00"))

    def test_both_ways_of_working_out_a_balance_agree(self):
        other = self.make_student("FEE-002")
        self.price("Tuition", "200.00")
        bill = next(b for b in self.bill() if b.student_id == self.student.pk)
        self.approve(self.request(Kind.DISCOUNT, bill=bill, amount=Decimal("20.50")))
        self.pay("250.00")
        self.approve(
            self.request(
                Kind.REFUND, amount=Decimal("10.00"), refund_method=PaymentMethod.CASH
            )
        )
        balances = services.balances(Student.all_objects.all())
        for student in (self.student, other):
            self.assertEqual(balances[student.pk], self.account(student).balance)
        self.assertEqual(self.account().credit, Decimal("60.50"))

    def test_the_same_form_sent_twice_is_one_payment(self):
        key = uuid4()
        first = self.pay("50.00", submission_key=key)
        second = self.pay("50.00", submission_key=key)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(Payment.objects.count(), 1)

    def test_bank_and_mobile_money_need_a_new_reference(self):
        with self.assertRaises(ValidationError):
            self.pay("50.00", method=PaymentMethod.BANK)
        self.pay("50.00", method=PaymentMethod.BANK, reference="GCB-1")
        with self.assertRaises(ValidationError):
            self.pay("50.00", method=PaymentMethod.BANK, reference="GCB-1")
        # One transfer may pay for a brother or sister too.
        self.pay(
            "50.00",
            student=self.make_student("FEE-002"),
            method=PaymentMethod.BANK,
            reference="GCB-1",
        )

    def test_impossible_payments_are_refused(self):
        for amount in ("0", "-5.00", "1.005"):
            with self.subTest(amount=amount), self.assertRaises(ValidationError):
                self.pay(amount)
        with self.assertRaises(ValidationError):
            self.pay("5.00", paid_on=self.today + timedelta(days=1))

    def test_receipt_numbers_are_not_reused_after_a_reversal(self):
        first = self.pay("50.00")
        self.approve(self.request(Kind.REVERSAL, payment=first))
        second = self.pay("50.00")
        self.assertEqual(
            (first.receipt_number, second.receipt_number), ("R-000001", "R-000002")
        )

    def test_a_student_who_left_can_still_pay(self):
        self.price("Tuition", "200.00")
        self.bill()
        Student.objects.filter(pk=self.student.pk).update(
            status=Student.EnrollmentStatus.WITHDRAWN
        )
        self.client.force_login(self.bursar)
        response = self.client.post(
            reverse("finance:fees_payment_create", args=[self.student.pk]),
            {
                "amount": "200.00",
                "method": "cash",
                "paid_on": self.today.isoformat(),
                "submission_key": uuid4(),
            },
        )
        payment = Payment.objects.get()
        self.assertRedirects(
            response, reverse("finance:fees_receipt", args=[payment.pk])
        )
        self.assertEqual(self.account().owing, 0)

    def test_money_records_cannot_be_deleted(self):
        self.price("Tuition", "200.00")
        for record in (self.bill()[0], self.pay("50.00")):
            with self.subTest(record=record), self.assertRaises(ValidationError):
                record.delete()


class RequestTests(FinanceTestCase):
    def setUp(self):
        super().setUp()
        self.price("Tuition", "200.00")
        self.fee_bill = self.bill()[0]

    def test_nothing_changes_until_a_discount_is_approved(self):
        fee_request = self.request(
            Kind.SCHOLARSHIP, bill=self.fee_bill, amount=Decimal("75.00")
        )
        self.assertEqual(self.account().owing, Decimal("200.00"))
        self.assertTrue(
            StaffNotification.objects.filter(user=self.admin).exists()
        )
        self.approve(fee_request)
        self.assertEqual(self.account().owing, Decimal("125.00"))
        self.assertTrue(
            StaffNotification.objects.filter(user=self.bursar).exists()
        )

    def test_discounts_cannot_pass_the_bill(self):
        first = self.request(
            Kind.DISCOUNT, bill=self.fee_bill, amount=Decimal("150.00")
        )
        second = self.request(
            Kind.SCHOLARSHIP, bill=self.fee_bill, amount=Decimal("100.00")
        )
        self.approve(first)
        with self.assertRaises(ValidationError):
            self.approve(second)
        self.assertEqual(self.account().owing, Decimal("50.00"))

    def test_a_cancelled_bill_can_be_sent_again(self):
        self.pay("60.00")
        self.approve(
            self.request(Kind.DISCOUNT, bill=self.fee_bill, amount=Decimal("20.00"))
        )
        self.approve(self.request(Kind.CANCEL_BILL, bill=self.fee_bill))
        account = self.account()
        self.assertEqual((account.billed, account.credit), (0, Decimal("60.00")))
        self.bill()
        self.assertEqual(self.account().owing, Decimal("140.00"))

    def test_a_refund_cannot_be_more_than_the_credit(self):
        with self.assertRaises(ValidationError):
            self.request(
                Kind.REFUND, amount=Decimal("1.00"), refund_method=PaymentMethod.CASH
            )
        self.pay("230.00")
        fee_request = self.request(
            Kind.REFUND, amount=Decimal("30.00"), refund_method=PaymentMethod.CASH
        )
        later = self.later_term()
        self.price("Exams", "10.00", term=later)
        self.bill(term=later)
        with self.assertRaises(ValidationError):
            self.approve(fee_request)
        self.assertEqual(self.account().credit, Decimal("20.00"))

    def test_a_request_is_decided_once(self):
        payment = self.pay("50.00")
        fee_request = self.request(Kind.REVERSAL, payment=payment)
        with self.assertRaises(ValidationError):
            self.request(Kind.REVERSAL, payment=payment)
        self.approve(fee_request)
        with self.assertRaises(ValidationError):
            self.approve(fee_request)
        with self.assertRaises(ValidationError):
            services.reject_request(fee_request, actor=self.admin, note="Late")
        self.assertEqual(self.account().owing, Decimal("200.00"))

    def test_rejecting_needs_a_reason_and_changes_nothing(self):
        fee_request = self.request(Kind.CANCEL_BILL, bill=self.fee_bill)
        with self.assertRaises(ValidationError):
            services.reject_request(fee_request, actor=self.admin, note=" ")
        services.reject_request(fee_request, actor=self.admin, note="Bill is right")
        self.assertEqual(self.account().owing, Decimal("200.00"))

    def test_an_administrator_approving_their_own_request_is_marked(self):
        fee_request = self.request(
            Kind.DISCOUNT,
            bill=self.fee_bill,
            amount=Decimal("5.00"),
            actor=self.admin,
        )
        self.assertTrue(self.approve(fee_request).self_decided)
        self.client.force_login(self.admin)
        response = self.client.get(reverse("finance:fees_requests") + "?show=all")
        self.assertContains(response, "Requested and approved by the same person")

    def test_a_bill_of_another_student_cannot_be_used(self):
        other = self.make_student("FEE-002")
        with self.assertRaises(StudentBill.DoesNotExist):
            self.request(
                Kind.DISCOUNT,
                student=other,
                bill=self.fee_bill,
                amount=Decimal("5.00"),
            )

    def test_changes_are_audited(self):
        self.pay("50.00")
        self.assertGreaterEqual(
            AuditEvent.objects.filter(action=AuditEvent.Action.FINANCE).count(), 3
        )


class CashClosingTests(FinanceTestCase):
    def test_a_closed_day_takes_no_more_cash(self):
        self.pay("120.00")
        self.pay("80.00", method=PaymentMethod.BANK, reference="GCB-1")
        closing = services.close_cash(
            self.today, counted=Decimal("120.00"), actor=self.bursar
        )
        self.assertEqual(closing.expected, Decimal("120.00"))
        with self.assertRaises(ValidationError):
            self.pay("10.00")
        with self.assertRaises(ValidationError):
            services.close_cash(
                self.today, counted=Decimal("120.00"), actor=self.bursar
            )
        self.pay("10.00", method=PaymentMethod.BANK, reference="GCB-2")

    def test_a_shortage_needs_a_note(self):
        self.pay("120.00")
        with self.assertRaisesMessage(ValidationError, "GH₵20.00 short"):
            services.close_cash(
                self.today, counted=Decimal("100.00"), actor=self.bursar
            )
        closing = services.close_cash(
            self.today,
            counted=Decimal("100.00"),
            note="Change given wrongly",
            actor=self.bursar,
        )
        self.assertEqual(closing.difference, Decimal("-20.00"))

    def test_cash_refunds_come_out_of_the_day(self):
        self.pay("120.00")
        first = self.request(
            Kind.REFUND, amount=Decimal("30.00"), refund_method=PaymentMethod.CASH
        )
        self.approve(first)
        self.assertEqual(
            services.cash_day(self.today, None).expected, Decimal("90.00")
        )
        second = self.request(
            Kind.REFUND, amount=Decimal("5.00"), refund_method=PaymentMethod.CASH
        )
        services.close_cash(self.today, counted=Decimal("90.00"), actor=self.bursar)
        with self.assertRaises(ValidationError):
            self.approve(second)

    def test_a_later_reversal_leaves_a_closed_day_as_counted(self):
        payment = self.pay("120.00")
        services.close_cash(self.today, counted=Decimal("120.00"), actor=self.bursar)
        self.approve(self.request(Kind.REVERSAL, payment=payment))
        cash = services.cash_day(self.today, None)
        self.assertEqual(cash.expected, cash.closing.expected)
        self.assertEqual(self.account().paid, 0)

    def test_each_campus_closes_its_own_cash(self):
        campus = Campus.objects.create(name="North", code="N")
        self.student.campus = campus
        self.student.save()
        north = create_staff("north-bursar", role=StaffRole.BURSAR)
        north.profile.campus = campus
        north.profile.save()
        services.close_cash(self.today, counted=Decimal("0"), actor=self.bursar)
        self.pay("40.00", actor=north)
        self.assertEqual(
            services.cash_day(self.today, campus).expected, Decimal("40.00")
        )

    def test_the_page_closes_the_day_it_shows(self):
        yesterday = self.today - timedelta(days=1)
        self.pay("15.00", paid_on=yesterday)
        self.client.force_login(self.bursar)
        url = f"{reverse('finance:fees_cash_closing')}?day={yesterday.isoformat()}"
        self.assertContains(self.client.get(url), "GH₵15.00")
        self.client.post(url, {"counted": "15.00"})
        self.assertEqual(CashClosing.objects.get().day, yesterday)


class PaymentModeTests(FinanceTestCase):
    def totals(self, start=None, end=None, campus=None):
        rows, total = services.payment_mode_totals(
            start or self.today, end or self.today, campus
        )
        return {row["label"]: row["kept"] for row in rows}, total

    def test_totals_follow_part_payments_refunds_and_reversals(self):
        self.pay("120.00")
        self.pay("30.00")
        self.pay("80.00", method=PaymentMethod.BANK, reference="GCB-1")
        momo = self.pay("45.00", method=PaymentMethod.MOBILE_MONEY, reference="TX-1")
        self.approve(
            self.request(
                Kind.REFUND, amount=Decimal("20.00"), refund_method=PaymentMethod.CASH
            )
        )
        rows, total = self.totals()
        self.assertEqual(
            rows,
            {
                "Cash": Decimal("130.00"),
                "Bank": Decimal("80.00"),
                "Mobile money": Decimal("45.00"),
            },
        )
        self.assertEqual(total["received"], Decimal("275.00"))
        self.assertEqual(total["refunded"], Decimal("20.00"))
        self.assertEqual(total["kept"], Decimal("255.00"))
        self.approve(self.request(Kind.REVERSAL, payment=momo))
        self.assertEqual(self.totals()[0]["Mobile money"], 0)

    def test_only_the_chosen_days_are_added(self):
        yesterday = self.today - timedelta(days=1)
        self.pay("15.00", paid_on=yesterday)
        self.pay("20.00")
        self.assertEqual(self.totals()[0]["Cash"], Decimal("20.00"))
        self.assertEqual(self.totals(start=yesterday)[0]["Cash"], Decimal("35.00"))
        self.client.force_login(self.bursar)
        url = reverse("finance:fees_payment_modes")
        day = yesterday.isoformat()
        page = self.client.get(f"{url}?date_from={day}&date_to={day}")
        self.assertEqual(page.context["total"]["kept"], Decimal("15.00"))
        wrong = self.client.get(
            f"{url}?date_from={self.today.isoformat()}&date_to={day}"
        )
        self.assertContains(wrong, "Choose a date after the start date.")

    def test_campus_staff_see_only_their_own_office(self):
        campus = Campus.objects.create(name="North", code="N")
        self.student.campus = campus
        self.student.save()
        north = create_staff("north-bursar", role=StaffRole.BURSAR)
        north.profile.campus = campus
        north.profile.save()
        self.pay("40.00", actor=north)
        self.pay("60.00")
        url = reverse("finance:fees_payment_modes")
        for user, expected in ((north, "40.00"), (self.bursar, "100.00")):
            self.client.force_login(user)
            page = self.client.get(url)
            self.assertEqual(page.context["total"]["kept"], Decimal(expected))


class AccessTests(FinanceTestCase):
    def setUp(self):
        super().setUp()
        self.price_row = self.price("Tuition", "200.00")
        self.fee_bill = self.bill()[0]
        self.payment = self.pay("50.00")

    def pages(self):
        account = [self.student.pk]
        return [
            reverse("finance:fees_dashboard") + "?q=FEE",
            reverse("finance:fees_prices"),
            reverse("finance:fees_bill_run")
            + f"?term={self.term.pk}&class_group={self.class_group.pk}"
            + f"&due_on={self.today.isoformat()}",
            reverse("finance:fees_student_account", args=account),
            reverse("finance:fees_payment_create", args=account),
            reverse("finance:fees_receipt", args=[self.payment.pk]),
            reverse("finance:fees_request_create", args=[*account, "refund"]),
            reverse("finance:fees_request_create", args=[*account, "discount"])
            + f"?bill={self.fee_bill.pk}",
            reverse("finance:fees_request_create", args=[*account, "reversal"])
            + f"?payment={self.payment.pk}",
            reverse("finance:fees_requests") + "?show=all",
            reverse("finance:fees_owing"),
            reverse("finance:fees_cash_closing"),
            reverse("finance:fees_payment_modes"),
        ]

    def test_the_bursar_and_administrator_can_open_every_page(self):
        for user in (self.bursar, self.admin):
            self.client.force_login(user)
            for url in self.pages():
                with self.subTest(user=user.username, url=url):
                    self.assertEqual(self.client.get(url).status_code, 200)

    def test_other_staff_cannot_open_fees_pages(self):
        for role in (
            StaffRole.SENIOR_HOUSEMASTER,
            StaffRole.ACADEMIC_HEAD,
            StaffRole.TEACHER,
            StaffRole.MEDICAL,
        ):
            self.client.force_login(create_staff(f"other-{role}", role=role))
            for url in self.pages():
                with self.subTest(role=role, url=url):
                    self.assertRedirects(
                        self.client.get(url),
                        reverse("core:dashboard"),
                        fetch_redirect_response=False,
                    )

    def test_the_bursar_starts_at_fees_and_sees_no_other_records(self):
        self.client.force_login(self.bursar)
        self.assertRedirects(
            self.client.get(reverse("core:dashboard")),
            reverse("finance:fees_dashboard"),
        )
        for name, args in (
            ("core:student_registry", []),
            ("core:student_record", [self.student.pk]),
            ("core:exeat_list", []),
            ("core:conduct_list", []),
            ("core:sick_bay_visits", []),
            ("core:configuration", []),
        ):
            with self.subTest(page=name):
                response = self.client.get(reverse(name, args=args))
                self.assertIn(response.status_code, (302, 403))
        page = self.client.get(reverse("finance:fees_dashboard"))
        self.assertNotContains(page, reverse("core:student_registry"))
        self.assertNotContains(page, reverse("core:student_search"))

    def test_only_an_administrator_sets_prices(self):
        self.client.force_login(self.bursar)
        for url in (
            reverse("finance:fees_price_create"),
            reverse("finance:fees_price_edit", args=[self.price_row.pk]),
        ):
            self.assertEqual(self.client.get(url).status_code, 302)
        self.client.post(
            reverse("finance:fees_price_delete", args=[self.price_row.pk])
        )
        self.assertTrue(FeePrice.objects.filter(pk=self.price_row.pk).exists())

        self.client.force_login(self.admin)
        values = {
            "term": self.term.pk,
            "fee_name": "Exams",
            "level": "SHS1",
            "residency": "",
            "amount": "45.50",
        }
        url = reverse("finance:fees_price_create")
        self.assertEqual(self.client.post(url, values).status_code, 302)
        self.assertEqual(
            FeePrice.objects.get(item__name="Exams").amount, Decimal("45.50")
        )
        self.assertContains(self.client.post(url, values), "already has a price")

    def test_a_basic_school_keeps_an_older_boarding_price(self):
        price = self.price("Feeding", "20.00", residency=BOARDING)
        school = SchoolConfiguration.get_solo()
        school.enabled_levels = ["JHS"]
        school.save()
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("finance:fees_price_edit", args=[price.pk]),
            {
                "term": self.term.pk,
                "fee_name": "Feeding",
                "level": price.level,
                "amount": "25.00",
            },
        )
        self.assertEqual(response.status_code, 302)
        price.refresh_from_db()
        self.assertEqual((price.amount, price.residency), (Decimal("25.00"), BOARDING))

    def test_the_bursar_cannot_approve(self):
        fee_request = self.request(Kind.REVERSAL, payment=self.payment)
        url = reverse("finance:fees_request_decide", args=[fee_request.pk])
        self.client.force_login(self.bursar)
        for action in ("approve", "reject"):
            response = self.client.post(url, {"action": action, "note": "x"})
            self.assertEqual(response.status_code, 403)
        fee_request.refresh_from_db()
        self.assertEqual(fee_request.status, Status.PENDING)
        self.client.post(url, {"action": "cancel"})
        fee_request.refresh_from_db()
        self.assertEqual(fee_request.status, Status.CANCELLED)

    def test_a_campus_bursar_sees_only_their_campus(self):
        campus = Campus.objects.create(name="North", code="N")
        self.bursar.profile.campus = campus
        self.bursar.profile.save()
        self.client.force_login(self.bursar)
        for url in (
            reverse("finance:fees_student_account", args=[self.student.pk]),
            reverse("finance:fees_receipt", args=[self.payment.pk]),
        ):
            self.assertEqual(self.client.get(url).status_code, 404)
        response = self.client.get(reverse("finance:fees_dashboard") + "?q=FEE")
        self.assertEqual(response.context["results"], [])
        self.assertEqual(response.context["total_owing"], 0)

    def test_an_expired_subscription_stops_new_payments(self):
        self.client.force_login(self.bursar)
        with patch(
            "tenancy.entitlements.is_subscription_read_only", return_value=True
        ):
            response = self.client.post(
                reverse("finance:fees_payment_create", args=[self.student.pk]),
                {"amount": "5.00"},
            )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Payment.objects.count(), 1)

    def test_a_class_is_billed_from_its_preview(self):
        self.make_student("FEE-002")
        self.client.force_login(self.bursar)
        values = {
            "term": self.term.pk,
            "class_group": self.class_group.pk,
            "due_on": self.today.isoformat(),
        }
        url = reverse("finance:fees_bill_run")
        page = self.client.get(url, values)
        self.assertEqual(page.context["new_count"], 1)
        self.assertContains(page, 'name="expected_total" value="200.00"')
        self.client.post(url, {**values, "expected_total": "200.00"})
        self.assertEqual(StudentBill.objects.count(), 2)

    def test_who_owes_groups_debt_by_age(self):
        StudentBill.objects.update(due_on=self.today - timedelta(days=45))
        self.client.force_login(self.bursar)
        context = self.client.get(reverse("finance:fees_owing")).context
        self.assertEqual(
            [band["total"] for band in context["bands"]],
            [0, 0, Decimal("150.00"), 0],
        )
        self.assertEqual(context["total"], Decimal("150.00"))

    def test_bad_links_are_not_found(self):
        self.client.force_login(self.bursar)
        base = reverse(
            "finance:fees_request_create", args=[self.student.pk, "discount"]
        )
        for url in (base, base + "?bill=nonsense", base.replace("discount", "other")):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)

    def bill_page(self, **changes):
        values = {
            "term": self.term.pk,
            "class_group": self.class_group.pk,
            "due_on": self.today.isoformat(),
            **changes,
        }
        return f"{reverse('finance:fees_bill_run')}?{urlencode(values)}"

    def test_a_missing_price_is_added_while_billing(self):
        FeePrice.objects.all().delete()
        self.make_student("FEE-002")
        url = self.bill_page()
        self.client.force_login(self.admin)
        page = self.client.get(url)
        self.assertContains(page, "Some students have no price yet")
        self.assertContains(page, 'name="amount"')
        # The class year comes first, so a price is never school-wide by accident.
        self.assertEqual(page.context["price_form"].initial["level"], "SHS1")

        price = {
            "action": "add_price", "fee_name": "Tuition", "level": "SHS1",
            "residency": "", "amount": "350.00",
        }
        later = self.later_term()
        response = self.client.post(url, {**price, "term": later.pk})
        self.assertRedirects(response, url)
        saved = FeePrice.objects.get()
        self.assertEqual((saved.term, saved.amount), (self.term, Decimal("350.00")))
        # The first student already has a bill for this fee.
        self.assertEqual(self.client.get(url).context["new_count"], 1)
        self.assertEqual(StudentBill.objects.count(), 1, "nothing is billed yet")

        page = self.client.post(url, price)
        self.assertContains(page, "already has a price")
        self.assertContains(
            self.client.post(url, {**price, "fee_name": "PTA", "amount": "0"}),
            "greater than or equal to 0.01",
        )
        self.assertEqual(FeePrice.objects.count(), 1)

    def test_only_those_who_set_prices_can_add_one_while_billing(self):
        FeePrice.objects.all().delete()
        self.make_student("FEE-002")
        url = self.bill_page()
        price = {
            "action": "add_price", "fee_name": "Tuition", "level": "SHS1",
            "residency": "", "amount": "1.00",
        }
        create_staff("fees-head", role=StaffRole.HEADMASTER)
        for user in (self.bursar, self.admin):
            with self.subTest(user.username):
                self.client.force_login(user)
                page = self.client.get(url)
                self.assertNotContains(page, 'name="amount"')
                self.assertContains(page, "Ask the Headmaster to add it")
                self.assertEqual(self.client.post(url, price).status_code, 403)
        self.assertFalse(FeePrice.objects.exists())

    def test_a_term_with_bills_cannot_be_removed(self):
        AcademicTerm.objects.filter(pk=self.term.pk).update(is_current=False)
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse(
                "core:configuration_entity_delete", args=["term", self.term.pk]
            ),
            follow=True,
        )
        self.assertContains(response, "1 student bill(s)")
        self.assertTrue(AcademicTerm.objects.filter(pk=self.term.pk).exists())


class LeavingWarningTests(FinanceTestCase):
    def test_unpaid_fees_warn_but_do_not_stop_a_student_leaving(self):
        self.assertEqual(exit_warnings(self.student), [])
        self.price("Tuition", "1200.00")
        self.bill()
        self.assertEqual(exit_blockers(self.student), [])
        self.assertEqual(
            exit_warnings(self.student), ["School fees of GH₵1,200.00 are unpaid."]
        )
        self.pay("1250.00")
        self.assertEqual(
            exit_warnings(self.student),
            ["GH₵50.00 is held on the student's fees account."],
        )


class TwoPeopleAtOnceTests(FinanceFixture, TransactionTestCase):
    """Real database locks, which a normal test's single transaction hides."""

    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Row locks need PostgreSQL.")
        self.set_up_school()

    def together(self, *actions):
        barrier = threading.Barrier(len(actions))

        def run(action):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return action()
            except ValidationError as error:
                return error
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=len(actions)) as pool:
            return [f.result(timeout=30) for f in [pool.submit(run, a) for a in actions]]

    def test_two_clerks_get_different_receipts(self):
        other = self.make_student("FEE-002")
        results = self.together(
            lambda: self.pay("10.00"), lambda: self.pay("20.00", student=other)
        )
        self.assertEqual(
            {payment.receipt_number for payment in results}, {"R-000001", "R-000002"}
        )

    def test_a_double_click_is_one_payment(self):
        key = uuid4()
        results = self.together(
            *[lambda: self.pay("10.00", submission_key=key)] * 2
        )
        self.assertEqual(results[0].pk, results[1].pk)
        self.assertEqual(Payment.objects.count(), 1)

    def test_a_class_is_billed_once(self):
        self.price("Tuition", "200.00")
        self.together(self.bill, self.bill)
        self.assertEqual(StudentBill.objects.count(), 1)

    def test_the_same_credit_is_not_refunded_twice(self):
        self.pay("30.00")
        self.request(
            Kind.REFUND, amount=Decimal("30.00"), refund_method=PaymentMethod.CASH
        )
        FeeRequest.objects.create(
            kind=Kind.REFUND,
            student=self.student,
            amount=Decimal("30.00"),
            reason="Asked again",
            refund_method=PaymentMethod.CASH,
            requested_by_name="Kofi",
        )
        self.together(
            *[
                lambda pk=pk: self.approve(FeeRequest.objects.get(pk=pk))
                for pk in FeeRequest.objects.values_list("pk", flat=True)
            ]
        )
        self.assertEqual(FeeRequest.objects.filter(status=Status.APPROVED).count(), 1)
        self.assertEqual(self.account().balance, 0)


class FinanceTenantIsolationTests(FinanceFixture, TransactionTestCase):
    """Two schools never share fee records or receipt numbers."""

    databases = {"default"}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if connection.vendor != "postgresql" or not settings.TENANCY_ENABLED:
            raise unittest.SkipTest(
                "Run with PostgreSQL and schoolsystem.settings.tenancy_test."
            )
        from django_pgschemas.schema import activate_public

        from tenancy.models import Tenant

        suffix = uuid4().hex[:10]
        cls.tenants = []
        for letter in ("a", "b"):
            schema = f"fees_{letter}_{suffix}"
            call_command(
                "provision_school",
                f"--name=Fees Tenant {letter.upper()}",
                f"--schema={schema}",
                f"--domain=fees-{letter}-{suffix}.example.test",
                "--confirm-domain-verified",
                verbosity=0,
            )
            cls.tenants.append(Tenant.objects.get(schema_name=schema))
        activate_public()

    @classmethod
    def tearDownClass(cls):
        from django_pgschemas.schema import activate_public

        from tenancy.models import Tenant

        try:
            activate_public()
            schemas = [tenant.schema_name for tenant in cls.tenants]
            Tenant.objects.filter(schema_name__in=schemas).delete()
            with connection.cursor() as cursor:
                for schema in schemas:
                    cursor.execute(
                        f"DROP SCHEMA IF EXISTS {connection.ops.quote_name(schema)} "
                        "CASCADE"
                    )
        finally:
            super().tearDownClass()

    def _fixture_teardown(self):
        # The default flush cannot clear several schemas; tearDownClass drops them.
        from django_pgschemas.schema import activate_public

        activate_public()

    def test_fee_records_stay_in_their_own_school(self):
        first, second = self.tenants
        with first:
            self.set_up_school()
            self.price("Tuition", "200.00")
            self.bill()
            self.assertEqual(self.pay("50.00").receipt_number, "R-000001")
        with second:
            for model in (FeePrice, StudentBill, Payment, BillLine):
                self.assertFalse(model.objects.exists())
            self.set_up_school()
            self.assertEqual(self.pay("10.00").receipt_number, "R-000001")
            self.assertEqual(self.account().credit, Decimal("10.00"))
        with first:
            self.assertEqual(
                Payment.objects.get().amount, Decimal("50.00")
            )

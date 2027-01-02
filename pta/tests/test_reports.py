"""The figures on every PTA report."""

from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from core.models import AcademicYear
from pta.models import PtaCharge
from pta.services import approvals, reports
from pta.services.reports import Period

from . import BANK, CASH, Kind, PtaTestCase


class ReportTests(PtaTestCase):
    def setUp(self):
        super().setUp()
        self.project = approvals.save_project(
            None, chairman=self.chairman, name="Borehole", budget=Decimal("400.00")
        )
        self.due = self.open_due(project=self.project)
        self.paid_full = self.pay(self.ama, "100.00")
        self.part_paid = self.pay(
            self.esi, "40.00", method=BANK, reference="SLIP-1"
        )
        self.donate("60.00", project=self.project)
        self.spend("50.00", project=self.project)
        self.period = Period(self.today, self.today)

    def test_the_summary_adds_up(self):
        self.refund(self.paid_full, "10.00")
        figures = reports.summary(self.period)
        self.assertEqual(figures["opening"], 0)
        self.assertEqual(figures["dues"], Decimal("140.00"))
        self.assertEqual(figures["donations"], Decimal("60.00"))
        self.assertEqual(figures["refunds"], Decimal("10.00"))
        self.assertEqual(figures["spending"], Decimal("50.00"))
        self.assertEqual(figures["closing"], Decimal("140.00"))
        self.assertEqual(
            sum(place["amount"] for place in figures["places"]), figures["closing"]
        )

    def test_a_later_period_starts_with_what_was_held(self):
        tomorrow = self.today + timedelta(days=1)
        figures = reports.summary(Period(tomorrow, tomorrow))
        self.assertEqual(figures["opening"], Decimal("150.00"))
        self.assertEqual(figures["closing"], Decimal("150.00"))
        self.assertEqual(figures["dues"], 0)

    def test_progress_counts_each_student_once(self):
        self.approve(self.ask(Kind.EXCUSE, charge=self.charge(self.kojo)))
        progress = reports.due_progress(self.due)
        self.assertEqual(
            [progress[key] for key in ("paid", "part", "none", "excused")],
            [1, 1, 0, 1],
        )
        self.assertEqual(progress["asked"], Decimal("200.00"))
        self.assertEqual(progress["percent"], 70)

    def test_excusing_someone_later_does_not_change_an_earlier_report(self):
        later = timezone.now() + timedelta(days=5)
        PtaCharge.objects.filter(student=self.kojo).update(excused_at=later)
        PtaCharge.objects.filter(student=self.esi).update(created_at=later)
        then = reports.due_progress(self.due, until=self.today)
        self.assertEqual((then["students"], then["excused"]), (2, 0))
        self.assertEqual(then["asked"], Decimal("200.00"))
        self.assertEqual(reports.due_progress(self.due)["excused"], 1)

    def test_payment_modes_add_up_with_money_from_before(self):
        tomorrow = self.today + timedelta(days=1)
        for period in (self.period, Period(tomorrow, tomorrow)):
            for row in reports.mode_totals(period):
                with self.subTest(start=period.start, place=row["method"]):
                    money_in = ("opening", "dues", "donations", "moved_in")
                    money_out = ("refunds", "spending", "moved_out")
                    self.assertEqual(
                        sum(row[key] for key in money_in)
                        - sum(row[key] for key in money_out),
                        row["held"],
                    )

    def test_a_closed_due_leaves_reports_with_no_money_for_it(self):
        approvals.set_due_open(self.due, False, chairman=self.chairman)
        tomorrow = self.today + timedelta(days=1)
        self.assertEqual(len(reports.summary(self.period)["dues_progress"]), 1)
        self.assertEqual(
            reports.summary(Period(tomorrow, tomorrow))["dues_progress"], []
        )

    def test_forms_and_classes_add_up_to_the_due(self):
        rows = reports.class_progress(self.due)
        self.assertEqual([row["name"] for row in rows["classes"]], ["1S1", "3S1"])
        for group in ("classes", "forms"):
            self.assertEqual(
                sum(row["collected"] for row in rows[group]), Decimal("140.00")
            )

    def test_a_reversal_leaves_every_report(self):
        self.approve(self.ask(Kind.REVERSE_RECEIPT, receipt=self.part_paid))
        self.assertEqual(reports.summary(self.period)["dues"], Decimal("100.00"))
        modes = {row["method"]: row for row in reports.mode_totals(self.period)}
        self.assertEqual(modes["Bank"]["dues"], 0)
        self.assertEqual(modes["Cash"]["held"], Decimal("110.00"))
        project = reports.project_progress()[0]
        self.assertEqual(
            (project["raised"], project["spent"], project["percent"]),
            (Decimal("160.00"), Decimal("50.00"), 40),
        )

    def test_report_pages_show_the_chosen_days(self):
        self.sign_in(self.chairman)
        yesterday = (self.today - timedelta(days=1)).isoformat()
        dates = f"?date_from={yesterday}&date_to={yesterday}"
        for name in ("pta_report_summary", "pta_report_modes", "pta_report_year"):
            with self.subTest(page=name):
                url = reverse(f"pta:{name}")
                page = self.client.get(url + dates)
                self.assertEqual(page.context["period"].end.isoformat(), yesterday)
                wrong = self.client.get(f"{url}?date_from=x&date_to={yesterday}")
                self.assertEqual(wrong.status_code, 200)
                self.assertTrue(wrong.context["period_form"].errors)

    def test_the_year_report_lists_receipts_and_spending(self):
        self.sign_in(self.chairman)
        page = self.client.get(reverse("pta:pta_report_year"))
        for text in ("PTA-000001", "Ama Mensah", "SP-000001", "Accra Pumps"):
            self.assertContains(page, text)

    def test_the_chairman_shares_a_summary_from_the_page(self):
        self.sign_in(self.chairman)
        response = self.client.post(
            reverse("pta:pta_share"),
            {
                "title": "Term one", "date_from": self.today.isoformat(),
                "date_to": self.today.isoformat(), "message": "Thank you",
            },
            follow=True,
        )
        self.assertContains(response, "Thank you")
        self.assertContains(response, self.today.strftime("%Y"))

    def test_reports_work_before_a_school_year_is_set(self):
        AcademicYear.objects.update(is_current=False)
        self.assertEqual(reports.default_period().end, self.today)
        self.assertEqual(reports.mode_totals(self.period)[0]["method"], "Cash")
        self.assertEqual(CASH, "cash")

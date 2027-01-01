"""A school whose PTA has all three officers, used by every PTA test."""

from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from core.api.tests.factories import (
    create_guardian,
    create_school,
    create_staff,
    create_student,
)
from core.models import ClassGroup, Programme, SchoolConfiguration, StaffRole
from core.testing import ensure_active_calendar
from pta.models import PaymentMethod, PtaCharge, PtaOfficer, PtaReceipt, PtaRequest
from pta.services import approvals, money, officers

Position = PtaOfficer.Position
Kind = PtaRequest.Kind
Payer = PtaReceipt.Payer
CASH, MOMO, BANK = PaymentMethod.CASH, PaymentMethod.MOBILE_MONEY, PaymentMethod.BANK


class PtaFixture:
    """Small helpers named after what people do."""

    def set_up_school(self):
        cache.clear()
        if SchoolConfiguration.objects.exists():
            ensure_active_calendar()
        else:
            create_school()
        self.today = timezone.localdate()
        self.programme = Programme.objects.create(name="General Science")
        self.form_1, self.form_3 = (
            ClassGroup.objects.create(name=name, programme=self.programme)
            for name in ("1S1", "3S1")
        )
        self.admin = create_staff("pta-admin", first_name="Ama", last_name="Admin")
        self.headmaster = create_staff("pta-head", role=StaffRole.HEADMASTER)
        self.parent = create_guardian("Yaw Parent", "+233200000333")
        self.ama = self.make_student("PTA-1", "Ama Mensah", guardian=self.parent)
        self.kojo = self.make_student("PTA-2", "Kojo Alone")
        self.esi = self.make_student("PTA-3", "Esi Final", class_group=self.form_3)
        officers.set_enabled(True, actor=self.admin)
        self.chairman = officers.appoint_chairman(
            actor=self.admin, **self.details("chair", "Kwame", "Chair")
        )
        self.treasurer = self.appoint(Position.TREASURER, "treasurer", "Efua")
        self.secretary = self.appoint(Position.SECRETARY, "secretary", "Kofi")

    def details(self, username, first_name="Kwesi", last_name="Officer"):
        return {
            "username": username,
            "first_name": first_name,
            "last_name": last_name,
            "email": "",
        }

    def appoint(self, position, username, first_name="Kwesi"):
        return officers.appoint_officer(
            position, chairman=self.chairman, **self.details(username, first_name)
        )

    def make_student(self, admission_no, full_name, **overrides):
        return create_student(
            admission_no,
            full_name=full_name,
            programme=self.programme,
            class_group=overrides.pop("class_group", self.form_1),
            **overrides,
        )

    def propose(self, amount="100.00", *, form_codes=(), **overrides):
        return approvals.propose_due(
            treasurer=self.treasurer,
            title=overrides.pop("title", "Borehole"),
            amount=Decimal(amount),
            agreed_on=self.today,
            form_codes=form_codes,
            **overrides,
        )

    def open_due(self, amount="100.00", **overrides):
        return approvals.approve_due(
            self.propose(amount, **overrides), chairman=self.chairman
        )

    def charge(self, student, due=None):
        charges = PtaCharge.objects.filter(student=student)
        return (charges.filter(due=due) if due else charges).get()

    def left(self, student, due=None):
        return money.with_payments([self.charge(student, due)])[0].left

    def pay(self, student, amount, *, method=CASH, due=None, **overrides):
        return money.record_dues_payment(
            self.charge(student, due),
            treasurer=overrides.pop("treasurer", self.treasurer),
            amount=Decimal(amount),
            method=method,
            paid_on=overrides.pop("paid_on", self.today),
            submission_key=overrides.pop("submission_key", None) or uuid4(),
            payer_type=overrides.pop("payer_type", Payer.STUDENT),
            **overrides,
        )

    def donate(self, amount, *, method=CASH, **overrides):
        return money.record_donation(
            treasurer=self.treasurer,
            amount=Decimal(amount),
            method=method,
            paid_on=overrides.pop("paid_on", self.today),
            submission_key=uuid4(),
            payer_name="Old Students",
            **overrides,
        )

    def spend(self, amount, *, method=CASH, approve=True, **overrides):
        spending = approvals.record_spending(
            treasurer=self.treasurer,
            purpose=overrides.pop("purpose", "Pump"),
            paid_to="Accra Pumps",
            amount=Decimal(amount),
            method=method,
            spent_on=overrides.pop("spent_on", self.today),
            submission_key=uuid4(),
            **overrides,
        )
        if not approve:
            return spending
        return approvals.decide_spending(
            spending, chairman=self.chairman, approve=True
        )

    def ask(self, kind, **overrides):
        return approvals.request_correction(
            kind, treasurer=self.treasurer, reason="A good reason", **overrides
        )

    def approve(self, request):
        return approvals.decide_request(request, chairman=self.chairman, approve=True)

    def refund(self, receipt, amount, method=CASH):
        return self.approve(
            self.ask(
                Kind.REFUND, receipt=receipt, amount=Decimal(amount), method=method
            )
        )

    def sign_in(self, person):
        """Sign in an officer or a staff user."""
        user = getattr(person, "user", person)
        self.client.force_login(get_user_model().objects.get(pk=user.pk))


@override_settings(TENANCY_ENABLED=False)
class PtaTestCase(PtaFixture, TestCase):
    def setUp(self):
        self.addCleanup(cache.clear)
        self.set_up_school()

"""Follow one student's exeat from request to return through the real pages.

The other exeat suites check one step at a time. These two tests check that the
steps still fit together: request, guardian consent, sign-off, approval, gate,
roll call, public QR page, overdue alerts and return.
"""

from datetime import datetime, time, timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import (
    create_guardian,
    create_house,
    create_school,
    create_staff,
    create_student,
)
from core.models import (
    Exeat,
    LateReturnIncident,
    RollCallEntry,
    RollCallSession,
    SMSConfiguration,
    SMSDelivery,
    StaffNotification,
    StaffRole,
)
from core.tasks import enqueue_overdue_exeat_reminders


SCHOOL_HOST = "unity.example.gh"
GUARDIAN_PHONE = "+233200000222"
STUDENT_NAME = "Kofi Mensah"
DESTINATION = "Korle Bu Hospital"
REASON = "Eye clinic appointment"

MISSED_RETURN = "Student missed expected return"
INCIDENT_OPENED = "Late-return incident opened"


@override_settings(
    ALLOWED_HOSTS=[SCHOOL_HOST],
    EXEAT_ALLOWED_START_HOUR=5,
    EXEAT_ALLOWED_END_HOUR=18,
    SMS_ENABLED=True,
)
class ExeatJourneyTests(TestCase):
    """The pass runs from day 1 at 09:00 to day 2 at 16:00, requested on day 0."""

    def setUp(self):
        cache.clear()
        # Messages are still queued as rows; only the sending step is replaced.
        sending = patch("core.services.sms.enqueue_sms_delivery_task")
        sending.start()
        self.addCleanup(sending.stop)

        self.first_day = timezone.localdate() + timedelta(days=1)
        self.set_time(0, 8)
        clock = patch("django.utils.timezone.now", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

        create_school()
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        house = create_house("Unity House")
        self.student = create_student(
            "JRN-1",
            full_name=STUDENT_NAME,
            house=house,
            guardian=create_guardian(phone_number=GUARDIAN_PHONE),
        )
        self.roommate = create_student("JRN-2", house=house)
        self.housemaster = create_staff(
            "housemaster", role=StaffRole.HOUSEMASTER, house=house
        )
        self.other_housemaster = create_staff(
            "other-housemaster",
            role=StaffRole.HOUSEMASTER,
            house=create_house("Aggrey House"),
        )
        self.senior = create_staff("senior", role=StaffRole.SENIOR_HOUSEMASTER)
        self.headmaster = create_staff("headmaster", role=StaffRole.ADMIN)
        self.nurse = create_staff("nurse", role=StaffRole.MEDICAL)
        self.gate_officer = create_staff("gate", role=StaffRole.GATE_OFFICER)

    def moment(self, day, hour, minute=0):
        return timezone.make_aware(
            datetime.combine(self.first_day + timedelta(days=day), time(hour, minute))
        )

    def set_time(self, day, hour, minute=0):
        self.now = self.moment(day, hour, minute)

    def browser(self, user=None):
        client = Client(HTTP_HOST=SCHOOL_HOST)
        if user is not None:
            client.force_login(user)
        return client

    def post(self, user, url, data=None):
        return self.browser(user).post(url, data or {}, secure=True, follow=True)

    def approve(self, user):
        response = self.post(
            user, reverse("core:exeat_action", args=[self.exeat.pk, "approve"])
        )
        self.exeat.refresh_from_db()
        return response

    def gate(self, action):
        # A departure also says who took the child (D46).
        data = {"handover": "alone"} if action == "departure" else None
        return self.post(
            self.gate_officer,
            reverse("core:gate_terminal_action", args=[self.exeat.pk, action]),
            data,
        )

    def movement(self):
        self.exeat.refresh_from_db()
        return self.exeat.movement

    def take_roll_call(self, session_type=RollCallSession.SessionType.EVENING):
        """Start a new roll call and return its entries by student."""
        known = set(RollCallSession.objects.values_list("pk", flat=True))
        self.post(
            self.housemaster,
            reverse("core:roll_call_create"),
            {
                "dormitory": str(self.student.dormitory_id),
                "session_type": session_type,
            },
        )
        session = RollCallSession.objects.exclude(pk__in=known).get()
        return {entry.student_id: entry for entry in session.entries.all()}

    def assert_public_page(self, *, active, departed, expired=False):
        """Check the QR page's state and that it gives away nothing personal."""
        response = self.browser().get(
            reverse("core:public_student_exeat", args=[self.student.public_token]),
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["approved_exeat_active"], active)
        self.assertEqual(response.context["departure_recorded"], departed)
        self.assertEqual(response.context["pass_expired"], expired)
        self.assertEqual(
            response.context["movement_authorized"],
            active and departed and not expired,
        )
        for private in (
            STUDENT_NAME,
            self.student.admission_no,
            DESTINATION,
            REASON,
            GUARDIAN_PHONE,
        ):
            self.assertNotContains(response, private)

    def late_alerts(self):
        """Return (recipient, title) for every late-return alert so far."""
        return sorted(
            StaffNotification.objects.filter(
                kind=StaffNotification.Kind.LATE_RETURN
            ).values_list("user__username", "title")
        )

    def guardian_texts(self, event_type):
        return SMSDelivery.objects.filter(
            exeat=self.exeat, event_type=event_type, phone_number=GUARDIAN_PHONE
        ).count()

    def request_pass(self):
        """Submit the request and return the consent link texted to the guardian."""
        self.post(
            self.housemaster,
            reverse("core:exeat_create"),
            {
                "student": str(self.student.pk),
                "exeat_type": Exeat.ExeatType.MEDICAL,
                "expected_departure": self.moment(1, 9).strftime("%Y-%m-%dT%H:%M"),
                "expected_return": self.moment(2, 16).strftime("%Y-%m-%dT%H:%M"),
                "destination": DESTINATION,
                "reason": REASON,
            },
        )
        self.exeat = Exeat.objects.get()
        self.assertEqual(self.exeat.status, Exeat.Status.PENDING)
        text = SMSDelivery.objects.get(
            exeat=self.exeat,
            event_type=SMSDelivery.EventType.REQUESTED,
            phone_number=GUARDIAN_PHONE,
        ).message
        self.assertIn(f"https://{SCHOOL_HOST}/gd/", text)
        return "/gd/" + text.split("/gd/", 1)[1].split()[0]

    def give_consent(self, link):
        self.post(None, link, {"decision": Exeat.GuardianDecision.APPROVED})
        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.guardian_decision, Exeat.GuardianDecision.APPROVED)

    def give_medical_sign_off(self):
        self.post(
            self.nurse,
            reverse("core:exeat_confirmation", args=[self.exeat.pk]),
            {"confirmation_type": "medical", "status": "confirmed"},
        )

    def leave_with_approved_pass(self):
        """Take the pass through every approval step and out of the gate."""
        self.give_consent(self.request_pass())
        self.give_medical_sign_off()
        self.approve(self.senior)
        self.assertEqual(self.exeat.status, Exeat.Status.APPROVED)
        self.set_time(1, 9)
        self.gate("departure")
        self.assertEqual(self.movement().actual_departure, self.moment(1, 9))

    def test_student_leaves_with_a_signed_pass_and_returns_on_time(self):
        link = self.request_pass()
        self.assert_public_page(active=False, departed=False)

        # Nothing is approved until every required person has agreed.
        response = self.approve(self.senior)
        self.assertContains(response, "Guardian consent is required")
        self.assertEqual(self.exeat.status, Exeat.Status.PENDING)

        # Opening the link, as a phone's preview does, must not use the answer.
        self.assertEqual(self.browser().get(link, secure=True).status_code, 200)
        self.exeat.refresh_from_db()
        self.assertFalse(self.exeat.guardian_decision)
        self.give_consent(link)

        response = self.approve(self.senior)
        self.assertContains(response, "Sign-off needed before approval: Medical.")
        self.assertEqual(self.exeat.status, Exeat.Status.PENDING)
        self.give_medical_sign_off()

        self.approve(self.other_housemaster)
        self.assertEqual(self.exeat.status, Exeat.Status.PENDING)
        # The housemaster made the request, so someone else approves it (D37).
        self.approve(self.housemaster)
        self.assertEqual(self.exeat.status, Exeat.Status.PENDING)
        self.approve(self.senior)
        self.assertEqual(self.exeat.status, Exeat.Status.APPROVED)
        self.assertEqual(self.exeat.approved_by_user, self.senior)

        # A signed pass does not open the gate the day before.
        self.gate("departure")
        self.assertIsNone(self.movement().actual_departure)
        self.set_time(0, 19)
        entry = self.take_roll_call()[self.student.pk]
        self.assertEqual(entry.status, RollCallEntry.Status.UNMARKED)

        self.set_time(1, 9)
        self.assert_public_page(active=True, departed=False)
        self.gate("departure")
        self.assertEqual(self.movement().actual_departure, self.moment(1, 9))
        self.assertEqual(
            self.movement().departure_recorded_by_user, self.gate_officer
        )
        self.assert_public_page(active=True, departed=True)

        self.set_time(1, 19)
        entries = self.take_roll_call()
        entry = entries[self.student.pk]
        self.assertEqual(entry.status, RollCallEntry.Status.ON_EXEAT)
        self.assertEqual(
            entries[self.roommate.pk].status, RollCallEntry.Status.UNMARKED
        )
        self.post(
            self.housemaster,
            reverse("core:roll_call_update_entry", args=[entry.pk]),
            {"status": RollCallEntry.Status.PRESENT},
        )
        entry.refresh_from_db()
        self.assertEqual(entry.status, RollCallEntry.Status.ON_EXEAT)

        self.set_time(2, 15, 30)
        self.gate("return")
        self.assertEqual(self.movement().actual_return, self.moment(2, 15, 30))
        self.assert_public_page(active=False, departed=False)

        self.set_time(2, 19)
        enqueue_overdue_exeat_reminders()
        self.assertEqual(self.late_alerts(), [])
        self.assertFalse(LateReturnIncident.objects.exists())
        self.assertEqual(self.guardian_texts(SMSDelivery.EventType.OVERDUE), 0)
        entry = self.take_roll_call()[self.student.pk]
        self.assertEqual(entry.status, RollCallEntry.Status.UNMARKED)

        # One text for each step, and the pass cannot be used twice.
        for event_type in (
            SMSDelivery.EventType.REQUESTED,
            SMSDelivery.EventType.APPROVED,
            SMSDelivery.EventType.DEPARTURE,
            SMSDelivery.EventType.RETURN,
        ):
            with self.subTest(event_type=event_type):
                self.assertEqual(self.guardian_texts(event_type), 1)
        self.gate("departure")
        self.assertEqual(self.movement().actual_departure, self.moment(1, 9))

    def test_overdue_student_is_escalated_until_the_late_return_is_recorded(self):
        self.leave_with_approved_pass()

        self.set_time(2, 15, 45)
        enqueue_overdue_exeat_reminders()
        self.assertEqual(self.late_alerts(), [])

        # The alert job runs every 15 minutes but must alert only once.
        missed = [("housemaster", MISSED_RETURN)]
        for minute in (15, 30):
            self.set_time(2, 16, minute)
            enqueue_overdue_exeat_reminders()
            self.assertEqual(self.late_alerts(), missed)
            self.assertEqual(self.guardian_texts(SMSDelivery.EventType.OVERDUE), 1)
        self.assertFalse(LateReturnIncident.objects.exists())

        self.set_time(2, 18)
        enqueue_overdue_exeat_reminders()
        incident = LateReturnIncident.objects.get()
        self.assertEqual(
            incident.escalation_level,
            LateReturnIncident.Escalation.SENIOR_HOUSEMASTER,
        )
        self.assertIn(("senior", INCIDENT_OPENED), self.late_alerts())
        self.assertNotIn(("headmaster", INCIDENT_OPENED), self.late_alerts())
        entry = self.take_roll_call()[self.student.pk]
        self.assertEqual(entry.status, RollCallEntry.Status.ON_EXEAT)
        self.assert_public_page(active=True, departed=True, expired=True)

        self.set_time(2, 22)
        enqueue_overdue_exeat_reminders()
        incident.refresh_from_db()
        self.assertEqual(
            incident.escalation_level, LateReturnIncident.Escalation.HEADMASTER
        )
        self.assertIn(("headmaster", INCIDENT_OPENED), self.late_alerts())

        self.set_time(2, 22, 30)
        self.gate("return")
        incident = LateReturnIncident.objects.get()
        self.assertEqual(incident.actual_return, self.moment(2, 22, 30))
        self.assert_public_page(active=False, departed=False)

        alerts = self.late_alerts()
        self.set_time(3, 5)
        enqueue_overdue_exeat_reminders()
        self.assertEqual(self.late_alerts(), alerts)
        self.assertEqual(self.guardian_texts(SMSDelivery.EventType.OVERDUE), 1)
        entry = self.take_roll_call(RollCallSession.SessionType.MORNING)[
            self.student.pk
        ]
        self.assertEqual(entry.status, RollCallEntry.Status.UNMARKED)

"""Tests for recording who takes a child out of school (D46)."""

import json
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import auth, create_staff, login, token_from
from core.models import (
    Exeat,
    ExeatMovement,
    SMSConfiguration,
    SMSDelivery,
    StaffRole,
)
from core.services.student_contacts import (
    BLOCKED_COLLECTOR_MESSAGE,
    REFUSED_COLLECTOR_MESSAGE,
    handover_options,
    resolve_handover,
)
from core.test_student_contacts import NO, UNCONFIRMED, ContactsTestCase

KIND = ExeatMovement.Handover


class HandoverTestCase(ContactsTestCase):
    def setUp(self):
        self.gate = create_staff("handover-gate", role=StaffRole.GATE_OFFICER)
        now = timezone.now()
        self.exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timedelta(minutes=5),
            expected_return=now + timedelta(hours=2),
            destination="Town",
            reason="Dental appointment",
        )
        self.exeat.status = Exeat.Status.APPROVED
        self.exeat.approved_by_user = self.admin
        self.exeat.save()

    def departed(self):
        return ExeatMovement.objects.filter(
            exeat=self.exeat, actual_departure__isnull=False
        ).first()


class HandoverRuleTests(HandoverTestCase):
    def test_a_contact_is_recorded_with_name_relationship_and_phone(self):
        self.add()
        guardian = handover_options(self.student)[0][-1].guardian

        handover = resolve_handover(self.student, f"contact:{guardian.pk}")

        self.assertEqual(
            (handover.kind, handover.name, handover.relationship, handover.phone),
            (KIND.CONTACT, "Grace Boateng", "Relative", "+233200000303"),
        )

    def test_a_student_may_leave_alone(self):
        self.assertEqual(resolve_handover(self.student, "alone").kind, KIND.ALONE)

    def test_blocked_people_are_listed_apart_and_refused(self):
        self.block(self.second)

        allowed, blocked = handover_options(self.student)

        self.assertEqual([entry.guardian for entry in allowed], [self.main])
        self.assertEqual([entry.guardian for entry in blocked], [self.second])
        with self.assertRaisesMessage(ValidationError, BLOCKED_COLLECTOR_MESSAGE):
            resolve_handover(self.student, f"contact:{self.second.pk}")

    def test_someone_who_may_not_collect_is_not_offered_and_is_refused(self):
        self.add(can_collect=NO)
        grace = self.student.contacts.get().guardian

        allowed, _ = handover_options(self.student)

        self.assertNotIn(grace, [entry.guardian for entry in allowed])
        with self.assertRaisesMessage(ValidationError, REFUSED_COLLECTOR_MESSAGE):
            resolve_handover(self.student, f"contact:{grace.pk}")
        # Naming them as "someone else" must not get round it.
        with self.assertRaisesMessage(ValidationError, REFUSED_COLLECTOR_MESSAGE):
            resolve_handover(
                self.student, "other", name="grace  boateng", note="Office: Ama"
            )

    def test_an_unconfirmed_contact_is_offered(self):
        allowed, _ = handover_options(self.student)

        self.assertEqual(allowed[0].can_collect, UNCONFIRMED)

    def test_someone_else_needs_a_name_and_who_approved_it(self):
        for details in ({"name": "Kofi Owusu"}, {"note": "Office: Ama"}):
            with self.subTest(details), self.assertRaises(ValidationError):
                resolve_handover(self.student, "other", **details)

        handover = resolve_handover(
            self.student,
            "other",
            name="  Kofi   Owusu ",
            phone="0244000111",
            note="Approved by Mrs Ama",
        )

        self.assertEqual(
            (handover.kind, handover.name, handover.note),
            (KIND.OTHER, "Kofi Owusu", "Approved by Mrs Ama"),
        )

    def test_a_blocked_phone_is_refused_under_another_name(self):
        self.block(self.second)

        with self.assertRaisesMessage(ValidationError, BLOCKED_COLLECTOR_MESSAGE):
            resolve_handover(
                self.student,
                "other",
                name="Uncle Joe",
                phone="0200000302",
                note="Office: Ama",
            )

    def test_a_stranger_or_an_empty_choice_is_refused(self):
        stranger = create_staff("handover-other").pk
        for choice in ("", "contact:not-a-person", f"contact:{stranger}", "nobody"):
            with self.subTest(choice), self.assertRaises(ValidationError):
                resolve_handover(self.student, choice)


@override_settings(EXEAT_ALLOWED_START_HOUR=0, EXEAT_ALLOWED_END_HOUR=24)
class HandoverPageTests(HandoverTestCase):
    def setUp(self):
        super().setUp()
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        self.client.force_login(self.gate)

    def leave(self, route="core:gate_terminal_action", **data):
        return self.client.post(
            reverse(route, args=[self.exeat.pk, "departure"]), data, follow=True
        )

    def parent_text(self):
        return SMSDelivery.objects.get(
            exeat=self.exeat,
            event_type=SMSDelivery.EventType.DEPARTURE,
            phone_number=self.main.phone_number,
        ).message

    def test_nothing_is_recorded_until_someone_says_who_is_collecting(self):
        card = f"{reverse('core:gate_security')}?q={self.exeat.exeat_number}"
        for route in ("core:gate_terminal_action", "core:exeat_action"):
            with self.subTest(route):
                self.client.force_login(self.admin)

                response = self.leave(route)

                self.assertRedirects(response, card)
                self.assertContains(response, "Say who is collecting")
                self.assertIsNone(self.departed())

    def test_the_gate_page_opens_on_the_pass_it_was_sent(self):
        response = self.client.get(
            reverse("core:gate_security"), {"q": self.exeat.exeat_number}
        )

        self.assertContains(response, f'value="{self.exeat.exeat_number}"')
        self.assertContains(response, 'hx-trigger="load,')

    def test_the_card_offers_contacts_and_warns_about_blocked_people(self):
        self.add()
        self.block(self.second)

        response = self.client.get(
            reverse("core:gate_verify_pass"), {"q": self.exeat.exeat_number}
        )

        self.assertContains(response, "Who is collecting")
        self.assertContains(response, "Grace Boateng")
        self.assertContains(response, "Efua Mensah")
        self.assertContains(response, "not confirmed to collect")
        self.assertContains(response, "Leaving on their own")
        self.assertContains(response, "Kojo Mensah: Must not collect")
        self.assertNotContains(response, f"contact:{self.second.pk}")

    def test_the_record_and_the_parents_text_name_the_collector(self):
        self.add()
        grace = self.student.contacts.get().guardian

        self.leave(handover=f"contact:{grace.pk}")

        movement = self.departed()
        self.assertEqual(movement.collected_by_label, "Grace Boateng (Relative)")
        self.assertIn("has left school with Grace Boateng.", self.parent_text())

    def test_the_parents_text_says_when_the_child_left_alone(self):
        self.leave(handover="alone")

        self.assertEqual(self.departed().collected_by_label, "Left on their own")
        self.assertIn("has left school on their own.", self.parent_text())

    def test_the_exeat_list_action_records_the_collector_too(self):
        self.client.force_login(self.admin)

        self.leave("core:exeat_action", handover="alone")

        self.assertEqual(self.departed().handover_kind, KIND.ALONE)

    def test_a_blocked_person_cannot_take_the_child(self):
        self.block(self.second)

        response = self.leave(handover=f"contact:{self.second.pk}")

        self.assertContains(response, BLOCKED_COLLECTOR_MESSAGE)
        self.assertIsNone(self.departed())

    def test_the_exeat_page_shows_who_collected(self):
        self.leave(
            handover="other",
            collector_name="Kofi Owusu",
            collector_phone="0244000111",
            handover_note="Approved by Mrs Ama",
        )
        self.client.force_login(self.admin)

        response = self.client.get(reverse("core:exeat_detail", args=[self.exeat.pk]))

        self.assertContains(response, "Kofi Owusu")
        self.assertContains(response, "Approved by Mrs Ama")


@override_settings(EXEAT_ALLOWED_START_HOUR=0, EXEAT_ALLOWED_END_HOUR=24)
class HandoverApiTests(HandoverTestCase):
    def depart(self, **data):
        token = token_from(login(self.client, "handover-gate"))
        return self.client.post(
            "/api/v1/gate/depart/",
            data=json.dumps({"exeat_id": str(self.exeat.pk), **data}),
            content_type="application/json",
            **auth(token),
        )

    def test_the_current_app_may_leave_the_collector_out(self):
        response = self.depart()

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.departed().handover_kind, "")

    def test_the_app_may_send_the_collector(self):
        response = self.depart(handover=f"contact:{self.main.pk}")

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            response.json()["data"]["movement"]["collected_by"], "Efua Mensah"
        )

    def test_the_app_is_refused_a_blocked_collector(self):
        self.block(self.second)

        response = self.depart(handover=f"contact:{self.second.pk}")

        self.assertEqual(response.status_code, 409, response.content)
        self.assertIsNone(self.departed())

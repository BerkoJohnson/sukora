"""Tests for the guardian SMS page while SMS dispatch is paused.

Pausing SMS is how the school protects a running-out quota or rides through a
broker outage. The queues still have to be readable and decidable during that
window, but nothing new may leave the school - so the compose controls
disappear, the sidebar says why, and a hand-built POST is refused as well.

Approved 2026-11-05 as "read-only page, controls blocked": the sidebar entry
stays and is greyed rather than vanishing, because the queues below it are the
reason a senior account opens this page at all.
"""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import (
    Dormitory,
    GroupSMSCampaign,
    Guardian,
    House,
    Programme,
    SMSConfiguration,
    SMSDelivery,
    Student,
)
from core.services.group_sms import create_group_sms_campaign
from core.testing import create_active_calendar

User = get_user_model()

MESSAGE = "Collect your ward by 6 pm; the hostel is being fumigated."
PAUSED_NAV_NOTE = "SMS paused"


class PausedGroupSmsPageTests(TestCase):
    def setUp(self):
        patcher = patch("core.services.group_sms.enqueue_sms_delivery_task")
        self.queue_task = patcher.start()
        self.addCleanup(patcher.stop)
        create_active_calendar()
        self.admin = User.objects.create_superuser(
            username="paused-admin", password="password123"
        )
        self.other_admin = User.objects.create_superuser(
            username="paused-second-admin", password="password123"
        )
        house = House.objects.create(name="Panthers")
        dormitory = Dormitory.objects.create(
            house=house,
            name="Block C",
            gender=Dormitory.GenderBlock.FEMALE,
            capacity=10,
        )
        guardian = Guardian.objects.create(
            full_name="Akosua Boateng", phone_number="233240000200"
        )
        Student.objects.create(
            admission_no="PAUSE001",
            index_number="IPAUSE001",
            full_name="Abena Boateng",
            gender=Student.Gender.FEMALE,
            programme=Programme.objects.create(name="Science", code="SC"),
            house=house,
            dormitory=dormitory,
            guardian=guardian,
        )
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})

    def _url(self, user=None):
        self.client.force_login(user or self.admin)
        return reverse("core:group_sms")

    def _pending_campaign(self):
        return create_group_sms_campaign(
            actor=self.other_admin,
            scope=GroupSMSCampaign.Scope.ALL_BOARDERS,
            house=None,
            message=MESSAGE,
        )

    def test_the_page_reads_as_paused_and_hides_the_compose_controls(self):
        response = self.client.get(self._url())

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["sms_enabled"])
        self.assertContains(response, PAUSED_NAV_NOTE)
        self.assertNotContains(response, "Preview recipients")
        self.assertNotContains(response, "Send to guardians now")

    def test_the_approval_queue_is_still_offered_while_sms_is_paused(self):
        self._pending_campaign()

        response = self.client.get(self._url())

        self.assertContains(response, "Approve and queue")

    def test_a_rejection_is_still_recorded_while_sms_is_paused(self):
        campaign = self._pending_campaign()

        response = self.client.post(
            self._url(),
            {
                "action": "reject",
                "campaign_id": campaign.pk,
                "decision_note": "Fumigation is tomorrow, not today.",
            },
            follow=True,
        )

        campaign.refresh_from_db()
        self.assertEqual(campaign.status, GroupSMSCampaign.Status.REJECTED)
        self.assertContains(response, "Campaign rejected")

    def test_a_new_campaign_cannot_be_submitted_while_sms_is_paused(self):
        response = self.client.post(
            self._url(),
            {
                "action": "submit",
                "scope": GroupSMSCampaign.Scope.ALL_BOARDERS,
                "message": MESSAGE,
            },
            follow=True,
        )

        self.assertEqual(GroupSMSCampaign.objects.count(), 0)
        self.assertContains(response, "paused")

    def test_an_emergency_broadcast_cannot_be_sent_while_sms_is_paused(self):
        response = self.client.post(
            self._url(),
            {
                "action": "emergency_send",
                "emergency-scope": GroupSMSCampaign.Scope.ALL_BOARDERS,
                "emergency-message": MESSAGE,
                "emergency-reason": "Hostel water burst this morning.",
            },
            follow=True,
        )

        self.assertEqual(GroupSMSCampaign.objects.count(), 0)
        self.assertEqual(SMSDelivery.objects.count(), 0)
        self.assertContains(response, "paused")

    def test_the_sidebar_greys_the_entry_instead_of_removing_it(self):
        self.client.force_login(self.admin)

        response = self.client.get("/", follow=True)

        self.assertFalse(response.context["sms_enabled"])
        self.assertTrue(response.context["can_send_guardian_sms"])
        self.assertContains(response, PAUSED_NAV_NOTE)
        self.assertContains(response, 'href="/reports/sms-group/"')

    def test_the_sidebar_note_disappears_when_sms_is_switched_back_on(self):
        SMSConfiguration.objects.update_or_create(
            pk=1, defaults={"enabled": True}
        )
        self.client.force_login(self.admin)

        response = self.client.get("/", follow=True)

        self.assertTrue(response.context["sms_enabled"])
        self.assertNotContains(response, PAUSED_NAV_NOTE)
        self.assertContains(response, 'href="/reports/sms-group/"')

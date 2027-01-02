"""Tests for parent sign-in by a texted code (D52)."""

import re
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import create_school, create_staff, create_student
from core.models import (
    ClassGroup,
    Guardian,
    ParentSignInCode,
    SchoolConfiguration,
    SMSConfiguration,
    SMSDelivery,
    StaffRole,
    Student,
    StudentContact,
)
from core.services import parent_portal

PHONE = "+233244000111"
LOCAL_PHONE = "0244000111"


class ParentPortalTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_school()
        SchoolConfiguration.objects.update_or_create(
            pk=1, defaults={"parent_sign_in_enabled": True, "short_name": "DEMO"}
        )
        cls.parent = Guardian.objects.create(
            full_name="Efua Mensah", phone_number=PHONE
        )
        cls.classroom = ClassGroup.objects.create(name="P4")
        cls.child = create_student("PP-1", full_name="Kojo Mensah")
        Student.objects.filter(pk=cls.child.pk).update(
            guardian=cls.parent, class_group=cls.classroom
        )
        cls.other = create_student("PP-2", full_name="Ama Stranger")

    def setUp(self):
        cache.clear()
        on = mock.patch.object(SMSConfiguration, "is_enabled", return_value=True)
        on.start()
        self.addCleanup(on.stop)
        dispatch = mock.patch(
            "core.services.parent_portal.enqueue_sms_delivery_task"
        )
        self.dispatch = dispatch.start()
        self.addCleanup(dispatch.stop)

    def ask(self, phone=LOCAL_PHONE):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                reverse("core:parent_sign_in"), {"phone": phone}
            )

    def texted_code(self):
        delivery = SMSDelivery.objects.filter(
            event_type=SMSDelivery.EventType.PARENT_SIGN_IN
        ).latest("created_at")
        message, problem = parent_portal.sms_with_new_code(delivery)
        self.assertEqual(problem, "")
        return re.search(r"\b\d{6}\b", message).group()

    def enter(self, code):
        return self.client.post(reverse("core:parent_code"), {"code": code})

    def sign_in(self):
        self.ask()
        return self.enter(self.texted_code())

    def home(self):
        return self.client.get(reverse("core:parent_home"))


class SignInTests(ParentPortalTestCase):
    def test_a_parent_sees_their_own_child_only(self):
        self.assertRedirects(self.sign_in(), reverse("core:parent_home"))

        response = self.home()

        self.assertContains(response, "Kojo Mensah")
        self.assertContains(response, "P4")
        self.assertNotContains(response, "Ama Stranger")

    def test_the_stored_text_never_holds_the_code(self):
        self.ask()
        code = self.texted_code()

        delivery = SMSDelivery.objects.get()
        self.assertIn(parent_portal.HIDDEN_CODE, delivery.message)
        self.assertNotIn(code, delivery.message)
        self.assertNotEqual(ParentSignInCode.objects.get().code_hash, code)
        self.dispatch.assert_called_once_with(str(delivery.pk))

    def test_an_unknown_number_gets_the_same_answer_and_no_text(self):
        known = self.ask()
        unknown = self.ask("0200000000")

        self.assertEqual(unknown.status_code, known.status_code)
        self.assertEqual(unknown.url, known.url)
        self.assertEqual(SMSDelivery.objects.count(), 1)

    def test_a_wrong_code_fails_and_five_wrong_codes_spend_the_real_one(self):
        self.ask()
        code = self.texted_code()
        wrong = "000000" if code != "000000" else "111111"

        for _ in range(parent_portal.MAX_ATTEMPTS):
            self.assertEqual(self.enter(wrong).status_code, 400)

        self.assertEqual(self.enter(code).status_code, 400)
        self.assertEqual(self.home().status_code, 302)

    def test_an_old_code_no_longer_works(self):
        self.ask()
        code = self.texted_code()
        ParentSignInCode.objects.update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )

        self.assertEqual(self.enter(code).status_code, 400)

    def test_a_code_works_once(self):
        self.ask()
        code = self.texted_code()

        self.assertEqual(parent_portal.check_code(LOCAL_PHONE, code), PHONE)
        self.assertIsNone(parent_portal.check_code(LOCAL_PHONE, code))

    def test_one_number_gets_only_a_few_codes_an_hour(self):
        for _ in range(parent_portal.CODES_PER_HOUR + 2):
            self.ask()

        self.assertEqual(SMSDelivery.objects.count(), parent_portal.CODES_PER_HOUR)

    def test_taking_the_number_off_the_record_ends_access(self):
        self.sign_in()
        Student.objects.filter(pk=self.child.pk).update(guardian=None)

        self.assertRedirects(self.home(), reverse("core:parent_sign_in"))

    def test_a_blocked_number_does_not_see_that_child(self):
        blocked = Guardian.objects.create(
            full_name="Blocked Person", phone_number="+233244999888"
        )
        StudentContact.objects.create(
            student=self.child,
            guardian=blocked,
            is_blocked=True,
            blocked_reason="Court order",
            can_collect=StudentContact.Collection.NO,
        )
        Guardian.objects.filter(pk=self.parent.pk).update(
            alt_phone_number="+233244999888"
        )

        self.assertEqual(parent_portal.children_for("+233244999888"), [])

    def test_signing_out_closes_the_page(self):
        self.sign_in()
        self.client.post(reverse("core:parent_sign_out"))

        self.assertEqual(self.home().status_code, 302)

    def test_a_session_does_not_carry_to_another_school(self):
        self.sign_in()
        session = self.client.session
        session["parent_portal_phone"] = {"phone": PHONE, "schema": "another"}
        session.save()

        self.assertEqual(self.home().status_code, 302)

    def test_a_parent_session_opens_no_staff_page(self):
        self.sign_in()

        response = self.client.get(reverse("core:pupil_records"))

        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)


class BrowserTests(ParentPortalTestCase):
    def test_the_page_lets_a_browser_say_where_the_form_came_from(self):
        # With "no-referrer" a browser posts Origin: null and CSRF refuses it.
        # The test client sends no Origin, so only the tag can be checked here.
        response = self.client.get(reverse("core:parent_sign_in"))

        self.assertContains(response, 'content="same-origin"')


class SwitchTests(ParentPortalTestCase):
    def test_nothing_is_sent_while_sign_in_is_off(self):
        SchoolConfiguration.objects.update(parent_sign_in_enabled=False)

        response = self.client.get(reverse("core:parent_sign_in"))
        self.ask()

        self.assertContains(response, "has not opened parent sign-in")
        self.assertFalse(SMSDelivery.objects.exists())

    def test_only_an_administrator_turns_it_on(self):
        SchoolConfiguration.objects.update(parent_sign_in_enabled=False)
        url = reverse("core:parent_portal_settings")
        self.client.force_login(create_staff("pp-teacher", role=StaffRole.TEACHER))
        self.client.post(url, {"enabled": "on"})
        self.assertFalse(SchoolConfiguration.get_solo().parent_sign_in_enabled)

        self.client.force_login(create_staff("pp-admin", role=StaffRole.ADMIN))
        self.client.post(url, {"enabled": "on"})

        self.assertTrue(SchoolConfiguration.get_solo().parent_sign_in_enabled)
        self.assertContains(self.client.get(url), "Share this with parents")

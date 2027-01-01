"""Sending codes by text and email, and inviting many people at once (D38)."""

import io
import smtplib
from contextlib import contextmanager
from unittest.mock import patch

import requests
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from core.models import (
    AuditEvent,
    Campus,
    SMSConfiguration,
    SMSDelivery,
    SMSOptOut,
    StaffInvite,
    StaffRole,
)
from core.services.sms import sms_segment_count
from core.services.staff_invites import HIDDEN_CODE, find_open_invite
from core.tasks import _dispatch_queued_sms_deliveries_for_current_tenant as run_job
from core.test_staff_invites import CODE, PAGE, InviteFixture

User = get_user_model()
UPLOAD = "core:staff_invites_upload"
CONSOLE = "django.core.mail.backends.console.EmailBackend"
CRON = {
    "CELERY_TASK_ALWAYS_EAGER": True,
    "SMS_DEFER_DISPATCH_IN_EAGER_MODE": True,
    "BACKGROUND_JOBS_ENABLED": False,
}


# The website leaves messages for the two-minute job, as on the live server.
@override_settings(**CRON)
class SendingFixture(InviteFixture):
    def setUp(self):
        super().setUp()
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        self.texts = []

    @contextmanager
    def provider(self, accepts=True):
        def send(phone, message, *, delivery_id=None):
            self.texts.append((phone, message))
            SMSDelivery.objects.filter(pk=delivery_id).update(
                **(
                    {"provider_reference": "ref"}
                    if accepts
                    else {"status": SMSDelivery.Status.FAILED}
                )
            )
            return accepts

        with patch("core.services.sms.send_sms", side_effect=send):
            yield

    def ask(self, **fields):
        with self.captureOnCommitCallbacks(execute=True):
            return self.signed_in(self.admin).post(
                reverse(PAGE),
                {
                    "role": "TEACHER", "first_name": "Esi",
                    "phone_number": "0244123456", "email": "esi@school.test",
                    "send_by": "sms", **fields,
                },
            )

    def again(self, invite):
        with self.captureOnCommitCallbacks(execute=True):
            self.signed_in(self.admin).post(
                reverse("core:staff_invite_send_again", args=[invite.pk])
            )

    def sending(self):
        page = self.signed_in(self.admin).get(reverse(PAGE))
        return page.context["invites"][0].sending


class TextTests(SendingFixture):
    def test_the_real_code_is_only_in_the_text_that_goes_out(self):
        self.assertRedirects(self.ask(), reverse(PAGE))
        delivery = SMSDelivery.objects.get()
        self.assertEqual(self.sending(), "waiting")
        with self.provider():
            run_job()
        ((phone, message),) = self.texts
        code = CODE.search(message).group()
        self.assertEqual(phone, "+233244123456")
        self.assertIn("Esi, you are invited to join SUKORA as Teacher. Open ", message)
        self.assertIn("/join/ and enter code EDEN-", message)
        self.assertIn("within 7 days. Do not share this code.", message)
        delivery.refresh_from_db()
        self.assertIn(HIDDEN_CODE, delivery.message)
        self.assertNotIn(code, delivery.message)
        self.assertEqual(delivery.segment_count, sms_segment_count(message))
        self.assertEqual(self.sending(), "sent")
        self.assertEqual(find_open_invite(code), StaffInvite.objects.get())
        self.assertEqual(self.join(code).status_code, 302)
        for event in AuditEvent.objects.all():
            self.assertNotIn(code[:9], str(vars(event)))

    @override_settings(
        SMS_ONLINE_GH_API_KEY="provider-secret", ADMINS=["ops@example.test"]
    )
    def test_error_emails_never_hold_the_code_or_the_provider_key(self):
        self.ask()
        with patch(
            "core.services.sms.requests.post", side_effect=requests.ConnectionError
        ) as post:
            run_job()
        code = CODE.search(post.call_args.kwargs["data"]["text"]).group()
        self.assertEqual(self.sending(), "unsure")
        (report,) = mail.outbox
        whole = report.body + str(report.alternatives)
        self.assertIn("SMSOnlineGH request failed", whole)
        self.assertNotIn(code, whole)
        self.assertNotIn("provider-secret", whole)

    def test_send_again_makes_a_new_code_and_stops_the_old_one(self):
        self.ask()
        invite = StaffInvite.objects.get()
        self.again(invite)
        self.assertEqual(SMSDelivery.objects.count(), 1, "still waiting")
        with self.provider():
            run_job()
            self.again(invite)
            run_job()
        first, second = (CODE.search(message).group() for _, message in self.texts)
        self.assert_stopped(first)
        self.assertEqual(self.join(second).status_code, 302)

    def test_a_cancelled_invitation_is_not_texted(self):
        self.ask()
        invite = StaffInvite.objects.get()
        self.signed_in(self.admin).post(
            reverse("core:staff_invite_cancel", args=[invite.pk])
        )
        with self.provider():
            run_job()
            # Even when the text was put back in the queue by hand.
            SMSDelivery.objects.update(status=SMSDelivery.Status.QUEUED)
            run_job()
        self.assertEqual(self.texts, [])
        self.assertEqual(SMSDelivery.objects.get().status, SMSDelivery.Status.FAILED)

    def test_a_refused_text_is_shown_as_not_sent(self):
        self.ask()
        with self.provider(accepts=False):
            run_job()
        self.assertEqual(self.sending(), "failed")
        self.assertContains(
            self.signed_in(self.admin).get(reverse(PAGE)), "Not sent"
        )

    def test_numbers_that_asked_for_no_texts_get_none(self):
        self.ask()
        SMSOptOut.objects.create(
            phone_number="+233244123456", active=True, reason="Asked"
        )
        with self.provider():
            run_job()
        self.assertEqual(self.texts, [])
        self.assertContains(self.ask(), "This number asked for no text messages.")
        self.assertEqual(StaffInvite.objects.count(), 1)

    def test_text_is_not_offered_when_it_is_off_or_used_up(self):
        with patch("core.services.staff_invites.sms_quota_allows", return_value=False):
            self.assertContains(self.ask(), "no text messages left this month")
        SMSConfiguration.objects.update(enabled=False)
        page = self.signed_in(self.admin).get(reverse(PAGE))
        self.assertNotContains(page, 'value="sms"')
        self.ask()
        response = self.send(
            self.admin, "post", "staff_invites",
            {"role": "TEACHER", "phone_number": "0244123456", "send_by": "sms"},
        )
        self.assertIn("send_by", response.json()["error"]["fields"])
        self.assertFalse(StaffInvite.objects.exists())
        self.assertFalse(SMSDelivery.objects.exists())

    def test_the_app_can_send_a_text_and_never_sees_the_code(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.send(
                self.admin, "post", "staff_invites",
                {"role": "TEACHER", "phone_number": "0244123456", "send_by": "sms"},
            )
        self.assertEqual(response.status_code, 201)
        data = response.json()["data"]
        self.assertNotIn("code", data)
        self.assertEqual((data["send_by"], data["sending"]), ("sms", "waiting"))
        with self.provider():
            run_job()
        self.assertEqual(len(self.texts), 1)


class EmailTests(SendingFixture):
    def test_an_email_goes_out_once_with_a_working_code(self):
        SMSConfiguration.objects.update(enabled=False)
        self.ask(send_by="email", first_name="Esi & Co")
        self.assertEqual(self.sending(), "waiting")
        self.assertEqual(mail.outbox, [])
        run_job()
        run_job()
        (message,) = mail.outbox
        self.assertEqual(message.to, ["esi@school.test"])
        self.assertIn("Hello Esi & Co,", message.body)
        code = CODE.search(message.body).group()
        self.assertIn(code, message.alternatives[0][0])
        self.assertNotIn(code, message.subject)
        self.assertEqual(self.sending(), "sent")
        self.again(StaffInvite.objects.get())
        run_job()
        self.assert_stopped(code)
        new_code = CODE.search(mail.outbox[1].body).group()
        self.assertEqual(self.join(new_code).status_code, 302)

    @override_settings(SMS_DEFER_DISPATCH_IN_EAGER_MODE=False)
    def test_an_email_starts_at_once_where_there_is_no_two_minute_job(self):
        self.ask(send_by="email")
        self.assertEqual(len(mail.outbox), 1)

    def test_a_failed_email_can_be_sent_again(self):
        self.ask(send_by="email")
        with patch(
            "core.services.staff_invites.EmailMultiAlternatives"
        ) as message, self.assertLogs("core.services.staff_invites") as logs:
            message.return_value.send.side_effect = OSError("no answer")
            run_job()
        code = CODE.search(message.call_args.kwargs["body"]).group()
        self.assertNotIn(code, "".join(logs.output))
        self.assertEqual(self.sending(), "failed")
        self.again(StaffInvite.objects.get())
        run_job()
        self.assertEqual(self.sending(), "sent")

    def test_a_failed_email_says_why_without_the_raw_error(self):
        self.ask(send_by="email")
        for error, words in (
            (smtplib.SMTPAuthenticationError(535, b"secret"), "refused SUKORA"),
            (smtplib.SMTPServerDisconnected("secret"), "cut the connection"),
            (TimeoutError("secret"), "could not be reached"),
            (
                smtplib.SMTPRecipientsRefused({"esi@school.test": (550, b"secret")}),
                "refused this address",
            ),
            (
                smtplib.SMTPRecipientsRefused({"esi@school.test": (450, b"secret")}),
                "It was not sent.",
            ),
            (smtplib.SMTPDataError(550, b"secret"), "It was not sent."),
        ):
            with self.subTest(type(error).__name__), patch(
                "core.services.staff_invites.EmailMultiAlternatives.send",
                side_effect=error,
            ), self.assertLogs("core.services.staff_invites"):
                run_job()
                page = self.signed_in(self.admin).get(reverse(PAGE))
                self.assertIn(words, page.context["invites"][0].not_sent_reason)
                self.assertContains(page, "Not sent")
                self.assertNotContains(page, "secret")
            self.again(StaffInvite.objects.get())
        run_job()
        self.assertEqual(self.sending(), "sent")
        self.assertEqual(StaffInvite.objects.get().email_error, "")

    def test_email_is_not_offered_without_a_mail_service(self):
        with override_settings(EMAIL_BACKEND=CONSOLE):
            page = self.signed_in(self.admin).get(reverse(PAGE))
            self.assertNotContains(page, 'value="email"')
            self.ask(send_by="email")
        self.assertFalse(StaffInvite.objects.exists())


class UploadTests(SendingFixture):
    HEADERS = ("Name", "Role", "Phone", "Email", "House", "Campus")

    def check(self, *rows, headers=HEADERS, send_first="sms", name="staff.xlsx"):
        workbook = Workbook()
        for row in (headers, *rows):
            workbook.active.append(row)
        data = io.BytesIO()
        workbook.save(data)
        self.sender = self.signed_in(self.admin)
        return self.sender.post(
            reverse(UPLOAD),
            {
                "action": "check", "send_first": send_first,
                "staff_file": SimpleUploadedFile(name, data.getvalue()),
            },
        )

    def confirm(self):
        with self.captureOnCommitCallbacks(execute=True):
            return self.sender.post(reverse(UPLOAD), {"action": "send"})

    def problems(self, response):
        return [row.problems for row in response.context["checked"].rows]

    def test_everyone_is_invited_after_the_sender_agrees(self):
        response = self.check(
            # Excel turns 0244123456 into the number 244123456.
            ("Ama Serwaa Mensah", "teacher", 244123456, None, None, None),
            ("Kojo Boateng", "Housemistress", "0201234567", "", "alpha", ""),
            ("Yaa Asante", "Bursar", "", "yaa@school.test", "", ""),
        )
        self.assertEqual(self.problems(response), [[], [], []])
        self.assertContains(response, "2 by text message, about")
        self.assertContains(response, "1 by email")
        self.assertFalse(StaffInvite.objects.exists())

        self.assertRedirects(self.confirm(), reverse(PAGE))
        self.assertEqual(StaffInvite.objects.count(), 3)
        ama = StaffInvite.objects.get(last_name="Mensah")
        self.assertEqual(ama.first_name, "Ama Serwaa")
        self.assertEqual(ama.phone_number, "+233244123456")
        kojo = StaffInvite.objects.get(last_name="Boateng")
        self.assertEqual((kojo.role, kojo.house), (StaffRole.HOUSEMASTER, self.house))
        with self.provider():
            run_job()
        self.assertEqual((len(self.texts), len(mail.outbox)), (2, 1))
        # Agreeing twice does not invite anyone twice.
        self.confirm()
        self.assertEqual(StaffInvite.objects.count(), 3)

    def test_one_wrong_row_stops_the_whole_file(self):
        self.invite(phone_number="0244000001")
        self.staff("current", StaffRole.TEACHER)
        User.objects.filter(username="current").update(email="Used@school.test")
        response = self.check(
            ("Good Person", "Teacher", "0244123456", "", "", ""),
            ("Single", "Teacher", "0244123457", "", "", ""),
            ("Big Boss", "Headmaster", "0244123458", "", "", ""),
            ("No Contact", "Teacher", "", "", "", ""),
            ("Short Number", "Teacher", "02441", "", "", ""),
            ("No House", "House Tutor", "0244123459", "", "", ""),
            ("Wrong House", "House Tutor", "0244123460", "", "Gamma", ""),
            ("Extra House", "Teacher", "0244123461", "", "Alpha", ""),
            ("Invited Already", "Teacher", "0244000001", "", "", ""),
            ("Works Here", "Teacher", "", "used@school.test", "", ""),
            ("Twice One", "Teacher", "0244123462", "", "", ""),
            ("Twice Two", "Teacher", "+233 244 123 462", "", "", ""),
        )
        expected = [
            None, "first name and a last name", "not a role you can invite",
            "Add a phone number or an email address", "Enter a full phone number",
            "Choose a house", "no house called", "Leave the house empty",
            "already has an open invitation", "A staff member already uses",
            "more than once", "more than once",
        ]
        for problems, words in zip(self.problems(response), expected, strict=True):
            if words is None:
                self.assertEqual(problems, [])
            else:
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(words, problems[0])
        self.assertNotContains(response, 'value="send"')
        self.confirm()
        self.assertEqual(StaffInvite.objects.count(), 1)

    def test_everything_is_checked_again_when_sending(self):
        self.check(
            ("Ama Mensah", "Teacher", "0244123456", "", "", ""),
            ("Yaa Asante", "Teacher", "0244123457", "", "", ""),
        )
        self.invite(phone_number="0244123457")
        response = self.confirm()
        self.assertContains(response, "already has an open invitation")
        self.assertEqual(StaffInvite.objects.count(), 1)

    def test_the_staff_limit_counts_open_invitations(self):
        self.invite()
        staff = User.objects.filter(is_staff=True, is_active=True).count()
        row = ("Ama Mensah", "Teacher", "0244123456", "", "", "")
        limit = "core.services.staff_invite_import.effective_quota_limit"
        with patch(limit, return_value=staff + 1):
            self.assertContains(self.check(row), "Your plan allows")
            self.confirm()
        self.assertEqual(StaffInvite.objects.count(), 1)
        with patch(limit, return_value=staff + 2):
            self.check(row)
            self.confirm()
        self.assertEqual(StaffInvite.objects.count(), 2)

    def test_several_senior_housemasters_and_campuses_are_chosen(self):
        campus = Campus.objects.create(name="North", code="N")
        response = self.check(
            ("Ama Mensah", "Senior Housemaster", "0244123456", "", "", "All campuses"),
            ("Yaa Asante", "Senior Housemaster", "0244123457", "", "", "North"),
            ("Kojo Boateng", "Teacher", "0244123458", "", "", ""),
            ("Kofi Annan", "Teacher", "0244123459", "", "", "north"),
        )
        problems = self.problems(response)
        self.assertEqual((problems[0], problems[1], problems[3]), ([], [], []))
        self.assertIn("Choose a campus", problems[2][0])
        rows = response.context["checked"].rows
        self.assertTrue(rows[0].details.all_campuses)
        self.assertEqual(rows[3].details.campus, campus)

    def test_files_that_cannot_be_used(self):
        for upload, message in (
            (lambda: self.check(headers=("Name", "Phone")), "needs a Role column"),
            (lambda: self.check(), "no people in it"),
            (lambda: self.check(name="staff.pdf"), "Upload a CSV or Excel"),
            (lambda: self.check(name="staff.csv"), "could not be read"),
            (
                lambda: self.check(
                    *[(f"A B{n}", "Teacher", "", f"{n}@x.test") for n in range(101)]
                ),
                "up to 100 people",
            ),
        ):
            self.assertContains(upload(), message)

    def test_a_csv_file_works_and_the_order_can_be_email_first(self):
        client = self.signed_in(self.admin)
        response = client.post(
            reverse(UPLOAD),
            {
                "action": "check", "send_first": "email",
                "staff_file": SimpleUploadedFile(
                    "s.csv",
                    "Full name,Role,Phone number,E-mail\n"
                    "Ama Mensah,Teacher,0244123456,ama@school.test\n\n".encode(),
                ),
            },
        )
        (row,) = response.context["checked"].rows
        self.assertEqual((row.problems, row.details.send_by), ([], "email"))

    def test_the_blank_list_holds_this_schools_own_choices(self):
        response = self.signed_in(self.admin).get(
            reverse("core:staff_invites_template")
        )
        workbook = load_workbook(io.BytesIO(response.content))
        self.assertEqual(
            [cell.value for cell in workbook["Staff"][1]],
            ["Name", "Role", "Phone", "Email", "House"],
        )
        values = {
            value for row in workbook["Choices"].iter_rows(values_only=True)
            for value in row
        }
        self.assertLessEqual({"Teacher", "Alpha", "Beta"}, values)
        self.assertFalse({"Headmaster", "System Administrator"} & values)

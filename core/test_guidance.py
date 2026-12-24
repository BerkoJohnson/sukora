"""Referring students to the Counsellor, and who may read a guidance case (D31)."""

from datetime import timedelta

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import ProtectedError
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AuditEvent,
    Campus,
    ClassAttendance,
    ClassAttendanceRecord,
    DisciplinaryRecord,
    GuidanceCase,
    GuidanceNote,
    GuidanceReferral,
    SickBayVisit,
    StaffNotification,
    StaffRole,
    Student,
    StudentContact,
)
from core.services import guidance
from core.test_role_flows import RoleFlowFixture
from core.test_school_type_views import SECONDARY_WORDS, visible_text

SECRET = "Private worry about home"
NOTE = "Private counselling note"


class GuidanceFixture(RoleFlowFixture):
    def setUp(self):
        super().setUp()
        self.counsellor = self.staff("counsellor", StaffRole.COUNSELLOR)
        self.teacher = self.staff("teacher", StaffRole.TEACHER, teaches=True)

    def refer(self, student=None, user=None, details=SECRET):
        return guidance.refer_student(
            student or self.boarder,
            actor=user or self.teacher,
            topic=GuidanceReferral.Topic.FAMILY,
            details=details,
        )

    def opened(self, student=None):
        case = guidance.open_case(self.refer(student).case, actor=self.counsellor)
        guidance.add_note(case, actor=self.counsellor, text=NOTE)
        return case

    def page(self, name, *args):
        return reverse(f"core:{name}", args=args)

    def act(self, client, case, action, **data):
        return client.post(
            self.page("guidance_case_action", case.pk, action), data, follow=True
        )

    def on_campus(self, user, campus):
        user.profile.campus = campus
        user.profile.save(update_fields=["campus"])
        return get_user_model().objects.get(pk=user.pk)


class ReferralTests(GuidanceFixture):
    def test_teacher_refers_from_the_student_search(self):
        client = self.signed_in(self.teacher)
        url = self.page("guidance_refer", self.boarder.pk)
        self.assertContains(
            client.get(self.page("teacher_student_lookup"), {"q": "Kofi"}), url
        )
        self.assertContains(client.get(url), "What have you noticed?")
        response = client.post(
            url, {"topic": "family", "details": SECRET}, follow=True
        )
        self.assertContains(response, "Waiting for the Counsellor")
        self.assertContains(response, SECRET)
        referral = GuidanceReferral.objects.get()
        self.assertEqual(referral.referred_by, self.teacher)
        self.assertEqual(referral.case.status, GuidanceCase.Status.NEW)

    def test_alerts_and_history_never_give_the_reason_or_the_name(self):
        case = self.opened()
        guidance.close_case(case, actor=self.counsellor, note=NOTE, outcome="Fine")
        told = StaffNotification.objects.all()
        self.assertEqual({item.user for item in told}, {self.counsellor, self.teacher})
        words = " ".join(f"{item.title} {item.message}" for item in told)
        words += str(
            list(
                AuditEvent.objects.filter(
                    action=AuditEvent.Action.GUIDANCE
                ).values_list("summary", "before", "after", "metadata")
            )
        )
        for private in (SECRET, NOTE, "Fine", "Kofi", "family"):
            self.assertNotIn(private, words)

    def test_who_can_refer_whom(self):
        medical = self.staff("medical", StaffRole.MEDICAL)
        own_house = self.staff("own", StaffRole.HOUSEMASTER, house=self.house)
        other_house = self.staff(
            "other", StaffRole.HOUSEMASTER, house=self.other_house
        )
        can = [
            self.teacher, medical, own_house,
            self.staff("master", StaffRole.FORM_MASTER),
            self.staff("tutor", StaffRole.HOUSE_TUTOR, house=self.house),
            self.staff("senior", StaffRole.SENIOR_HOUSEMASTER, senior=True),
            self.staff("domestic", StaffRole.DOMESTIC_HEAD),
            self.staff("academic", StaffRole.ACADEMIC_HEAD),
            self.staff("admin", StaffRole.ADMIN),
        ]
        cannot = [
            other_house, self.counsellor,
            self.staff("nohouse", StaffRole.HOUSEMASTER),
            self.staff("hod", StaffRole.HOD),
            self.staff("gate", StaffRole.GATE_OFFICER),
            self.staff("bursar", StaffRole.BURSAR),
            self.staff("nobody", StaffRole.UNASSIGNED),
        ]
        url = self.page("guidance_refer", self.boarder.pk)
        for user in can:
            with self.subTest(can=user.username):
                self.assertEqual(self.signed_in(user).get(url).status_code, 200)
        for user in cannot:
            with self.subTest(cannot=user.username):
                self.assertNotEqual(self.signed_in(user).get(url).status_code, 200)
                with self.assertRaises(PermissionDenied):
                    self.refer(user=user)

    def test_a_student_who_left_cannot_be_referred(self):
        Student.all_objects.filter(pk=self.boarder.pk).update(status="Withdrawn")
        response = self.signed_in(self.teacher).get(
            self.page("guidance_refer", self.boarder.pk)
        )
        self.assertEqual(response.status_code, 404)

    def test_same_person_cannot_refer_twice_before_it_is_read(self):
        self.refer()
        client = self.signed_in(self.teacher)
        response = client.post(
            self.page("guidance_refer", self.boarder.pk),
            {"topic": "other", "details": "Again"},
        )
        self.assertContains(response, "You already referred this student")
        self.assertContains(response, "Again")
        self.assertEqual(GuidanceReferral.objects.count(), 1)

    def test_a_referrer_does_not_learn_about_an_existing_case(self):
        case = self.opened()
        house = self.staff("house", StaffRole.HOUSEMASTER, house=self.house)
        referral = self.refer(user=house, details="Seen crying")
        self.assertEqual(referral.case, case)
        client = self.signed_in(house)
        response = client.get(self.page("guidance_referrals"))
        self.assertContains(response, "Waiting for the Counsellor")
        self.assertNotContains(response, SECRET)
        self.assertNotContains(response, NOTE)

    def test_referrer_sees_only_the_outcome_that_was_shared(self):
        case = self.opened()
        client = self.signed_in(self.teacher)
        referrals = self.page("guidance_referrals")
        self.assertContains(client.get(referrals), "With the Counsellor")
        guidance.close_case(
            case, actor=self.counsellor, note="Closing secret", outcome="Now settled"
        )
        response = client.get(referrals)
        self.assertContains(response, "Now settled")
        self.assertContains(response, "Closed")
        self.assertNotContains(response, NOTE)
        self.assertNotContains(response, "Closing secret")
        # A later referrer is not told what happened before their time.
        guidance.reopen_case(case, actor=self.counsellor)
        house = self.staff("house", StaffRole.HOUSEMASTER, house=self.house)
        self.refer(user=house)
        guidance.receive_referrals(case, actor=self.counsellor)
        self.assertNotContains(
            self.signed_in(house).get(referrals), "Now settled"
        )

    def test_page_says_when_there_is_no_counsellor(self):
        url = self.page("guidance_refer", self.boarder.pk)
        client = self.signed_in(self.teacher)
        self.assertNotContains(client.get(url), "No Counsellor has an account")
        self.counsellor.is_active = False
        self.counsellor.save()
        self.assertContains(client.get(url), "No Counsellor has an account")

    def test_links_from_the_record_and_the_sick_bay(self):
        url = self.page("guidance_refer", self.boarder.pk)
        house = self.staff("house", StaffRole.HOUSEMASTER, house=self.house)
        self.assertContains(
            self.signed_in(house).get(self.page("student_record", self.boarder.pk)), url
        )
        medical = self.staff("medical", StaffRole.MEDICAL)
        SickBayVisit.objects.create(student=self.boarder, checked_in_by=medical)
        self.assertContains(
            self.signed_in(medical).get(self.page("sick_bay_visits")), url
        )


class CasePrivacyTests(GuidanceFixture):
    def test_no_other_role_can_open_a_case_by_its_address(self):
        case = self.opened()
        users = [
            self.staff(
                f"user-{role}".lower(), role,
                house=self.house if "HOUSE" in role else None,
            )
            for role in StaffRole.values
            if role != StaffRole.COUNSELLOR
        ]
        users.append(
            get_user_model().objects.create_superuser("root", password="x")
        )
        users.append(self.teacher)
        for user in users:
            with self.subTest(user.username):
                client = self.signed_in(user)
                response = client.get(
                    self.page("guidance_case_detail", case.pk), follow=True
                )
                self.assertNotContains(
                    response, NOTE, status_code=response.status_code
                )
                self.assertNotContains(
                    response, SECRET, status_code=response.status_code
                )
                for action in ("note", "close", "read", "reopen"):
                    self.act(client, case, action, text="Intruder")
                case.refresh_from_db()
                self.assertEqual(case.status, GuidanceCase.Status.OPEN)
                self.assertEqual(case.notes.count(), 1)
                with self.assertRaises(PermissionDenied):
                    guidance.add_note(case, actor=user, text="Intruder")

    def test_administrator_sees_only_that_a_case_exists(self):
        case = self.opened()
        client = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        response = client.get(self.page("guidance_cases"))
        self.assertContains(response, "Kofi Boarder")
        self.assertContains(response, "Open")
        for private in (
            SECRET, NOTE, "Family or home", self.page("guidance_case_detail", case.pk),
        ):
            self.assertNotContains(response, private)

    def test_referral_reason_is_not_on_the_student_record(self):
        self.opened()
        client = self.signed_in(self.staff("admin", StaffRole.ADMIN))
        response = client.get(self.page("student_record", self.boarder.pk))
        self.assertNotContains(response, SECRET)
        self.assertNotContains(response, NOTE)

    def test_counsellor_of_another_campus_is_kept_out(self):
        here = Campus.objects.create(name="North", code="N")
        there = Campus.objects.create(name="South", code="S")
        Student.objects.filter(pk=self.boarder.pk).update(campus=here)
        case = self.opened()
        stranger = self.on_campus(self.staff("south", StaffRole.COUNSELLOR), there)
        colleague = self.on_campus(self.staff("north", StaffRole.COUNSELLOR), here)
        detail = self.page("guidance_case_detail", case.pk)
        client = self.signed_in(stranger)
        self.assertEqual(client.get(detail).status_code, 404)
        self.assertNotContains(client.get(self.page("guidance_cases")), "Kofi")
        self.assertNotContains(
            client.get(self.page("guidance_refer_search"), {"q": "Kofi Boarder"}),
            "Open case for",
        )
        self.assertEqual(self.signed_in(colleague).get(detail).status_code, 200)
        self.assertNotIn(stranger, guidance.counsellors_for(self.boarder))
        self.assertIn(colleague, guidance.counsellors_for(self.boarder))

    def test_header_search_gives_a_counsellor_no_students(self):
        response = self.signed_in(self.counsellor).get(
            self.page("global_search"), {"q": "Kofi"}
        )
        self.assertNotContains(response, "Kofi Boarder")

    def test_forms_carry_the_security_token(self):
        case = self.opened()
        client = self.signed_in(self.counsellor)
        page = client.get(self.page("guidance_case_detail", case.pk))
        # Note and close forms, besides the forms in the page frame.
        frame = client.get(self.page("guidance_cases"))
        token = 'name="csrfmiddlewaretoken"'
        self.assertEqual(
            page.content.decode().count(token), frame.content.decode().count(token) + 2
        )
        page = self.signed_in(self.teacher).get(
            self.page("guidance_refer", self.day_student.pk)
        )
        self.assertContains(page, "Send referral")
        self.assertIn(token, page.content.decode().split("If the student is in danger")[1])

    def test_guidance_is_not_in_django_admin_and_pages_are_not_stored(self):
        for model in (GuidanceCase, GuidanceNote, GuidanceReferral):
            self.assertFalse(admin.site.is_registered(model))
        case = self.opened()
        response = self.signed_in(self.counsellor).get(
            self.page("guidance_case_detail", case.pk)
        )
        self.assertIn("no-store", response["Cache-Control"])

    def test_notes_cannot_be_changed_or_deleted(self):
        case = self.opened()
        note = case.notes.get()
        note.text = "Changed"
        with self.assertRaises(ValidationError):
            note.save()
        with self.assertRaises(ValidationError):
            note.delete()
        with self.assertRaises(ProtectedError):
            case.delete()
        with self.assertRaises(ProtectedError):
            Student.all_objects.get(pk=self.boarder.pk).delete()


class CounsellorWorkTests(GuidanceFixture):
    def test_dashboard_lists_the_work(self):
        self.refer(self.day_student)
        case = self.opened()
        GuidanceCase.objects.filter(pk=case.pk).update(
            follow_up_on=timezone.localdate()
        )
        response = self.signed_in(self.counsellor).get(self.page("dashboard"))
        self.assertEqual(
            response.context["guidance_counts"], {"new": 1, "open": 1, "due": 1}
        )
        self.assertContains(response, "Kofi Daystudent")
        self.assertContains(response, "Kofi Boarder")
        # A second referral on an open case is new work too.
        self.refer(user=self.staff("admin", StaffRole.ADMIN))
        response = self.signed_in(self.counsellor).get(self.page("dashboard"))
        self.assertEqual(response.context["guidance_counts"]["new"], 2)

    def test_details_stay_closed_until_the_case_is_opened(self):
        case = self.refer().case
        client = self.signed_in(self.counsellor)
        detail = self.page("guidance_case_detail", case.pk)
        phone = self.boarder.guardian.phone_number
        response = client.get(detail)
        self.assertContains(response, SECRET)
        self.assertNotContains(response, phone)
        self.assertNotContains(response, "Alpha")
        response = self.act(client, case, "open")
        self.assertContains(response, phone)
        self.assertContains(response, "Alpha")
        event = AuditEvent.objects.get(summary="Opened a guidance case")
        self.assertEqual(event.actor, self.counsellor)
        self.assertEqual(event.target_id, str(self.boarder.pk))

    def test_case_shows_conduct_and_attendance_but_not_medical_or_exeats(self):
        medical = self.staff("medical", StaffRole.MEDICAL)
        SickBayVisit.objects.create(
            student=self.boarder, checked_in_by=medical, notes="Malaria"
        )
        exeat = self.make_exeat(self.teacher)
        DisciplinaryRecord.objects.create(
            student=self.boarder, offense="Fighting", action_taken="Warning",
            logged_by_user=self.teacher,
        )
        marks = ClassAttendanceRecord.Status
        for days, mark in enumerate((marks.ABSENT, marks.ON_EXEAT, marks.INFIRMARY)):
            register = ClassAttendance.objects.create(
                academic_year=self.year, class_group=self.class_group,
                date=timezone.localdate() - timedelta(days=days),
            )
            ClassAttendanceRecord.objects.create(
                attendance=register, student=self.boarder, status=mark
            )
        case = self.opened()
        response = self.signed_in(self.counsellor).get(
            self.page("guidance_case_detail", case.pk)
        )
        self.assertContains(response, "Fighting")
        self.assertEqual(response.context["attendance"]["absent"], 1)
        self.assertEqual(response.context["attendance"]["permitted"], 2)
        for hidden in ("Malaria", "Infirmary", "On Exeat", exeat.exeat_number):
            self.assertNotContains(response, hidden)

    def test_blocked_contact_shows_no_number(self):
        StudentContact.objects.create(
            student=self.boarder, guardian=self.boarder.guardian,
            can_collect=StudentContact.Collection.NO, is_blocked=True,
            blocked_reason="Court order",
        )
        case = self.opened()
        response = self.signed_in(self.counsellor).get(
            self.page("guidance_case_detail", case.pk)
        )
        self.assertContains(response, "must not be contacted")
        self.assertNotContains(response, self.boarder.guardian.phone_number)
        self.assertNotContains(response, "Court order")

    def test_search_shows_only_name_and_class_then_opens_a_case(self):
        client = self.signed_in(self.counsellor)
        response = client.get(self.page("guidance_refer_search"), {"q": "Boarder"})
        self.assertContains(response, "Kofi Boarder")
        self.assertContains(response, self.class_group.name)
        for hidden in ("B1", "Alpha", self.boarder.guardian.phone_number):
            self.assertNotContains(response, f">{hidden}<")
        url = self.page("guidance_case_open", self.boarder.pk)
        self.assertEqual(client.get(url).status_code, 405)
        first = client.post(url)
        self.assertRedirects(first, client.post(url).url)
        case = GuidanceCase.objects.get()
        self.assertEqual(case.status, GuidanceCase.Status.OPEN)
        self.assertEqual(
            AuditEvent.objects.filter(summary="Opened a guidance case").count(), 1
        )

    def test_notes_follow_up_close_and_reopen(self):
        case = guidance.open_case(self.refer().case, actor=self.counsellor)
        client = self.signed_in(self.counsellor)
        today = timezone.localdate()
        response = self.act(
            client, case, "note", text="Too early", follow_up_on=today - timedelta(1)
        )
        self.assertContains(response, "Choose today or a later date.")
        self.assertContains(response, "Too early")
        self.assertEqual(case.notes.count(), 0)
        self.act(client, case, "note", text=NOTE, follow_up_on=today)
        case.refresh_from_db()
        self.assertEqual(case.follow_up_on, today)
        # The date has come, so the next note does not repeat it.
        response = client.get(self.page("guidance_case_detail", case.pk))
        self.assertIsNone(response.context["note_form"].initial["follow_up_on"])
        self.act(client, case, "close", outcome="Settled")
        case.refresh_from_db()
        self.assertEqual(case.status, GuidanceCase.Status.CLOSED)
        self.assertIsNone(case.follow_up_on)
        self.act(client, case, "note", text="Late note")
        self.assertFalse(case.notes.filter(text="Late note").exists())
        self.assertContains(
            client.get(self.page("guidance_cases"), {"show": "closed"}), "Kofi Boarder"
        )
        self.act(client, case, "reopen")
        case.refresh_from_db()
        self.assertEqual(case.status, GuidanceCase.Status.OPEN)

    def test_unread_referral_must_be_read_before_closing(self):
        case = self.opened()
        self.refer(user=self.staff("admin", StaffRole.ADMIN), details="Second worry")
        client = self.signed_in(self.counsellor)
        response = self.act(client, case, "close", note="Typed already")
        self.assertContains(response, "Read the new referral")
        self.assertContains(response, "Typed already")
        self.act(client, case, "read")
        self.act(client, case, "close")
        case.refresh_from_db()
        self.assertEqual(case.status, GuidanceCase.Status.CLOSED)

    def test_closed_case_does_not_block_a_new_one_but_cannot_be_reopened_over_it(self):
        case = self.opened()
        guidance.close_case(case, actor=self.counsellor)
        newer = self.refer().case
        self.assertNotEqual(newer.pk, case.pk)
        with self.assertRaisesMessage(ValidationError, "another case under way"):
            guidance.reopen_case(case, actor=self.counsellor)


class BasicSchoolGuidanceTests(GuidanceFixture):
    levels = ("PRIMARY", "JHS")

    def test_pages_have_no_shs_words(self):
        # The shared fixture's names contain an SHS word themselves.
        for student, name in ((self.boarder, "Esi Addo"), (self.day_student, "Yaw Addo")):
            Student.objects.filter(pk=student.pk).update(full_name=name)
        case = self.opened()
        self.refer(self.day_student)
        admin_user = self.staff("admin", StaffRole.ADMIN)
        pages = (
            (self.counsellor, "dashboard", ()),
            (self.counsellor, "guidance_cases", ()),
            (self.counsellor, "guidance_case_detail", (case.pk,)),
            (self.counsellor, "guidance_refer_search", ()),
            (self.teacher, "guidance_referrals", ()),
            (self.teacher, "guidance_refer", (self.boarder.pk,)),
            (admin_user, "guidance_cases", ()),
        )
        for user, name, args in pages:
            with self.subTest(name, user=user.username):
                response = self.signed_in(user).get(
                    self.page(name, *args), follow=True
                )
                self.assertEqual(response.status_code, 200)
                self.assertIsNone(SECONDARY_WORDS.search(visible_text(response)))

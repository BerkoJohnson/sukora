"""Approving results, absent and excused students, and mark history (DECISIONS D26)."""

from decimal import Decimal

from django.contrib import admin
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import RequestFactory
from django.urls import reverse

from core.api.tests.factories import PASSWORD, auth, create_staff, login, token_from
from core.models import (
    AcademicYear,
    Assessment,
    ClassWork,
    ClassWorkMark,
    Department,
    Examination,
    ExamMark,
    FormMasterAssignment,
    MarkChange,
    StaffNotification,
    StaffRole,
    TeacherClassification,
    TotalAssessment,
)
from core.services.mark_approval import (
    approval_steps,
    approve_marks,
    can_approve,
    missing_marks,
    return_marks,
    submit_marks,
    waiting_for_approval,
)
from core.services.teaching_learning import (
    create_classwork_exercise,
    delete_classwork_exercise,
    get_class_terminal_broadsheet,
    get_form_master_class_overview,
    get_student_terminal_report_card,
    record_classwork_marks,
    record_exam_marks,
    update_assessment_weights,
)
from core.test_subject_choices import SubjectChoiceFixture


class MarkFixture(SubjectChoiceFixture):
    """The Science class's Physics gradebook: one test out of 20 and an exam."""

    def setUp(self):
        super().setUp()
        self.admin_user = create_staff("boss", role=StaffRole.ADMIN)
        self.hod = create_staff("hod", role=StaffRole.HOD)
        self.department.head = self.hod.profile
        self.department.save()
        self.book, self.exam = self.gradebook(self.science, self.physics)
        self.test = self.exercise("Test 1", 20)

    def exercise(self, title, maximum):
        return ClassWork.objects.create(
            assessment=self.book, title=title, max_score=Decimal(maximum),
            date_conducted=self.year.start_date,
        )

    def fill(self, ama=("10", "80"), esi=("20", "60")):
        record_classwork_marks(
            self.test, {self.ama.pk: ama[0], self.esi.pk: esi[0]}, actor=self.teacher
        )
        record_exam_marks(
            self.exam, {self.ama.pk: ama[1], self.esi.pk: esi[1]}, actor=self.teacher
        )

    def total(self, student):
        return TotalAssessment.objects.get(assessment=self.book, student=student)

    def submitted(self):
        self.fill()
        return submit_marks(self.book, self.teacher)

    def card(self, student):
        return get_student_terminal_report_card(
            student=student, academic_year=self.year, academic_term=self.term
        )

    def sheet(self):
        return get_class_terminal_broadsheet(
            class_group=self.science, academic_year=self.year, academic_term=self.term
        )


class AbsentAndExcusedTests(MarkFixture):
    def test_an_absent_student_scores_nothing_and_says_so(self):
        self.fill(ama=("10", "Absent"))
        total = self.total(self.ama)
        self.assertEqual((total.total_score, total.position), (Decimal("15.00"), 2))
        self.assertTrue(total.is_exam_absent)
        [row] = self.card(self.ama)["subjects"]
        self.assertTrue(row["is_exam_absent"])
        self.assertFalse(row["is_excused"])

    def test_an_excused_exam_has_no_grade_position_or_effect_on_the_average(self):
        self.fill(ama=("20", "90"), esi=("20", "60"))
        self.assertEqual(self.total(self.ama).position, 1)
        record_exam_marks(self.exam, {self.ama.pk: "excused"})
        total = self.total(self.ama)
        self.assertEqual((total.grade, total.remarks, total.position), ("", "Excused", None))
        self.assertEqual(self.total(self.esi).position, 1)

        other, exam = self.gradebook(self.science, self.biology)
        update_assessment_weights(
            other, classwork_percentage=Decimal("0"), exam_percentage=Decimal("100")
        )
        record_exam_marks(exam, {self.ama.pk: "70"})
        self.assertEqual(self.card(self.ama)["average_score"], Decimal("70.00"))
        [mine] = [r for r in self.sheet()["rows"] if r["student"] == self.ama]
        self.assertEqual(
            (mine["average_score"], mine["subjects_assessed"]), (Decimal("70.00"), 1)
        )
        overview = get_form_master_class_overview(self.year, self.science)
        averages = {
            s["student"].pk: s["average_score"] for s in overview["student_summaries"]
        }
        self.assertEqual(averages[self.ama.pk], Decimal("70.00"))

    def test_only_excused_everywhere_has_no_average(self):
        self.fill(ama=("20", "EX"))
        self.assertEqual(self.card(self.ama)["average_score"], Decimal("0.00"))
        ranks = {r["student"].pk: r["rank"] for r in self.sheet()["rows"]}
        self.assertEqual(ranks, {self.esi.pk: 1, self.ama.pk: None})

    def test_excused_classwork_is_left_out(self):
        second = self.exercise("Test 2", 10)
        self.fill(ama=("20", "50"), esi=("20", "50"))
        record_classwork_marks(second, {self.ama.pk: "Excused", self.esi.pk: "Absent"})
        self.assertEqual(self.total(self.ama).scaled_classwork_score, Decimal("30.00"))
        self.assertEqual(self.total(self.esi).scaled_classwork_score, Decimal("20.00"))

        # Excused from every exercise, the exam counts for the whole result.
        record_classwork_marks(self.test, {self.ama.pk: "Excused"})
        self.assertEqual(self.total(self.ama).total_score, Decimal("50.00"))

        update_assessment_weights(
            self.book, classwork_percentage=Decimal("100"), exam_percentage=Decimal("0")
        )
        self.assertTrue(self.total(self.ama).is_excused)
        self.assertEqual(self.total(self.esi).position, 1)

    def test_a_blank_still_counts_in_the_running_total(self):
        record_classwork_marks(self.test, {self.ama.pk: "20"})
        self.assertEqual(self.total(self.ama).total_score, Decimal("30.00"))

    def test_nonsense_is_refused(self):
        for entry in ("lots", "NaN", "Infinity", "-1", "101"):
            with self.subTest(entry=entry), self.assertRaises(ValidationError):
                record_exam_marks(self.exam, {self.ama.pk: entry})
        self.assertFalse(ExamMark.objects.exists())


class HistoryTests(MarkFixture):
    def changes(self):
        return list(
            MarkChange.objects.order_by("created_at").values_list(
                "student__full_name", "component", "old_entry", "new_entry",
                "changed_by__username",
            )
        )

    def test_every_change_is_kept(self):
        for entry in ("60", "60.00", "75", "Absent", ""):
            record_exam_marks(self.exam, {self.ama.pk: entry}, actor=self.teacher)
        self.assertEqual(
            self.changes(),
            [
                ("Ama", "Exam", "", "60.00", "tr"),
                ("Ama", "Exam", "60.00", "75.00", "tr"),
                ("Ama", "Exam", "75.00", "Absent", "tr"),
                ("Ama", "Exam", "Absent", "", "tr"),
            ],
        )

    def test_deleting_an_exercise_keeps_what_its_marks_were(self):
        record_classwork_marks(self.test, {self.ama.pk: "12"}, actor=self.teacher)
        delete_classwork_exercise(self.test, actor=self.teacher)
        self.assertEqual(self.changes()[-1], ("Ama", "Test 1", "12.00", "", "tr"))

    def test_django_admin_only_shows_marks(self):
        self.admin_user.is_staff = self.admin_user.is_superuser = True
        self.admin_user.save()
        request = RequestFactory().get("/")
        request.user = self.admin_user
        for model in (
            Assessment, ClassWork, ClassWorkMark, Examination, ExamMark,
            TotalAssessment, MarkChange,
        ):
            page = admin.site._registry[model]
            with self.subTest(model=model.__name__):
                self.assertTrue(page.has_view_permission(request))
                self.assertFalse(page.has_add_permission(request))
                self.assertFalse(page.has_change_permission(request))
                self.assertFalse(page.has_delete_permission(request))


class ApprovalTests(MarkFixture):
    def test_every_student_needs_an_entry_first(self):
        record_classwork_marks(self.test, {self.ama.pk: "10", self.esi.pk: "Excused"})
        record_exam_marks(self.exam, {self.esi.pk: "Absent"})
        self.assertEqual(missing_marks(self.book), [("Ama", "Exam")])
        with self.assertRaisesMessage(ValidationError, "Missing: Ama (Exam)."):
            submit_marks(self.book, self.teacher)
        record_exam_marks(self.exam, {self.ama.pk: "0"})
        self.assertEqual(submit_marks(self.book, self.teacher).approval_state, "submitted")

    def test_classwork_that_counts_needs_an_exercise(self):
        self.test.delete()
        record_exam_marks(self.exam, {self.ama.pk: "70", self.esi.pk: "60"})
        with self.assertRaisesMessage(ValidationError, "there is no exercise"):
            submit_marks(self.book, self.teacher)
        self.book.refresh_from_db()
        self.assertEqual(self.book.approval_state, "open")

    def test_a_component_worth_nothing_can_be_blank(self):
        update_assessment_weights(
            self.book, classwork_percentage=Decimal("100"), exam_percentage=Decimal("0")
        )
        self.book.refresh_from_db()
        record_classwork_marks(self.test, {self.ama.pk: "10", self.esi.pk: "11"})
        self.assertEqual(missing_marks(self.book), [])

    def test_submitted_and_approved_marks_cannot_change(self):
        book = self.submitted()
        attempts = (
            lambda: record_exam_marks(self.exam, {self.ama.pk: "1"}),
            lambda: record_classwork_marks(self.test, {self.ama.pk: "1"}),
            lambda: create_classwork_exercise(
                self.book, title="New", max_score=Decimal("5"), date_conducted=None
            ),
            lambda: delete_classwork_exercise(self.test),
            lambda: submit_marks(self.book, self.teacher),
        )
        for state in ("submitted", "approved"):
            if state == "approved":
                approve_marks(book, self.hod)
            for number, attempt in enumerate(attempts):
                with self.subTest(state=state, attempt=number):
                    with self.assertRaises(ValidationError):
                        attempt()
        self.assertEqual(self.total(self.ama).total_score, Decimal("71.00"))

    def test_a_student_who_joins_after_submission_needs_marks(self):
        book = self.submitted()
        self.pupil("Kofi", self.science)
        with self.assertRaisesMessage(ValidationError, "Missing: Kofi (Test 1)"):
            approve_marks(book, self.hod)
        self.assertEqual(return_marks(book, self.hod, "Add Kofi").approval_state, "returned")

    def test_who_may_submit_and_approve(self):
        self.fill()
        outsider = create_staff("other", role=StaffRole.TEACHER)
        for person in (outsider, self.hod):
            with self.assertRaises(PermissionDenied):
                submit_marks(self.book, person)
        with self.assertRaisesMessage(ValidationError, "not been submitted"):
            approve_marks(self.book, self.hod)
        # The Academic Head stands in for the teacher, so somebody else approves.
        book = submit_marks(self.book, self.head)
        for person in (outsider, self.teacher, self.head):
            with self.assertRaises(PermissionDenied):
                approve_marks(book, person)
        self.assertTrue(can_approve(self.admin_user, book))
        self.assertEqual(approve_marks(book, self.hod).approved_by, self.hod)

    def test_nobody_approves_a_subject_they_teach(self):
        TeacherClassification.objects.filter(subject=self.physics).update(
            teacher=self.hod.profile
        )
        self.fill()
        book = submit_marks(self.book, self.hod)
        with self.assertRaises(PermissionDenied):
            approve_marks(book, self.hod)
        # With the Head of Department ruled out, the Academic Head is told.
        self.assertEqual(
            list(StaffNotification.objects.values_list("user", flat=True)), [self.head.pk]
        )
        # An unrelated department's head has no say.
        stranger = create_staff("hod2", role=StaffRole.HOD)
        with self.assertRaises(PermissionDenied):
            return_marks(book, stranger, "No")
        approve_marks(book, self.head)

    def test_returning_and_reopening_need_a_reason(self):
        book = self.submitted()
        self.assertEqual(waiting_for_approval(self.hod, self.year, [self.science]), [book])
        self.assertEqual(waiting_for_approval(self.teacher, self.year, [self.science]), [])
        with self.assertRaises(ValidationError):
            return_marks(book, self.hod, "  ")
        book = return_marks(book, self.hod, "Check Ama's test")
        self.assertEqual(book.approval_state, "returned")
        with self.assertRaises(ValidationError):
            return_marks(book, self.hod, "Again")
        record_exam_marks(self.exam, {self.ama.pk: "81"}, actor=self.teacher)
        book = approve_marks(submit_marks(book, self.teacher), self.hod)
        self.assertEqual(book.return_reason, "")
        book = return_marks(book, self.admin_user, "Wrong total")
        self.assertEqual((book.is_locked, book.return_reason), (False, "Wrong total"))
        self.assertEqual(
            [step.metadata["step"] for step in reversed(approval_steps(book))],
            ["Submitted", "Returned", "Submitted", "Approved", "Reopened"],
        )
        told = StaffNotification.objects.filter(user=self.teacher)
        self.assertEqual(told.count(), 3)
        self.assertTrue(told.filter(message__contains="Check Ama's test").exists())

    def test_results_are_provisional_until_approved(self):
        book = self.submitted()
        self.assertTrue(self.card(self.ama)["is_provisional"])
        self.assertEqual(self.sheet()["provisional_subjects"], [self.physics])
        approve_marks(book, self.hod)
        self.assertFalse(self.card(self.ama)["is_provisional"])
        self.assertEqual(self.sheet()["provisional_subjects"], [])
        # Past years' results were issued before anyone could approve them.
        Assessment.objects.update(needs_approval=False)
        self.assertFalse(self.card(self.ama)["is_provisional"])
        return_marks(book, self.hod, "Recount")
        self.assertTrue(self.card(self.ama)["is_provisional"])

    def test_an_old_locked_gradebook_is_approved(self):
        self.fill()
        Assessment.objects.filter(pk=self.book.pk).update(is_locked=True)
        self.book.refresh_from_db()
        self.assertEqual(self.book.approval_label, "Approved")
        self.assertFalse(self.card(self.ama)["is_provisional"])


class MarkPageTests(MarkFixture):
    def setUp(self):
        super().setUp()
        self.address = reverse(
            "core:subject_assessment", args=[self.science.pk, self.physics.pk]
        )

    def test_from_entry_to_approval(self):
        teacher = self.client_for(self.teacher)
        self.assertContains(teacher.get(self.address), "Submit for approval")
        response = teacher.post(self.address, {"action": "submit_marks"}, follow=True)
        self.assertContains(response, "Missing: Ama (Test 1)")
        response = teacher.post(self.address, {
            "action": "save_marks",
            f"cw_{self.test.pk}_{self.ama.pk}": "15",
            f"cw_{self.test.pk}_{self.esi.pk}": "",
            f"cw_{self.test.pk}_{self.esi.pk}_status": "Excused",
            f"exam_{self.ama.pk}": "70",
            f"exam_{self.esi.pk}": "50",
            f"exam_{self.esi.pk}_status": "Absent",
        }, follow=True)
        self.assertContains(response, "Saved marks")
        self.assertContains(response, "Mark history")
        self.assertEqual(self.exam.marks.get(student=self.esi).entry, "Absent")
        response = teacher.post(self.address, {"action": "submit_marks"}, follow=True)
        self.assertContains(response, "Waiting for approval")
        self.assertNotContains(response, "Save Marks")
        self.assertNotContains(response, "Approve marks")
        self.assertContains(teacher.get(reverse("core:teaching_hub")), "Waiting for approval")

        hod = self.client_for(self.hod)
        for page, client in (
            ("hod_dashboard", hod),
            ("academic_head_dashboard", self.client_for(self.head)),
        ):
            with self.subTest(page=page):
                response = client.get(reverse(f"core:{page}"))
                self.assertContains(response, "Marks to approve (1)")
                self.assertContains(response, self.address)
        response = hod.post(self.address, {"action": "return_marks", "reason": ""}, follow=True)
        self.assertContains(response, "Give a reason.")
        response = hod.post(self.address, {"action": "approve_marks"}, follow=True)
        self.assertContains(response, "These results are final")
        response = teacher.post(
            self.address, {"action": "return_marks", "reason": "Mine"}, follow=True
        )
        self.assertContains(response, "Only the Head of Department")
        self.book.refresh_from_db()
        self.assertTrue(self.book.is_locked)

    def test_submitting_saves_what_was_typed(self):
        teacher = self.client_for(self.teacher)
        data = {"action": "save_marks", "then_submit": "1"}
        for student in (self.ama, self.esi):
            data[f"cw_{self.test.pk}_{student.pk}"] = "9"
        response = teacher.post(self.address, data, follow=True)
        self.assertContains(response, "Marks saved but not submitted.")
        self.assertEqual(self.test.marks.count(), 2)
        for student in (self.ama, self.esi):
            data[f"exam_{student.pk}"] = "50"
        response = teacher.post(self.address, data, follow=True)
        self.assertContains(response, "Marks saved and sent for approval.")
        self.assertContains(response, "Waiting for approval")

    def test_returned_marks_show_the_reason_to_the_teacher(self):
        return_marks(self.submitted(), self.hod, "Check the totals")
        teacher = self.client_for(self.teacher)
        for page in (self.address, reverse("core:teaching_hub")):
            self.assertContains(teacher.get(page), "Check the totals")

    def test_the_report_card_and_broadsheet_say_what_happened(self):
        self.fill(ama=("10", "Excused"), esi=("10", "Absent"))
        FormMasterAssignment.objects.create(
            academic_year=self.year, class_group=self.science, teacher=self.teacher.profile
        )
        client = self.client_for(self.head)
        sheet = reverse("core:class_broadsheet", args=[self.science.pk])
        cards = [
            reverse("core:student_report_card", args=[s.pk]) for s in (self.ama, self.esi)
        ]
        for page, word in ((cards[0], "Excused"), (cards[1], "Absent"), (sheet, "Excused")):
            with self.subTest(page=page):
                response = client.get(page)
                self.assertContains(response, word)
                self.assertContains(response, "Provisional")
                pdf = client.get(page, {"format": "pdf"})
                self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertContains(client.get(sheet), "Absent")
        approve_marks(submit_marks(self.book, self.teacher), self.hod)
        for page in (*cards, sheet):
            self.assertNotContains(client.get(page), "Provisional")


class PrimarySchoolTests(MarkFixture):
    """KG and Primary have no Heads of Department."""

    levels = ("PRIMARY", "SHS")

    def test_the_academic_head_or_administrator_approves(self):
        primary = self.classes["PRIMARY"]
        pupil = self.pupil("Yaa", primary)
        maths = self.subject("Numeracy")
        maths.department = Department.objects.create(name="Lower Primary", code="LP")
        maths.save()
        self.assign(maths, primary)
        book, exam = self.gradebook(primary, maths)
        update_assessment_weights(
            book, classwork_percentage=Decimal("0"), exam_percentage=Decimal("100")
        )
        record_exam_marks(exam, {pupil.pk: "88"}, actor=self.teacher)
        book = submit_marks(book, self.teacher)
        self.assertFalse(can_approve(self.hod, book))
        self.assertTrue(can_approve(self.head, book))
        approve_marks(book, self.admin_user)
        self.assertFalse(self.card(pupil)["is_provisional"])
        self.assertTrue(AcademicYear.objects.get(pk=self.year.pk).is_current)


class MarkApiTests(MarkFixture):
    def call(self, username, payload=None):
        headers = auth(token_from(login(self.client, username, PASSWORD)))
        path = (
            f"/api/v1/academics/classes/{self.science.pk}/subjects/{self.physics.pk}"
            "/assessments/"
        )
        if payload is None:
            return self.client.get(path, **headers)
        return self.client.post(
            path, data=payload, content_type="application/json", **headers
        )

    def test_marks_and_the_lock_follow_the_same_rules(self):
        record_classwork_marks(self.test, {self.ama.pk: "10", self.esi.pk: "10"})
        response = self.call("tr", {
            "component": "exam",
            "marks": {str(self.ama.pk): 60, str(self.esi.pk): "Excused"},
        })
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            set(MarkChange.objects.filter(component="Exam").values_list(
                "changed_by__username", flat=True
            )),
            {"tr"},
        )
        response = self.call("tr", {"component": "exam", "marks": {str(self.ama.pk): "x"}})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.call("head", {"is_locked": True}).status_code, 400)
        submit_marks(self.book, self.teacher)
        response = self.call("tr", {"component": "exam", "marks": {str(self.ama.pk): 1}})
        self.assertEqual(response.status_code, 400)
        response = self.call("head", {"is_locked": True})
        self.assertEqual(response.json()["data"]["approval_state"], "approved")
        self.assertEqual(self.call("head", {"is_locked": False}).status_code, 400)
        response = self.call("head", {"is_locked": False, "reason": "Recount"})
        self.assertEqual(response.status_code, 200, response.content)
        data = self.call("tr").json()["data"]
        self.assertEqual((data["approval_state"], data["return_reason"]), ("returned", "Recount"))
        self.assertEqual(
            {r["student_name"]: r["exam_status"] for r in data["results"]},
            {"Ama": "scored", "Esi": "excused"},
        )

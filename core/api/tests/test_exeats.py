import json
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from core.api.tests.factories import (
    auth,
    create_house,
    create_school,
    create_staff,
    create_student,
    login,
    token_from,
)
from core.models import (
    AcademicTerm,
    AcademicYear,
    AuditEvent,
    ClassGroup,
    Dormitory,
    Exeat,
    ExeatCategory,
    ExeatMovement,
    ExeatReconciliation,
    ExeatReview,
    Guardian,
    RollCallEntry,
    SMSConfiguration,
    StaffRole,
    WhatsAppConfiguration,
    WhatsAppDelivery,
)
from core.services.roll_call import create_roll_call_session


class ExeatLifecycleTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.house = create_house("Unity House")
        self.class_group = ClassGroup.objects.create(name="1A")
        self.student = create_student(
            "EX-001",
            full_name="Akosua Danso",
            house=self.house,
            gender="female",
            class_group=self.class_group,
        )
        self.admin = create_staff("admin", role=StaffRole.ADMIN)
        self.senior = create_staff("senior", role=StaffRole.SENIOR_HOUSEMASTER, senior=True)
        self.domestic = create_staff("domestic", role=StaffRole.DOMESTIC_HEAD)
        self.hm = create_staff("hm", role=StaffRole.HOUSEMASTER, house=self.house)
        self.other_hm = create_staff(
            "other-hm",
            role=StaffRole.HOUSEMASTER,
            house=create_house("Other House"),
        )
        self.tutor = create_staff("tutor", role=StaffRole.HOUSE_TUTOR, house=self.house)
        self.teacher = create_staff("teacher", role=StaffRole.TEACHER)
        self.class_group.form_master = self.teacher.profile
        self.class_group.save(update_fields=["form_master"])
        self.gate = create_staff("gate", role=StaffRole.GATE_OFFICER)

    def _token(self, username):
        return token_from(login(self.client, username))

    def _iso(self, value):
        return value.isoformat()

    def _create_payload(self, **overrides):
        now = timezone.now()
        payload = {
            "student_id": str(self.student.pk),
            "exeat_type": Exeat.ExeatType.TOWN,
            "expected_departure": self._iso(now + timedelta(hours=1)),
            "expected_return": self._iso(now + timedelta(hours=4)),
            "destination": "Town centre",
            "reason": "Dental appointment",
        }
        payload.update(overrides)
        return payload

    def _post(self, username, path, payload=None):
        return self.client.post(
            path,
            data=json.dumps(payload or {}),
            content_type="application/json",
            **auth(self._token(username)),
        )

    def _create_exeat(self, username="tutor", **overrides):
        response = self._post(username, "/api/v1/exeats/", self._create_payload(**overrides))
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()["data"]

    def _approved_exeat(self, *, departure_offset_hours=-1, return_offset_hours=3):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now + timedelta(hours=departure_offset_hours),
            expected_return=now + timedelta(hours=return_offset_hours),
            destination="Town",
            reason="Appointment",
        )
        exeat.status = Exeat.Status.APPROVED
        exeat.approved_by_user = self.admin
        exeat.save()
        ExeatMovement.objects.get_or_create(exeat=exeat)
        return exeat

    def _medical_sign_off(self, exeat_id, username="admin", expected=200):
        response = self._post(
            username,
            f"/api/v1/exeats/{exeat_id}/confirm/",
            {"confirmation_type": "medical", "status": "confirmed"},
        )
        self.assertEqual(response.status_code, expected, response.content)
        return response.json()

    def test_medical_pass_needs_a_sign_off_that_medical_staff_can_give(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        WhatsAppConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        create_staff("medic", role=StaffRole.MEDICAL)
        category = ExeatCategory.objects.get(code="medical")
        exeat = self._create_exeat(
            exeat_type=Exeat.ExeatType.MEDICAL, category_id=str(category.pk)
        )
        approve = f"/api/v1/exeats/{exeat['id']}/approve/"

        refused = self._post("hm", approve)
        self.assertEqual(refused.status_code, 409, refused.content)
        self.assertEqual(refused.json()["error"]["code"], "missing_confirmations")
        self.assertIn("Medical", refused.json()["error"]["message"])
        bulk = self._post(
            "hm", "/api/v1/exeats/bulk-approve/", {"exeat_ids": [exeat["id"]]}
        )
        self.assertEqual(bulk.json()["data"]["counts"]["missing_confirmations"], 1)

        self._medical_sign_off(exeat["id"], username="hm", expected=403)
        signed = self._medical_sign_off(exeat["id"], username="medic")
        self.assertEqual(signed["data"]["confirmation"]["status"], "confirmed")
        self.assertEqual(self._post("hm", approve).status_code, 200)

        late = self._medical_sign_off(exeat["id"], username="medic", expected=409)
        self.assertEqual(late["error"]["code"], "confirmation_conflict")

    def test_medical_lead_can_bulk_approve_without_a_separate_sign_off(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        WhatsAppConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        medic = create_staff("medic", role=StaffRole.MEDICAL)
        category = ExeatCategory.objects.get(code="medical")
        exeat = self._create_exeat(
            exeat_type=Exeat.ExeatType.MEDICAL, category_id=str(category.pk)
        )

        bulk = self._post(
            "medic", "/api/v1/exeats/bulk-approve/", {"exeat_ids": [exeat["id"]]}
        )

        self.assertEqual(bulk.json()["data"]["counts"]["approved"], 1, bulk.content)
        sign_off = Exeat.objects.get(pk=exeat["id"]).confirmations.get()
        self.assertEqual(sign_off.confirmed_by, medic)

    def test_house_tutor_can_create_request(self):
        data = self._create_exeat(username="tutor")
        self.assertEqual(data["status"], Exeat.Status.PENDING)
        self.assertTrue(data["exeat_number"].startswith("EXT-"))
        self.assertEqual(data["student"]["id"], str(self.student.pk))

    def test_teacher_responses_never_name_the_dormitory(self):
        dormitory = Dormitory.objects.create(
            house=self.house,
            name="Unity Hidden Block",
            gender=Dormitory.GenderBlock.FEMALE,
            capacity=20,
        )
        self.student.dormitory = dormitory
        self.student.save(update_fields=["dormitory"])

        created = self._post("teacher", "/api/v1/exeats/", self._create_payload())
        self.assertEqual(created.status_code, 201, created.content)
        exeat_id = created.json()["data"]["id"]
        headers = auth(self._token("teacher"))
        listed = self.client.get("/api/v1/exeats/", **headers)
        self.assertEqual([row["id"] for row in listed.json()["data"]], [exeat_id])
        detail = self.client.get(f"/api/v1/exeats/{exeat_id}/", **headers)

        for name, response in (("create", created), ("list", listed), ("detail", detail)):
            with self.subTest(response=name):
                self.assertContains(
                    response, "Akosua Danso", status_code=response.status_code
                )
                body = response.content.decode().lower()
                self.assertNotIn("dorm", body)
                self.assertNotIn("hidden block", body)
                self.assertNotIn(str(dormitory.pk), body)

    def test_teacher_can_find_only_requests_requiring_teacher_confirmation(self):
        category = ExeatCategory.objects.create(
            code="teacher-signoff",
            name="Teacher sign-off",
            required_confirmation_roles=["teacher"],
            guardian_consent_required=True,
        )
        data = self._create_exeat(category_id=str(category.pk))
        unrelated_class = ClassGroup.objects.create(name="2B")
        unrelated_student = create_student(
            "EX-UNRELATED",
            full_name="Unassigned Student",
            house=self.house,
            gender="female",
            class_group=unrelated_class,
        )
        unrelated = self._create_exeat(
            student_id=str(unrelated_student.pk),
        )

        pending = self.client.get(
            "/api/v1/exeats/?bucket=pending_confirmations",
            **auth(self._token("teacher")),
        )
        self.assertEqual(pending.status_code, 200, pending.content)
        self.assertEqual([row["id"] for row in pending.json()["data"]], [data["id"]])

        detail = self.client.get(
            f"/api/v1/exeats/{data['id']}/",
            **auth(self._token("teacher")),
        )
        self.assertEqual(detail.status_code, 200, detail.content)
        data = detail.json()["data"]
        self.assertTrue(data["guardian_consent"]["required"])
        self.assertIsNone(data["guardian_consent"]["decision"])
        self.assertEqual(data["confirmations"][0]["confirmation_type"], "teacher")
        self.assertEqual(data["confirmations"][0]["status"], "pending")

        confirmed = self._post(
            "teacher",
            f"/api/v1/exeats/{data['id']}/confirm/",
            {
                "confirmation_type": "teacher",
                "status": "confirmed",
                "notes": "Verified with the class teacher.",
            },
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.content)
        history = confirmed.json()["data"]["confirmations"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["status"], "confirmed")
        self.assertEqual(history[0]["confirmed_by"]["id"], str(self.teacher.pk))
        self.assertEqual(
            history[0]["notes"], "Verified with the class teacher."
        )

        pending_after = self.client.get(
            "/api/v1/exeats/?bucket=pending_confirmations",
            **auth(self._token("teacher")),
        )
        self.assertEqual(pending_after.status_code, 200)
        self.assertEqual(pending_after.json()["data"], [])
        self.assertEqual(
            self.client.get(
                f"/api/v1/exeats/{unrelated['id']}/",
                **auth(self._token("teacher")),
            ).status_code,
            404,
        )

    def test_gate_officer_cannot_create_request(self):
        response = self._post("gate", "/api/v1/exeats/", self._create_payload())
        self.assertEqual(response.status_code, 403)

    def test_create_refuses_past_times_for_every_role(self):
        now = timezone.now()
        for username in ("hm", "senior", "admin"):
            with self.subTest(username=username):
                response = self._post(
                    username,
                    "/api/v1/exeats/",
                    self._create_payload(
                        expected_departure=self._iso(now - timedelta(hours=3)),
                        expected_return=self._iso(now - timedelta(hours=1)),
                    ),
                )
                self.assertEqual(response.status_code, 400, response.content)
                error = response.json()["error"]
                self.assertEqual(error["code"], "validation_error")
                self.assertEqual(
                    set(error["fields"]), {"expected_departure", "expected_return"}
                )
        self.assertFalse(Exeat.objects.filter(student=self.student).exists())

        # Leaving now still works while the request is being filled in.
        self._create_exeat(expected_departure=self._iso(now - timedelta(minutes=3)))

    def test_create_validates_required_fields(self):
        payload = self._create_payload()
        payload.pop("destination")
        response = self._post("hm", "/api/v1/exeats/", payload)
        self.assertEqual(response.status_code, 400)
        self.assertIn("destination", response.json()["error"]["fields"])

    def test_create_rejects_category_type_mismatch(self):
        category, _created = ExeatCategory.objects.update_or_create(
            code="emergency",
            defaults={
                "name": "Emergency",
                "legacy_exeat_type": Exeat.ExeatType.EMERGENCY,
                "allows_restricted_override": True,
                "guardian_consent_required": True,
                "is_active": True,
            },
        )
        response = self._post(
            "hm",
            "/api/v1/exeats/",
            self._create_payload(
                category_id=str(category.pk),
                exeat_type=Exeat.ExeatType.TOWN,
            ),
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("exeat_type", response.json()["error"]["fields"])
        self.assertFalse(Exeat.objects.filter(category=category).exists())

    def test_housemaster_can_approve_own_house_request(self):
        exeat = self._create_exeat()
        response = self._post(
            "hm",
            f"/api/v1/exeats/{exeat['id']}/approve/",
            {"approval_remarks": "Approved, report back by 18:00."},
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertEqual(data["status"], Exeat.Status.APPROVED)
        self.assertEqual(data["approved_by_name"], "hm")
        self.assertTrue(ExeatMovement.objects.filter(exeat_id=exeat["id"]).exists())

    def test_bulk_approval_reports_approved_and_individually_reviewed_passes(self):
        ordinary = self._create_exeat()
        emergency = self._create_exeat(exeat_type=Exeat.ExeatType.EMERGENCY)

        response = self._post(
            "admin",
            "/api/v1/exeats/bulk-approve/",
            {"exeat_ids": [ordinary["id"], emergency["id"]]},
        )

        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertEqual(data["counts"]["approved"], 1)
        self.assertEqual(data["counts"]["emergency_requires_individual_review"], 1)
        self.assertEqual(data["requested"], 2)
        self.assertEqual(
            Exeat.objects.get(pk=ordinary["id"]).status,
            Exeat.Status.APPROVED,
        )
        self.assertEqual(
            Exeat.objects.get(pk=emergency["id"]).status,
            Exeat.Status.PENDING,
        )

    def test_approval_blocked_when_category_requires_guardian_consent(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        category, _ = ExeatCategory.objects.get_or_create(
            code="medical",
            defaults={
                "name": "Medical",
                "legacy_exeat_type": "Medical",
                "allows_restricted_override": True,
                "guardian_consent_required": True,
                "is_active": True,
            },
        )
        if not category.guardian_consent_required:
            category.guardian_consent_required = True
            category.save(update_fields=["guardian_consent_required"])

        medical = self._create_exeat(
            exeat_type=Exeat.ExeatType.MEDICAL,
            category_id=str(category.pk),
        )
        response = self._post("hm", f"/api/v1/exeats/{medical['id']}/approve/")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "missing_guardian_consent")

    def test_bulk_approval_skips_missing_guardian_consent(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        category, _ = ExeatCategory.objects.get_or_create(
            code="medical",
            defaults={
                "name": "Medical",
                "legacy_exeat_type": "Medical",
                "allows_restricted_override": True,
                "guardian_consent_required": True,
                "is_active": True,
            },
        )
        if not category.guardian_consent_required:
            category.guardian_consent_required = True
            category.save(update_fields=["guardian_consent_required"])

        medical = self._create_exeat(
            exeat_type=Exeat.ExeatType.MEDICAL,
            category_id=str(category.pk),
        )
        response = self._post(
            "admin",
            "/api/v1/exeats/bulk-approve/",
            {"exeat_ids": [medical["id"]]},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["counts"]["missing_guardian_consent"], 1)

    @override_settings(SMS_ENABLED=False)
    def test_approval_and_bulk_approval_succeed_when_sms_and_whatsapp_disabled(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        WhatsAppConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        category, _ = ExeatCategory.objects.get_or_create(
            code="medical",
            defaults={
                "name": "Medical",
                "legacy_exeat_type": "Medical",
                "allows_restricted_override": True,
                "guardian_consent_required": True,
                "is_active": True,
            },
        )
        if not category.guardian_consent_required:
            category.guardian_consent_required = True
            category.save(update_fields=["guardian_consent_required"])

        medical = self._create_exeat(
            exeat_type=Exeat.ExeatType.MEDICAL,
            category_id=str(category.pk),
        )
        self.assertEqual(
            Exeat.objects.get(pk=medical["id"]).guardian_decision_token_hash, ""
        )
        self._medical_sign_off(medical["id"])
        single = self._post("hm", f"/api/v1/exeats/{medical['id']}/approve/")
        self.assertEqual(single.status_code, 200, single.content)
        self.assertEqual(single.json()["data"]["status"], Exeat.Status.APPROVED)

        other_student = create_student(
            "EX-002", full_name="Kofi Mensah", house=self.house, gender="male"
        )
        second = self._create_exeat(
            student_id=str(other_student.pk),
            exeat_type=Exeat.ExeatType.MEDICAL,
            category_id=str(category.pk),
        )
        self._medical_sign_off(second["id"])
        bulk = self._post(
            "admin",
            "/api/v1/exeats/bulk-approve/",
            {"exeat_ids": [second["id"]]},
        )
        self.assertEqual(bulk.status_code, 200, bulk.content)
        self.assertEqual(bulk.json()["data"]["counts"]["approved"], 1)
        self.assertEqual(bulk.json()["data"]["counts"]["missing_guardian_consent"], 0)

    @override_settings(
        TENANCY_ENABLED=False,
        SMS_ENABLED=False,
        ALLOWED_HOSTS=["unity.example.gh", "testserver", "localhost"],
        WHATSAPP_ACCESS_TOKEN="test-token",
        WHATSAPP_PHONE_NUMBER_ID="123456789",
        WHATSAPP_APP_SECRET="test-app-secret",
        WHATSAPP_VERIFY_TOKEN="test-verify-token",
        WHATSAPP_GRAPH_API_VERSION="v21.0",
        WHATSAPP_TEMPLATE_LANGUAGE="en_US",
    )
    def test_whatsapp_only_opted_in_guardian_queues_consent_template_and_blocks_until_answered(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        WhatsAppConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})
        guardian = Guardian.objects.create(
            full_name="WA Parent",
            phone_number="+233240009999",
            whatsapp_opt_in=True,
        )
        self.student.guardian = guardian
        self.student.save(update_fields=["guardian"])

        category, _ = ExeatCategory.objects.get_or_create(
            code="medical",
            defaults={
                "name": "Medical",
                "legacy_exeat_type": "Medical",
                "allows_restricted_override": True,
                "guardian_consent_required": True,
                "is_active": True,
            },
        )
        if not category.guardian_consent_required:
            category.guardian_consent_required = True
            category.save(update_fields=["guardian_consent_required"])

        token = self._token("tutor")
        create_response = self.client.post(
            "/api/v1/exeats/",
            data=json.dumps(
                self._create_payload(
                    exeat_type=Exeat.ExeatType.MEDICAL,
                    category_id=str(category.pk),
                )
            ),
            content_type="application/json",
            secure=True,
            HTTP_HOST="unity.example.gh",
            **auth(token),
        )
        self.assertEqual(create_response.status_code, 201, create_response.content)
        exeat_id = create_response.json()["data"]["id"]

        wa_delivery = WhatsAppDelivery.objects.get(
            exeat_id=exeat_id,
            event_type=WhatsAppDelivery.EventType.REQUESTED,
        )
        self.assertEqual(wa_delivery.template_name, "school_exeat_consent")
        self.assertEqual(len(wa_delivery.template_parameters), 6)
        self.assertIn("https://unity.example.gh/gd/", wa_delivery.template_parameters[5])

        single = self._post("hm", f"/api/v1/exeats/{exeat_id}/approve/")
        self.assertEqual(single.status_code, 409)
        self.assertEqual(single.json()["error"]["code"], "missing_guardian_consent")

        bulk = self._post(
            "admin",
            "/api/v1/exeats/bulk-approve/",
            {"exeat_ids": [exeat_id]},
        )
        self.assertEqual(bulk.status_code, 200)
        self.assertEqual(bulk.json()["data"]["counts"]["missing_guardian_consent"], 1)

    def test_bulk_approval_validates_ids_and_batch_size(self):
        invalid_id = self._post(
            "admin",
            "/api/v1/exeats/bulk-approve/",
            {"exeat_ids": ["not-a-uuid"]},
        )
        oversized = self._post(
            "admin",
            "/api/v1/exeats/bulk-approve/",
            {"exeat_ids": [str(self.student.pk)] * 101},
        )

        self.assertEqual(invalid_id.status_code, 400)
        self.assertEqual(oversized.status_code, 400)

    def test_review_queue_and_decision_are_available_by_review_id(self):
        exeat_data = self._create_exeat("hm", exeat_type=Exeat.ExeatType.EMERGENCY)
        review = ExeatReview.objects.create(
            exeat_id=exeat_data["id"],
            review_type=ExeatReview.ReviewType.EMERGENCY_OVERRIDE,
            reason="Emergency travel",
            authorized_by=self.admin,
            due_at=timezone.now() + timedelta(days=1),
        )
        reviewer_token = self._token("domestic")

        queue = self.client.get(
            "/api/v1/exeats/reviews/",
            **auth(reviewer_token),
        )
        decision = self.client.post(
            f"/api/v1/exeats/reviews/{review.pk}/decision/",
            data=json.dumps({"outcome": ExeatReview.Outcome.UPHELD, "notes": "Reviewed"}),
            content_type="application/json",
            **auth(reviewer_token),
        )

        self.assertEqual(queue.status_code, 200, queue.content)
        self.assertEqual(queue.json()["data"]["items"][0]["id"], str(review.pk))
        self.assertEqual(
            queue.json()["data"]["items"][0]["exeat"]["id"],
            str(exeat_data["id"]),
        )
        self.assertEqual(decision.status_code, 200, decision.content)
        self.assertEqual(
            ExeatReview.objects.get(pk=review.pk).status,
            ExeatReview.Status.REVIEWED,
        )

    def test_other_house_housemaster_cannot_approve(self):
        exeat = self._create_exeat()
        response = self._post(
            "other-hm", f"/api/v1/exeats/{exeat['id']}/approve/"
        )
        self.assertEqual(response.status_code, 404)

    def test_approval_twice_is_conflict(self):
        exeat = self._create_exeat()
        self._post("hm", f"/api/v1/exeats/{exeat['id']}/approve/")
        response = self._post("hm", f"/api/v1/exeats/{exeat['id']}/approve/")
        self.assertEqual(response.status_code, 409)

    def test_reject_requires_reason(self):
        exeat = self._create_exeat()
        missing = self._post("hm", f"/api/v1/exeats/{exeat['id']}/reject/")
        self.assertEqual(missing.status_code, 400)
        response = self._post(
            "hm",
            f"/api/v1/exeats/{exeat['id']}/reject/",
            {"approval_remarks": "No guardian confirmation."},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["status"], Exeat.Status.REJECTED)
        self.assertEqual(
            response.json()["data"]["approval_remarks"], "No guardian confirmation."
        )
        event = AuditEvent.objects.get(
            action=AuditEvent.Action.EXEAT_REJECTED,
            target_type="Exeat",
            target_id=exeat["id"],
        )
        self.assertEqual(event.actor, self.hm)
        self.assertEqual(event.before["status"], Exeat.Status.PENDING)
        self.assertEqual(event.after["status"], Exeat.Status.REJECTED)
        self.assertEqual(
            event.after["rejection_reason"], "No guardian confirmation."
        )

    def test_approve_closed_calendar_returns_conflict_but_reject_still_works(self):
        exeat_data = self._create_exeat()
        AcademicTerm.objects.update(is_current=False)
        AcademicYear.objects.update(is_current=False)

        response = self._post("hm", f"/api/v1/exeats/{exeat_data['id']}/approve/")

        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.json()["error"]["code"], "approval_conflict")
        self.assertIn("closed term", response.json()["error"]["message"])
        exeat = Exeat.objects.get(pk=exeat_data["id"])
        self.assertEqual(exeat.status, Exeat.Status.PENDING)

        response = self._post(
            "hm",
            f"/api/v1/exeats/{exeat_data['id']}/reject/",
            {"approval_remarks": "The term has closed."},
        )

        self.assertEqual(response.status_code, 200, response.content)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.REJECTED)
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.EXEAT_REJECTED,
                target_id=exeat_data["id"],
            ).exists()
        )

    def test_the_person_who_asked_can_withdraw_a_pending_request(self):
        exeat = self._create_exeat("tutor")
        path = f"/api/v1/exeats/{exeat['id']}/"

        def can_withdraw(username):
            response = self.client.get(path, **auth(self._token(username)))
            return response.json()["data"]["can_withdraw"]

        self.assertTrue(can_withdraw("tutor"))
        self.assertFalse(can_withdraw("hm"))
        refused = self._post("hm", f"{path}withdraw/")
        self.assertEqual(refused.status_code, 409, refused.content)
        self.assertEqual(self._post("other-hm", f"{path}withdraw/").status_code, 404)
        self.assertEqual(self._post("gate", f"{path}withdraw/").status_code, 403)

        response = self._post("tutor", f"{path}withdraw/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["data"]["status"], Exeat.Status.CANCELLED)
        event = AuditEvent.objects.get(
            action=AuditEvent.Action.EXEAT_CANCELLED, target_id=exeat["id"]
        )
        self.assertEqual(event.actor, self.tutor)
        self.assertTrue(event.summary.startswith("Withdrew"))
        self.assertFalse(can_withdraw("tutor"))

    def test_a_decided_request_cannot_be_withdrawn(self):
        exeat = self._approved_exeat()
        Exeat.objects.filter(pk=exeat.pk).update(created_by=self.tutor)
        response = self._post("tutor", f"/api/v1/exeats/{exeat.pk}/withdraw/")
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.json()["error"]["code"], "invalid_state")
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)

    def test_house_staff_can_withdraw_a_request_for_another_house(self):
        exeat = self._create_exeat("tutor")
        Exeat.objects.filter(pk=exeat["id"]).update(created_by=self.other_hm)
        response = self._post("other-hm", f"/api/v1/exeats/{exeat['id']}/withdraw/")
        self.assertEqual(response.status_code, 200, response.content)

    def test_cancel_approved_pass(self):
        exeat = self._approved_exeat()
        response = self._post("hm", f"/api/v1/exeats/{exeat.pk}/cancel/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["status"], Exeat.Status.CANCELLED)

    def test_cancel_closed_calendar_returns_conflict_without_changing_exeat(self):
        exeat = self._approved_exeat()
        AcademicTerm.objects.update(is_current=False)
        AcademicYear.objects.update(is_current=False)

        response = self._post("hm", f"/api/v1/exeats/{exeat.pk}/cancel/")

        self.assertEqual(response.status_code, 409, response.content)
        exeat.refresh_from_db()
        self.assertEqual(exeat.status, Exeat.Status.APPROVED)
        self.assertFalse(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.EXEAT_CANCELLED,
                target_id=str(exeat.pk),
            ).exists()
        )

    def test_reschedule_preserves_previous_window(self):
        exeat = self._approved_exeat()
        now = timezone.now()
        response = self._post(
            "hm",
            f"/api/v1/exeats/{exeat.pk}/reschedule/",
            {
                "expected_departure": self._iso(now + timedelta(hours=2)),
                "expected_return": self._iso(now + timedelta(hours=6)),
                "reason": "Clinic appointment moved.",
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertEqual(len(data["schedule_changes"]), 1)
        exeat.refresh_from_db()
        self.assertEqual(
            data["expected_departure"], exeat.expected_departure.isoformat()
        )

    def test_override_replaces_an_unused_pass_but_ordinary_approval_does_not(self):
        old = self._approved_exeat(departure_offset_hours=24, return_offset_hours=28)
        town = self._create_exeat()
        refused = self._post("admin", f"/api/v1/exeats/{town['id']}/approve/")
        self.assertGreaterEqual(refused.status_code, 400, refused.content)
        old.refresh_from_db()
        self.assertEqual(old.status, Exeat.Status.APPROVED)

        urgent = self._create_exeat(exeat_type=Exeat.ExeatType.EMERGENCY)
        response = self._post(
            "admin",
            f"/api/v1/exeats/{urgent['id']}/override/",
            {"reason": "Family emergency."},
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["data"]["status"], Exeat.Status.APPROVED)
        self.assertIn(
            old.exeat_number, response.json()["data"]["approval_remarks"]
        )
        old.refresh_from_db()
        self.assertEqual(old.status, Exeat.Status.CANCELLED)

    def test_override_is_refused_while_the_student_is_out(self):
        old = self._approved_exeat()
        ExeatMovement.objects.filter(exeat=old).update(
            actual_departure=timezone.now() - timedelta(minutes=30)
        )
        urgent = self._create_exeat(exeat_type=Exeat.ExeatType.EMERGENCY)

        response = self._post(
            "admin",
            f"/api/v1/exeats/{urgent['id']}/override/",
            {"reason": "Family emergency."},
        )

        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.json()["error"]["code"], "override_rejected")
        self.assertIn(old.exeat_number, response.json()["error"]["message"])

    def test_reschedule_refuses_past_times(self):
        exeat = self._approved_exeat()
        now = timezone.now()
        response = self._post(
            "admin",
            f"/api/v1/exeats/{exeat.pk}/reschedule/",
            {
                "expected_departure": self._iso(now - timedelta(hours=3)),
                "expected_return": self._iso(now + timedelta(hours=1)),
                "reason": "Backdated.",
            },
        )
        self.assertEqual(response.status_code, 409, response.content)
        error = response.json()["error"]
        self.assertEqual(error["code"], "invalid_state")
        self.assertIn("cannot be in the past", error["message"])

    def test_approve_refuses_request_whose_return_time_has_passed(self):
        data = self._create_exeat()
        now = timezone.now()
        Exeat.objects.filter(pk=data["id"]).update(
            expected_departure=now - timedelta(hours=3),
            expected_return=now - timedelta(hours=1),
        )
        response = self._post("hm", f"/api/v1/exeats/{data['id']}/approve/")
        self.assertEqual(response.status_code, 409, response.content)
        error = response.json()["error"]
        self.assertEqual(error["code"], "approval_conflict")
        self.assertIn("return time has passed", error["message"])

    def test_reschedule_requires_reason(self):
        exeat = self._approved_exeat()
        now = timezone.now()
        response = self._post(
            "hm",
            f"/api/v1/exeats/{exeat.pk}/reschedule/",
            {
                "expected_departure": self._iso(now + timedelta(hours=2)),
                "expected_return": self._iso(now + timedelta(hours=6)),
            },
        )
        self.assertEqual(response.status_code, 409)

    def test_reconcile_returned_pass(self):
        exeat = self._approved_exeat()
        now = timezone.now()
        response = self._post(
            "hm",
            f"/api/v1/exeats/{exeat.pk}/reconcile/",
            {
                "outcome": ExeatReconciliation.Outcome.RETURNED,
                "actual_departure": self._iso(now - timedelta(hours=2)),
                "actual_return": self._iso(now - timedelta(minutes=30)),
                "reason": "Gate log was not recorded; confirmed with guardian.",
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertEqual(
            data["reconciliation"]["outcome"], ExeatReconciliation.Outcome.RETURNED
        )
        self.assertTrue(
            ExeatReconciliation.objects.filter(exeat=exeat).exists()
        )

    def test_reconcile_rejects_movement_conflict(self):
        exeat = self._approved_exeat()
        ExeatMovement.objects.filter(exeat=exeat).update(
            actual_departure=timezone.now() - timedelta(hours=2)
        )
        response = self._post(
            "hm",
            f"/api/v1/exeats/{exeat.pk}/reconcile/",
            {
                "outcome": ExeatReconciliation.Outcome.UNUSED,
                "reason": "Should not be allowed.",
            },
        )
        self.assertEqual(response.status_code, 409)

    def test_emergency_override_creates_review_and_senior_cannot_decide(self):
        exeat = self._create_exeat(
            username="hm",
            exeat_type=Exeat.ExeatType.EMERGENCY,
            expected_departure=self._iso(timezone.now() + timedelta(hours=2)),
        )
        # General emergency passes cannot take the ordinary approval path.
        blocked = self._post("hm", f"/api/v1/exeats/{exeat['id']}/approve/")
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(blocked.json()["error"]["code"], "override_required")
        housemaster_override = self._post(
            "hm",
            f"/api/v1/exeats/{exeat['id']}/override/",
            {"reason": "Urgent family emergency."},
        )
        self.assertEqual(housemaster_override.status_code, 403)

        response = self._post(
            "admin",
            f"/api/v1/exeats/{exeat['id']}/override/",
            {"reason": "Bereavement in the family."},
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertEqual(data["status"], Exeat.Status.APPROVED)
        self.assertTrue(ExeatReview.objects.filter(exeat_id=exeat["id"]).exists())

        verdict = {
            "outcome": ExeatReview.Outcome.UPHELD,
            "notes": "Evidence verified.",
        }
        refused = self._post(
            "senior", f"/api/v1/exeats/{exeat['id']}/review/", verdict
        )
        self.assertEqual(refused.status_code, 403, refused.content)
        decided = self._post(
            "domestic", f"/api/v1/exeats/{exeat['id']}/review/", verdict
        )
        self.assertEqual(decided.status_code, 200, decided.content)
        self.assertEqual(decided.json()["data"]["outcome"], ExeatReview.Outcome.UPHELD)

    def test_medical_lead_only_sees_medical_passes(self):
        medical_student = create_student(
            "EX-002", full_name="Medical Student", house=self.house, gender="female"
        )
        medical_exeat = Exeat.objects.create(
            student=medical_student,
            exeat_type=Exeat.ExeatType.MEDICAL,
            expected_departure=timezone.now() + timedelta(hours=1),
            expected_return=timezone.now() + timedelta(hours=4),
            destination="Hospital",
            reason="Clinic",
        )
        Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=timezone.now() + timedelta(hours=1),
            expected_return=timezone.now() + timedelta(hours=4),
            destination="Town",
            reason="Errand",
        )
        create_staff("medical", role=StaffRole.MEDICAL)
        token = self._token("medical")
        response = self.client.get("/api/v1/exeats/", **auth(token))
        self.assertEqual(response.status_code, 200)
        rows = response.json()["data"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], str(medical_exeat.pk))


class GateMovementApiTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.house = create_house("Gate House")
        self.student = create_student(
            "GM-001", full_name="Kwame Asare", house=self.house
        )
        self.admin = create_staff("admin", role=StaffRole.ADMIN)
        self.hm = create_staff("hm", role=StaffRole.HOUSEMASTER, house=self.house)
        self.gate = create_staff("gate", role=StaffRole.GATE_OFFICER)

        now = timezone.now()
        self.exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            expected_departure=now - timedelta(hours=1),
            expected_return=now + timedelta(hours=3),
            destination="Town",
            reason="Errand",
        )
        self.exeat.status = Exeat.Status.APPROVED
        self.exeat.approved_by_user = self.admin
        self.exeat.save()
        ExeatMovement.objects.get_or_create(exeat=self.exeat)

    def _post(self, username, path, payload):
        token = token_from(login(self.client, username))
        return self.client.post(
            path,
            data=json.dumps(payload),
            content_type="application/json",
            **auth(token),
        )

    def test_gate_departure_then_return(self):
        depart = self._post(
            "gate", "/api/v1/gate/depart/", {"exeat_id": str(self.exeat.pk)}
        )
        self.assertEqual(depart.status_code, 200, depart.content)
        self.assertTrue(depart.json()["data"]["recorded"])
        self.assertIsNotNone(depart.json()["data"]["movement"]["actual_departure"])

        duplicate = self._post(
            "gate", "/api/v1/gate/depart/", {"exeat_id": str(self.exeat.pk)}
        )
        self.assertEqual(duplicate.status_code, 409)

        returned = self._post(
            "gate", "/api/v1/gate/return/", {"exeat_id": str(self.exeat.pk)}
        )
        self.assertEqual(returned.status_code, 200, returned.content)
        self.assertIsNotNone(returned.json()["data"]["movement"]["actual_return"])

        duplicate_return = self._post(
            "gate", "/api/v1/gate/return/", {"exeat_id": str(self.exeat.pk)}
        )
        self.assertEqual(duplicate_return.status_code, 409)

    def test_return_requires_confirmed_departure(self):
        response = self._post(
            "gate", "/api/v1/gate/return/", {"exeat_id": str(self.exeat.pk)}
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["error"]["code"], "return_without_departure"
        )

    def test_housemaster_cannot_record_gate_movement(self):
        response = self._post(
            "hm", "/api/v1/gate/depart/", {"exeat_id": str(self.exeat.pk)}
        )
        self.assertEqual(response.status_code, 403)

    @patch(
        "core.services.operational.gate_duty_enforcement_enabled",
        return_value=True,
    )
    def test_gate_officer_without_active_duty_cannot_depart_or_return(
        self, _enforcement_enabled
    ):
        for path in ("/api/v1/gate/depart/", "/api/v1/gate/return/"):
            with self.subTest(path=path):
                response = self._post(
                    "gate", path, {"exeat_id": str(self.exeat.pk)}
                )
                self.assertEqual(response.status_code, 403)
                self.assertEqual(
                    response.json()["error"]["code"],
                    "gate_duty_required",
                )

    def test_departure_before_window_is_conflict(self):
        self.exeat.expected_departure = timezone.now() + timedelta(hours=2)
        self.exeat.save()
        response = self._post(
            "gate", "/api/v1/gate/depart/", {"exeat_id": str(self.exeat.pk)}
        )
        self.assertEqual(response.status_code, 409)

    def test_idempotency_key_replays_response(self):
        token = token_from(login(self.client, "gate"))
        payload = json.dumps({"exeat_id": str(self.exeat.pk)})
        first = self.client.post(
            "/api/v1/gate/depart/",
            data=payload,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="gate-depart-1",
            **auth(token),
        )
        self.assertEqual(first.status_code, 200)
        replay = self.client.post(
            "/api/v1/gate/depart/",
            data=payload,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="gate-depart-1",
            **auth(token),
        )
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay["Idempotent-Replayed"], "true")

    @override_settings(EXEAT_ALLOWED_START_HOUR=0, EXEAT_ALLOWED_END_HOUR=24)
    def test_api_gate_depart_and_return_reconcile_open_roll_call(self):
        session = create_roll_call_session(
            house=self.house,
            dormitory=self.student.dormitory,
            conducted_by=self.hm.housemaster,
            created_by=self.hm,
        )
        entry = session.entries.get(student=self.student)
        self.assertEqual(entry.status, RollCallEntry.Status.UNMARKED)

        depart = self._post(
            "gate", "/api/v1/gate/depart/", {"exeat_id": str(self.exeat.pk)}
        )
        self.assertEqual(depart.status_code, 200, depart.content)
        self.assertEqual(depart.json()["data"]["roll_call_reconciled"], 1)
        entry.refresh_from_db()
        self.assertEqual(entry.status, RollCallEntry.Status.ON_EXEAT)
        self.assertEqual(entry.status_source, RollCallEntry.StatusSource.GATE)

        returned = self._post(
            "gate", "/api/v1/gate/return/", {"exeat_id": str(self.exeat.pk)}
        )
        self.assertEqual(returned.status_code, 200, returned.content)
        entry.refresh_from_db()
        self.assertEqual(entry.status, RollCallEntry.Status.UNMARKED)
        self.assertEqual(entry.status_source, RollCallEntry.StatusSource.STAFF)

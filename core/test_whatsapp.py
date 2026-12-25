import hashlib
import hmac
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.forms import StudentRegistrationForm
from core.models import (
    ClassGroup,
    ConfigurationAuditLog,
    Dormitory,
    Exeat,
    GroupSMSCampaign,
    Guardian,
    House,
    HouseMaster,
    ExeatReconciliation,
    Programme,
    SchoolConfiguration,
    SMSConfiguration,
    StaffRole,
    Student,
    UserProfile,
    WhatsAppConfiguration,
    WhatsAppConversation,
    WhatsAppDelivery,
    WhatsAppHelpTopic,
    WhatsAppMessage,
)
from core.services.whatsapp import (
    WhatsAppAPIError,
    _build_student_status_reply,
    enqueue_exeat_event_whatsapp,
    enqueue_group_campaign_whatsapp,
    is_whatsapp_available_for_current_tenant,
    process_webhook_messages,
    school_schema_for_phone_number_id,
    send_whatsapp_template,
    whatsapp_configuration_errors,
)
from core.tasks import (
    dispatch_queued_whatsapp_deliveries,
    send_whatsapp_delivery_task,
    send_whatsapp_session_message_task,
)
from core.testing import create_active_calendar
from core.views import _save_staff_account

User = get_user_model()


@override_settings(
    TENANCY_ENABLED=False,
    WHATSAPP_ACCESS_TOKEN="test-token",
    WHATSAPP_PHONE_NUMBER_ID="123456789",
    WHATSAPP_APP_SECRET="test-app-secret",
    WHATSAPP_VERIFY_TOKEN="test-verify-token",
    WHATSAPP_GRAPH_API_VERSION="v21.0",
    WHATSAPP_TEMPLATE_LANGUAGE="en_US",
)
class WhatsAppIntegrationTests(TestCase):
    def setUp(self):
        create_active_calendar()
        self.house = House.objects.create(name="WhatsApp House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="WhatsApp Dormitory",
            gender=Dormitory.GenderBlock.MALE,
            capacity=10,
        )
        self.programme = Programme.objects.create(
            name="WhatsApp Programme",
            code="WAP",
        )
        self.class_group = ClassGroup.objects.create(
            name="1A",
            programme=self.programme,
        )
        self.guardian = Guardian.objects.create(
            full_name="Consenting Guardian",
            phone_number="0240000000",
            alt_phone_number="0240000001",
            whatsapp_opt_in=True,
        )
        self.student = Student.objects.create(
            admission_no="WA-001",
            index_number="WA-I001",
            full_name="WhatsApp Student",
            gender=Student.Gender.MALE,
            programme=self.programme,
            class_group=self.class_group,
            house=self.house,
            dormitory=self.dormitory,
            guardian=self.guardian,
        )
        self.housemaster = HouseMaster.objects.create(
            full_name="WhatsApp Housemaster",
            staff_id="WA-HM-001",
            phone_number="0240000002",
            house=self.house,
        )
        self.exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Family visit",
            destination="Accra",
            expected_departure=timezone.now(),
            expected_return=timezone.now() + timezone.timedelta(days=1),
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )
        WhatsAppConfiguration.objects.update_or_create(
            pk=1,
            defaults={"enabled": True},
        )

    def test_exeat_messages_require_consent_for_the_exact_primary_number(self):
        deliveries = enqueue_exeat_event_whatsapp(
            self.exeat,
            WhatsAppDelivery.EventType.APPROVED,
        )

        self.assertEqual(len(deliveries), 1)
        self.assertEqual(deliveries[0].phone_number, "+233240000000")
        self.assertEqual(deliveries[0].template_name, "school_exeat_update")
        self.assertEqual(
            deliveries[0].template_parameters[1],
            self.student.full_name,
        )
        self.assertNotEqual(
            deliveries[0].phone_number,
            "+233240000001",
            "An alternate number without its own consent must not be used.",
        )

    def test_requested_exeat_sends_consent_template_only_to_consent_guardian(self):
        secondary = Guardian.objects.create(
            full_name="Secondary Guardian",
            phone_number="0240000005",
            whatsapp_opt_in=True,
        )
        self.student.secondary_guardian = secondary
        self.student.save(update_fields=["secondary_guardian"])
        hm_user = User.objects.create_user(username="wa-hm-user", password="test-password")
        hm_user.profile.role = StaffRole.HOUSEMASTER
        hm_user.profile.phone_number = "0240000006"
        hm_user.profile.whatsapp_opt_in = True
        hm_user.profile.save(update_fields=["role", "phone_number", "whatsapp_opt_in"])
        self.housemaster.user = hm_user
        self.housemaster.save(update_fields=["user"])

        pending_exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Dental appointment",
            destination="Cape Coast",
            expected_departure=timezone.now() + timezone.timedelta(hours=2),
            expected_return=timezone.now() + timezone.timedelta(hours=6),
            status=Exeat.Status.PENDING,
        )
        link = "https://school.example.gh/gd/tok123/"
        deliveries = enqueue_exeat_event_whatsapp(
            pending_exeat,
            WhatsAppDelivery.EventType.REQUESTED,
            decision_link=link,
        )
        by_phone = {delivery.phone_number: delivery for delivery in deliveries}
        self.assertEqual(len(by_phone), 3)

        primary_delivery = by_phone["+233240000000"]
        self.assertEqual(primary_delivery.template_name, "school_exeat_consent")
        self.assertEqual(len(primary_delivery.template_parameters), 6)
        self.assertEqual(primary_delivery.template_parameters[5], link)

        for other_phone in ("+233240000005", "+233240000006"):
            other_delivery = by_phone[other_phone]
            self.assertEqual(other_delivery.template_name, "school_exeat_update")
            self.assertEqual(len(other_delivery.template_parameters), 5)
            self.assertNotIn(link, other_delivery.template_parameters)

        # When primary is opted out, secondary guardian becomes the consent recipient.
        self.guardian.whatsapp_opt_in = False
        self.guardian.save(update_fields=["whatsapp_opt_in"])
        second_exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Eye clinic",
            destination="Kumasi",
            expected_departure=timezone.now() + timezone.timedelta(hours=3),
            expected_return=timezone.now() + timezone.timedelta(hours=7),
            status=Exeat.Status.PENDING,
        )
        second_link = "https://school.example.gh/gd/tok456/"
        second_deliveries = {
            d.phone_number: d
            for d in enqueue_exeat_event_whatsapp(
                second_exeat,
                WhatsAppDelivery.EventType.REQUESTED,
                decision_link=second_link,
            )
        }
        self.assertNotIn("+233240000000", second_deliveries)
        self.assertEqual(
            second_deliveries["+233240000005"].template_name,
            "school_exeat_consent",
        )
        self.assertEqual(
            second_deliveries["+233240000005"].template_parameters[5],
            second_link,
        )
        self.assertEqual(
            second_deliveries["+233240000006"].template_name,
            "school_exeat_update",
        )

    def test_group_notices_skip_guardians_without_whatsapp_consent(self):
        opted_out_guardian = Guardian.objects.create(
            full_name="Nonconsenting Guardian",
            phone_number="0240000003",
            whatsapp_opt_in=False,
        )
        Student.objects.create(
            admission_no="WA-002",
            index_number="WA-I002",
            full_name="Second WhatsApp Student",
            gender=Student.Gender.MALE,
            programme=self.programme,
            class_group=self.class_group,
            house=self.house,
            dormitory=self.dormitory,
            guardian=opted_out_guardian,
        )
        administrator = User.objects.create_user(
            username="wa-admin",
            password="test-password",
        )
        campaign = GroupSMSCampaign.objects.create(
            scope=GroupSMSCampaign.Scope.ALL_BOARDERS,
            message="School closes on Friday.",
            status=GroupSMSCampaign.Status.APPROVED,
            created_by=administrator,
        )

        deliveries = enqueue_group_campaign_whatsapp(campaign)

        self.assertEqual(len(deliveries), 1)
        self.assertEqual(deliveries[0].phone_number, "+233240000000")
        self.assertEqual(deliveries[0].template_name, "school_notice")

    @patch("core.services.whatsapp.send_whatsapp_template", return_value="wamid.sent")
    def test_delivery_task_stores_meta_acceptance_reference(self, _send_template):
        delivery = WhatsAppDelivery.objects.create(
            event_type=WhatsAppDelivery.EventType.APPROVED,
            phone_number="+233240000000",
            template_name="school_exeat_update",
            language_code="en_US",
            template_parameters=[],
            dedupe_key="task:accepted",
        )
        from core.tasks import send_whatsapp_delivery_task

        result = send_whatsapp_delivery_task.run(str(delivery.pk))

        delivery.refresh_from_db()
        self.assertTrue(result)
        self.assertEqual(delivery.status, WhatsAppDelivery.Status.SENT)
        self.assertEqual(delivery.provider_reference, "wamid.sent")
        self.assertEqual(delivery.attempts, 1)

    def test_student_form_records_guardian_consent_and_resets_it_on_number_change(self):
        administrator = User.objects.create_user(
            username="wa-student-admin",
            password="test-password",
        )
        guardian = Guardian.objects.create(
            full_name="Form Guardian",
            phone_number="+233240000010",
            whatsapp_opt_in=False,
        )
        student = Student.objects.create(
            admission_no="WA-FORM-001",
            index_number="WA-FORM-I001",
            full_name="Form Student",
            gender=Student.Gender.MALE,
            programme=self.programme,
            class_group=self.class_group,
            house=self.house,
            dormitory=self.dormitory,
            guardian=guardian,
            residency=Student.ResidencyStatus.BOARDING,
        )
        form_data = {
            "admission_no": student.admission_no,
            "index_number": student.index_number,
            "full_name": student.full_name,
            "gender": student.gender,
            "programme": self.programme.pk,
            "class_group": self.class_group.pk,
            "residency": Student.ResidencyStatus.BOARDING,
            "house": self.house.pk,
            "dormitory": self.dormitory.pk,
            "guardian_name": guardian.full_name,
            "guardian_phone": guardian.phone_number,
            "guardian_whatsapp_opt_in": "on",
        }
        form = StudentRegistrationForm(
            data=form_data,
            instance=student,
            actor=administrator,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        guardian.refresh_from_db()
        self.assertTrue(guardian.whatsapp_opt_in)
        self.assertEqual(guardian.whatsapp_consent_updated_by, administrator)

        changed_number_form = StudentRegistrationForm(
            data={**form_data, "guardian_phone": "+233240000011"},
            instance=student,
            actor=administrator,
        )
        self.assertTrue(changed_number_form.is_valid(), changed_number_form.errors)
        changed_student = changed_number_form.save()
        self.assertFalse(changed_student.guardian.whatsapp_opt_in)

    def test_staff_phone_change_clears_whatsapp_consent(self):
        administrator = User.objects.create_superuser(
            username="wa-staff-admin",
            email="admin@example.test",
            password="test-password",
        )
        staff_user = User.objects.create_user(
            username="wa-staff",
            password="test-password",
        )
        profile = staff_user.profile
        profile.phone_number = "+233240000020"
        profile.whatsapp_opt_in = True
        profile.save()
        request = RequestFactory().post("/configuration/save/staff/")
        request.user = administrator

        _save_staff_account(
            request,
            {
                "username": staff_user.username,
                "first_name": "",
                "last_name": "",
                "email": "",
                "phone_number": "+233240000021",
                "whatsapp_opt_in": True,
                "role": StaffRole.GATE_OFFICER,
                "house": None,
                "roll_call_dormitories": [],
                "password": "",
                "is_active": True,
            },
            user=staff_user,
        )

        profile.refresh_from_db()
        self.assertFalse(profile.whatsapp_opt_in)
        self.assertEqual(profile.whatsapp_consent_updated_by, administrator)

    def test_staff_creation_can_record_whatsapp_consent(self):
        administrator = User.objects.create_superuser(
            username="wa-staff-create-admin",
            email="create-admin@example.test",
            password="test-password",
        )
        request = RequestFactory().post("/configuration/save/staff/")
        request.user = administrator

        staff_user = _save_staff_account(
            request,
            {
                "username": "wa-consenting-staff",
                "first_name": "Staff",
                "last_name": "Member",
                "email": "",
                "phone_number": "+233240000022",
                "whatsapp_opt_in": True,
                "role": StaffRole.GATE_OFFICER,
                "house": None,
                "roll_call_dormitories": [],
                "password": "test-password",
                "is_active": True,
            },
        )

        staff_user.profile.refresh_from_db()
        self.assertTrue(staff_user.profile.whatsapp_opt_in)
        self.assertEqual(
            staff_user.profile.whatsapp_consent_updated_by,
            administrator,
        )

    @override_settings(BACKGROUND_JOBS_ENABLED=False)
    def test_signed_webhook_updates_delivery_status(self):
        delivery = WhatsAppDelivery.objects.create(
            event_type=WhatsAppDelivery.EventType.APPROVED,
            phone_number="+233240000000",
            template_name="school_exeat_update",
            language_code="en_US",
            template_parameters=[],
            provider_reference="wamid.test-message",
            dedupe_key="webhook:test",
            status=WhatsAppDelivery.Status.SENT,
        )
        body = json.dumps(
            {
                "entry": [
                    {
                        "changes": [
                            {
                                "value": {
                                    "statuses": [
                                        {
                                            "id": delivery.provider_reference,
                                            "status": "delivered",
                                            "timestamp": str(int(timezone.now().timestamp())),
                                        }
                                    ]
                                }
                            }
                        ]
                    }
                ]
            }
        ).encode()
        signature = "sha256=" + hmac.new(
            b"test-app-secret",
            body,
            hashlib.sha256,
        ).hexdigest()

        response = Client().post(
            reverse("core:whatsapp_webhook"),
            data=body,
            content_type="application/json",
            HTTP_X_HUB_SIGNATURE_256=signature,
        )

        self.assertEqual(response.status_code, 200)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, WhatsAppDelivery.Status.DELIVERED)
        self.assertIsNotNone(delivery.delivered_at)

    def test_invalid_webhook_signature_is_rejected(self):
        response = Client().post(
            reverse("core:whatsapp_webhook"),
            data=b'{"entry":[]}',
            content_type="application/json",
            HTTP_X_HUB_SIGNATURE_256="sha256=invalid",
        )

        self.assertEqual(response.status_code, 403)

    def test_whatsapp_switch_is_independent_from_sms(self):
        administrator = User.objects.create_user(
            username="wa-config-admin",
            password="test-password",
        )
        UserProfile.objects.update_or_create(
            user=administrator,
            defaults={"role": StaffRole.ADMIN},
        )
        self.client.force_login(administrator)
        WhatsAppConfiguration.objects.update(enabled=False)
        SMSConfiguration.objects.update_or_create(
            pk=1,
            defaults={"enabled": False},
        )

        with override_settings(BACKGROUND_JOBS_ENABLED=True):
            response = self.client.post(
                reverse("core:set_whatsapp_enabled"),
                {"enabled": "true"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(WhatsAppConfiguration.objects.get(pk=1).enabled)
        self.assertFalse(SMSConfiguration.is_enabled())


@override_settings(
    TENANCY_ENABLED=False,
    WHATSAPP_ACCESS_TOKEN="test-token",
    WHATSAPP_PHONE_NUMBER_ID="123456789",
    WHATSAPP_APP_SECRET="test-app-secret",
    WHATSAPP_VERIFY_TOKEN="test-verify-token",
    WHATSAPP_GRAPH_API_VERSION="v21.0",
    WHATSAPP_TEMPLATE_LANGUAGE="en_US",
)
class WhatsAppCloudAPITests(SimpleTestCase):
    @override_settings(TENANCY_ENABLED=True)
    @patch("tenancy.entitlements.feature_enabled", return_value=False)
    @patch(
        "core.services.whatsapp.get_current_schema",
        return_value=SimpleNamespace(schema_name="other-school"),
    )
    def test_tenant_mode_rejects_non_pilot_schema(self, _get_schema, _feature_enabled):
        self.assertIn(
            "WhatsApp requires the Guardian Communication entitlement.",
            whatsapp_configuration_errors(),
        )

    @patch("core.services.whatsapp.requests.post")
    def test_sends_only_an_approved_template_payload(self, post):
        response = Mock()
        response.ok = True
        response.status_code = 200
        response.json.return_value = {"messages": [{"id": "wamid.accepted"}]}
        post.return_value = response
        delivery = WhatsAppDelivery(
            phone_number="+233240000000",
            template_name="school_notice",
            language_code="en_US",
            template_parameters=["Guardian", "Notice text"],
        )

        message_id = send_whatsapp_template(delivery)

        self.assertEqual(message_id, "wamid.accepted")
        self.assertEqual(
            post.call_args.kwargs["json"]["template"]["name"],
            "school_notice",
        )
        self.assertEqual(
            post.call_args.kwargs["json"]["template"]["components"][0]["parameters"],
            [
                {"type": "text", "text": "Guardian"},
                {"type": "text", "text": "Notice text"},
            ],
        )


@override_settings(
    TENANCY_ENABLED=False,
    CELERY_TASK_ALWAYS_EAGER=True,
    CELERY_TASK_EAGER_PROPAGATES=True,
    WHATSAPP_ACCESS_TOKEN="test-token",
    WHATSAPP_PHONE_NUMBER_ID="123456789",
    WHATSAPP_APP_SECRET="test-app-secret",
    WHATSAPP_VERIFY_TOKEN="test-verify-token",
    WHATSAPP_GRAPH_API_VERSION="v21.0",
    WHATSAPP_TEMPLATE_LANGUAGE="en_US",
)
class WhatsAppTwoWayHelpAndInboxTests(TestCase):
    def setUp(self):
        # captureOnCommitCallbacks(execute=True) really fills the cache, and the
        # test rollback does not empty it again.
        self.addCleanup(cache.clear)
        create_active_calendar()
        self.house = House.objects.create(name="Pioneer House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Block A",
            gender=Dormitory.GenderBlock.MALE,
            capacity=20,
        )
        self.programme = Programme.objects.create(name="Science", code="SCI")
        self.class_group = ClassGroup.objects.create(
            name="2A",
            programme=self.programme,
        )
        self.guardian = Guardian.objects.create(
            full_name="Akosua Mensah",
            phone_number="0241112222",
            whatsapp_opt_in=True,
        )
        self.student = Student.objects.create(
            admission_no="WA-201",
            index_number="WA-I201",
            full_name="Kwame Mensah",
            gender=Student.Gender.MALE,
            programme=self.programme,
            class_group=self.class_group,
            house=self.house,
            dormitory=self.dormitory,
            guardian=self.guardian,
        )
        self.housemaster = HouseMaster.objects.create(
            full_name="Mr. Boateng",
            staff_id="HM-WA-1",
            phone_number="0249998888",
            house=self.house,
        )
        self.exeat = Exeat.objects.create(
            student=self.student,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Medical review",
            destination="Kumasi",
            expected_departure=timezone.now(),
            expected_return=timezone.now() + timezone.timedelta(hours=6),
            status=Exeat.Status.APPROVED,
            approved_by=self.housemaster,
        )
        WhatsAppConfiguration.objects.update_or_create(
            pk=1,
            defaults={"enabled": True, "two_way_help_enabled": True},
        )
        self.admin = User.objects.create_user(
            username="wa-inbox-admin",
            password="test-password",
        )
        UserProfile.objects.update_or_create(
            user=self.admin,
            defaults={"role": StaffRole.ADMIN},
        )
        self.senior_hm = User.objects.create_user(
            username="wa-inbox-senior",
            password="test-password",
        )
        UserProfile.objects.update_or_create(
            user=self.senior_hm,
            defaults={"role": StaffRole.SENIOR_HOUSEMASTER},
        )
        self.domestic_head = User.objects.create_user(
            username="wa-inbox-domestic",
            password="test-password",
        )
        UserProfile.objects.update_or_create(
            user=self.domestic_head,
            defaults={"role": StaffRole.DOMESTIC_HEAD},
        )
        self.teacher = User.objects.create_user(
            username="wa-inbox-teacher",
            password="test-password",
        )
        UserProfile.objects.update_or_create(
            user=self.teacher,
            defaults={"role": StaffRole.TEACHER},
        )

    def _signed_webhook_post(self, payload: dict):
        body = json.dumps(payload).encode()
        signature = "sha256=" + hmac.new(
            b"test-app-secret",
            body,
            hashlib.sha256,
        ).hexdigest()
        return self.client.post(
            reverse("core:whatsapp_webhook"),
            data=body,
            content_type="application/json",
            HTTP_X_HUB_SIGNATURE_256=signature,
        )

    def _text_payload(self, wamid: str, wa_from: str, text: str, profile_name: str = "Parent"):
        return {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "contacts": [
                                    {
                                        "wa_id": wa_from,
                                        "profile": {"name": profile_name},
                                    }
                                ],
                                "messages": [
                                    {
                                        "from": wa_from,
                                        "id": wamid,
                                        "timestamp": str(int(timezone.now().timestamp())),
                                        "type": "text",
                                        "text": {"body": text},
                                    }
                                ],
                            }
                        }
                    ]
                }
            ]
        }

    def _interactive_payload(self, wamid: str, wa_from: str, list_id: str, title: str):
        return {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "messages": [
                                    {
                                        "from": wa_from,
                                        "id": wamid,
                                        "timestamp": str(int(timezone.now().timestamp())),
                                        "type": "interactive",
                                        "interactive": {
                                            "type": "list_reply",
                                            "list_reply": {"id": list_id, "title": title},
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                }
            ]
        }

    @patch("core.services.whatsapp.requests.post")
    def test_inbound_greeting_sends_interactive_menu_and_deduplicates_wamid(self, post):
        api_resp = Mock(ok=True, status_code=200)
        api_resp.json.return_value = {"messages": [{"id": "wamid.out.menu1"}]}
        post.return_value = api_resp

        payload = self._text_payload("wamid.in.1", "233241112222", "Hi", "Akosua")
        with self.captureOnCommitCallbacks(execute=True):
            response = self._signed_webhook_post(payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(post.call_count, 1)
        sent_json = post.call_args.kwargs["json"]
        self.assertEqual(sent_json["type"], "interactive")
        self.assertEqual(sent_json["interactive"]["type"], "list")
        rows = sent_json["interactive"]["action"]["sections"][0]["rows"]
        self.assertLessEqual(len(rows), 10)
        self.assertIn("status", [r["id"] for r in rows])
        self.assertIn("housemaster", [r["id"] for r in rows])

        # Duplicate retry from Meta with the same wamid must not send a second reply
        with self.captureOnCommitCallbacks(execute=True):
            retry_response = self._signed_webhook_post(payload)
        self.assertEqual(retry_response.status_code, 200)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(WhatsAppMessage.objects.count(), 2)

        # Delivery receipt callback updates WhatsAppMessage status
        receipt_payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "statuses": [
                                    {
                                        "id": "wamid.out.menu1",
                                        "status": "read",
                                        "timestamp": str(int(timezone.now().timestamp())),
                                    }
                                ]
                            }
                        }
                    ]
                }
            ]
        }
        receipt_resp = self._signed_webhook_post(receipt_payload)
        self.assertEqual(receipt_resp.status_code, 200)
        outbound = WhatsAppMessage.objects.get(provider_message_id="wamid.out.menu1")
        self.assertEqual(outbound.delivery_status, WhatsAppMessage.DeliveryStatus.READ)

    @patch("core.services.whatsapp.requests.post")
    def test_verified_guardian_receives_live_exeat_status_and_housemaster(self, post):
        api_resp = Mock(ok=True, status_code=200)
        api_resp.json.side_effect = [
            {"messages": [{"id": "wamid.out.status"}]},
            {"messages": [{"id": "wamid.out.hm"}]},
        ]
        post.return_value = api_resp

        with self.captureOnCommitCallbacks(execute=True):
            self._signed_webhook_post(
                self._interactive_payload("wamid.in.s1", "233241112222", "status", "Child Exeat Status")
            )
            self._signed_webhook_post(
                self._interactive_payload("wamid.in.h1", "233241112222", "housemaster", "Housemaster Contact")
            )

        status_msg = WhatsAppMessage.objects.get(provider_message_id="wamid.out.status")
        hm_msg = WhatsAppMessage.objects.get(provider_message_id="wamid.out.hm")
        self.assertIn(self.student.full_name, status_msg.body)
        self.assertIn(self.exeat.exeat_number, status_msg.body)
        self.assertIn("Mr. Boateng", hm_msg.body)
        self.assertIn("0249998888", hm_msg.body)

    @patch("core.services.whatsapp.requests.post")
    def test_basic_school_parents_get_no_exeat_or_house_options(self, post):
        post.return_value = Mock(ok=True, status_code=200)
        post.return_value.json.side_effect = [
            {"messages": [{"id": f"wamid.out.b{number}"}]} for number in range(4)
        ]

        def menu(wamid):
            with self.captureOnCommitCallbacks(execute=True):
                self._signed_webhook_post(
                    self._text_payload(wamid, "233241112222", "Menu")
                )
            sent = post.call_args.kwargs["json"]["interactive"]
            return [row["id"] for row in sent["action"]["sections"][0]["rows"]]

        school = SchoolConfiguration.get_solo()
        school.enabled_levels = ["JHS", "SHS"]
        school.save()
        self.assertIn("status", menu("wamid.in.b1"))

        ClassGroup.objects.filter(pk=self.student.class_group_id).update(
            school_level="JHS", grade_number=1
        )
        options = menu("wamid.in.b2")
        self.assertNotIn("status", options)
        self.assertNotIn("housemaster", options)
        self.assertIn("staff", options)

        # A tap on an older menu goes to school staff instead of an exeat answer.
        with self.captureOnCommitCallbacks(execute=True):
            self._signed_webhook_post(
                self._interactive_payload("wamid.in.b3", "233241112222", "status", "x")
            )
        self.assertFalse(
            WhatsAppMessage.objects.filter(body__contains="Exeat Status*").exists()
        )
        self.assertTrue(WhatsAppConversation.objects.get().needs_staff_reply)

    def test_reconciled_student_out_is_reported_as_out(self):
        ExeatReconciliation.objects.create(
            exeat=self.exeat,
            outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
            actual_departure=timezone.now() - timezone.timedelta(minutes=20),
            reason="Gate departure scan was missed",
            reconciled_by=self.housemaster.user if self.housemaster.user_id else None,
        )

        body = _build_student_status_reply([self.student])

        self.assertIn("Out on Exeat", body)
        self.assertNotIn("On Campus (No active exeat)", body)

    @patch("core.services.whatsapp.requests.post")
    def test_unrecognized_caller_cannot_access_student_status(self, post):
        api_resp = Mock(ok=True, status_code=200)
        api_resp.json.return_value = {"messages": [{"id": "wamid.out.anon"}]}
        post.return_value = api_resp

        with self.captureOnCommitCallbacks(execute=True):
            self._signed_webhook_post(
                self._text_payload("wamid.in.anon1", "233550009999", "status", "Stranger")
            )

        reply = WhatsAppMessage.objects.get(provider_message_id="wamid.out.anon")
        self.assertNotIn(self.student.full_name, reply.body)
        self.assertNotIn(self.exeat.exeat_number, reply.body)
        self.assertIn("could not match", reply.body.lower())

    @patch("core.services.whatsapp.requests.post")
    def test_custom_help_topic_selection_and_staff_escalation(self, post):
        topic = WhatsAppHelpTopic.objects.create(
            title="Fee Payments",
            short_description="School account details",
            answer_text="Pay fees at GCB Bank Account 123456.",
            display_order=5,
            is_active=True,
        )
        api_resp = Mock(ok=True, status_code=200)
        api_resp.json.side_effect = [
            {"messages": [{"id": "wamid.out.topic"}]},
            {"messages": [{"id": "wamid.out.esc"}]},
        ]
        post.return_value = api_resp

        with self.captureOnCommitCallbacks(execute=True):
            self._signed_webhook_post(
                self._interactive_payload(
                    "wamid.in.topic", "233241112222", f"topic:{topic.pk}", topic.title
                )
            )
            self._signed_webhook_post(
                self._text_payload("wamid.in.esc", "233241112222", "Please call me about fees")
            )

        topic_reply = WhatsAppMessage.objects.get(provider_message_id="wamid.out.topic")
        self.assertIn("GCB Bank Account 123456", topic_reply.body)
        conversation = WhatsAppConversation.objects.get(phone_number="+233241112222")
        self.assertTrue(conversation.needs_staff_reply)

    def test_admin_can_manage_help_topics_and_non_pilot_tenant_hides_whatsapp(self):
        self.client.force_login(self.admin)
        create_resp = self.client.post(
            reverse("core:configuration_entity_create", args=["whatsapp_help_topic"]),
            {
                "title": "Term Resumption",
                "short_description": "Next term opening date",
                "answer_text": "Boarders report on 10 January by 16:00.",
                "display_order": 15,
                "is_active": "on",
            },
        )
        self.assertEqual(create_resp.status_code, 302)
        topic = WhatsAppHelpTopic.objects.get(title="Term Resumption")

        update_resp = self.client.post(
            reverse("core:configuration_entity_update", args=["whatsapp_help_topic", topic.pk]),
            {
                "title": "Term Reopening",
                "short_description": "Updated opening date",
                "answer_text": "Boarders report on 12 January.",
                "display_order": 15,
                "is_active": "on",
            },
        )
        self.assertEqual(update_resp.status_code, 302)
        topic.refresh_from_db()
        self.assertEqual(topic.title, "Term Reopening")

        delete_resp = self.client.post(
            reverse("core:configuration_entity_delete", args=["whatsapp_help_topic", topic.pk])
        )
        self.assertEqual(delete_resp.status_code, 302)
        self.assertFalse(WhatsAppHelpTopic.objects.filter(pk=topic.pk).exists())

        with override_settings(TENANCY_ENABLED=True, WHATSAPP_TENANT_SCHEMA="atebubu_shs"):
            with patch(
                "core.services.whatsapp.get_current_schema",
                return_value=SimpleNamespace(schema_name="other_shs"),
            ):
                self.assertFalse(is_whatsapp_available_for_current_tenant())

        with patch(
            "core.services.whatsapp.is_whatsapp_available_for_current_tenant",
            return_value=False,
        ):
            hub_resp = self.client.get(reverse("core:configuration"))
            self.assertEqual(hub_resp.status_code, 200)
            self.assertNotContains(hub_resp, "Pre-Defined WhatsApp Help Questions")

    @patch("core.services.whatsapp.requests.post")
    def test_inbox_permissions_and_24h_reply_window_enforcement(self, post):
        api_resp = Mock(ok=True, status_code=200)
        api_resp.json.return_value = {"messages": [{"id": "wamid.out.staff1"}]}
        post.return_value = api_resp

        conversation = WhatsAppConversation.objects.create(
            phone_number="+233241112222",
            guardian=self.guardian,
            last_inbound_at=timezone.now() - timezone.timedelta(hours=1),
            last_message_preview="Can I visit on Friday?",
            needs_staff_reply=True,
        )

        # Teachers and Senior Housemasters cannot access WhatsApp inbox
        for denied_user in (self.teacher, self.senior_hm):
            self.client.force_login(denied_user)
            denied = self.client.get(reverse("core:whatsapp_inbox"))
            self.assertRedirects(
                denied,
                reverse("core:dashboard"),
                fetch_redirect_response=False,
            )

        # Assistant Headmaster (Domestic) can open inbox and send a reply within 24h
        self.client.force_login(self.domestic_head)
        inbox_resp = self.client.get(reverse("core:whatsapp_inbox"))
        self.assertEqual(inbox_resp.status_code, 200)
        self.assertContains(inbox_resp, "Akosua Mensah")
        self.assertContains(inbox_resp, "24h Reply Window Open")

        # Searching by student finds primary and secondary guardians.
        secondary = Guardian.objects.create(
            full_name="Second Guardian", phone_number="+233249998877"
        )
        self.student.secondary_guardian = secondary
        self.student.save(update_fields=["secondary_guardian"])
        WhatsAppConversation.objects.create(
            phone_number=secondary.phone_number, guardian=secondary
        )
        found = self.client.get(
            reverse("core:whatsapp_inbox"), {"q": self.student.full_name}
        )
        self.assertContains(found, "Akosua Mensah")
        self.assertContains(found, "Second Guardian")

        with self.captureOnCommitCallbacks(execute=True):
            reply_resp = self.client.post(
                reverse("core:whatsapp_reply", args=[conversation.pk]),
                {"message": "Visiting is open on Saturday from 10:00 to 16:00."},
            )
        self.assertEqual(reply_resp.status_code, 302)
        conversation.refresh_from_db()
        self.assertFalse(conversation.needs_staff_reply)
        self.assertTrue(
            WhatsAppMessage.objects.filter(
                conversation=conversation,
                sender_type=WhatsAppMessage.SenderType.STAFF,
                provider_message_id="wamid.out.staff1",
            ).exists()
        )

        # Expired 24h window blocks manual staff reply cleanly without sending HTTP POST
        conversation.last_inbound_at = timezone.now() - timezone.timedelta(hours=25)
        conversation.save(update_fields=["last_inbound_at"])
        expired_resp = self.client.post(
            reverse("core:whatsapp_reply", args=[conversation.pk]),
            {"message": "Too late"},
            follow=True,
        )
        self.assertEqual(expired_resp.status_code, 200)
        self.assertContains(expired_resp, "24-hour customer service reply window has expired")
        self.assertEqual(post.call_count, 1)

        # Resolve and reopen
        resolve_resp = self.client.post(
            reverse("core:whatsapp_resolve_conversation", args=[conversation.pk])
        )
        self.assertEqual(resolve_resp.status_code, 302)
        conversation.refresh_from_db()
        self.assertTrue(conversation.is_resolved)


WHATSAPP_TEST_SETTINGS = {
    "TENANCY_ENABLED": False,
    "BACKGROUND_JOBS_ENABLED": False,
    "WHATSAPP_ACCESS_TOKEN": "test-token",
    "WHATSAPP_PHONE_NUMBER_ID": "111",
    "WHATSAPP_APP_SECRET": "test-app-secret",
    "WHATSAPP_VERIFY_TOKEN": "test-verify-token",
    "WHATSAPP_GRAPH_API_VERSION": "v21.0",
    "WHATSAPP_TEMPLATE_LANGUAGE": "en_US",
}


def _accepted(message_id="wamid.out"):
    response = Mock(ok=True, status_code=200)
    response.json.return_value = {"messages": [{"id": message_id}]}
    return response


def _refused(status_code, code):
    response = Mock(ok=False, status_code=status_code)
    response.json.return_value = {"error": {"code": code, "message": "Refused"}}
    return response


def _inbound(phone_number_id="111", wamid="wamid.in", text="Hi", **extra):
    message = {
        "id": wamid,
        "from": "233240000009",
        "timestamp": str(int(timezone.now().timestamp())),
        "type": "text",
        "text": {"body": text},
        **extra,
    }
    return {
        "metadata": {"phone_number_id": phone_number_id},
        "messages": [message],
    }


def _webhook(*values):
    return {"entry": [{"id": "waba", "changes": [{"value": v} for v in values]}]}


def _post_signed(client, payload):
    body = json.dumps(payload).encode()
    digest = hmac.new(b"test-app-secret", body, hashlib.sha256).hexdigest()
    return client.post(
        reverse("core:whatsapp_webhook"),
        data=body,
        content_type="application/json",
        HTTP_X_HUB_SIGNATURE_256=f"sha256={digest}",
    )


@override_settings(
    **{
        **WHATSAPP_TEST_SETTINGS,
        "TENANCY_ENABLED": True,
        "WHATSAPP_TENANT_SCHEMA": "school_a",
        "WHATSAPP_PHONE_NUMBER_TENANT_MAP": {"222": "school_b"},
    }
)
class WhatsAppSchoolNumberTests(SimpleTestCase):
    """Real subscription rules, with only the stored subscription replaced."""

    def _as_school(self, schema_name, plan_tier="starter", features=None):
        subscription = SimpleNamespace(
            plan_tier=plan_tier,
            features=features or {},
            active_grants={},
            ineffective_groups=set(),
            lifecycle_status="active",
        )
        for target, value in (
            ("tenancy.entitlements._subscription", subscription),
            (
                "core.services.whatsapp.get_current_schema",
                SimpleNamespace(schema_name=schema_name),
            ),
        ):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_every_plan_with_a_number_can_use_whatsapp(self):
        for plan_tier in ("free", "starter", "standard", "premium", "pilot", "enterprise"):
            with self.subTest(plan_tier=plan_tier):
                self._as_school("school_a", plan_tier)
                self.assertTrue(is_whatsapp_available_for_current_tenant())
                self.assertEqual(whatsapp_configuration_errors(), [])

    def test_school_without_guardian_communication_is_refused(self):
        self._as_school("school_a", features={"guardian_communication": False})
        self.assertFalse(is_whatsapp_available_for_current_tenant())

    def test_school_without_a_number_never_uses_another_schools_number(self):
        self._as_school("school_c")
        self.assertFalse(is_whatsapp_available_for_current_tenant())
        self.assertIn(
            "No WhatsApp number is assigned to this school.",
            whatsapp_configuration_errors(),
        )
        delivery = WhatsAppDelivery(
            phone_number="+233240000009", template_name="t", language_code="en_US"
        )
        with patch("core.services.whatsapp.requests.post") as post:
            with self.assertRaises(WhatsAppAPIError):
                send_whatsapp_template(delivery)
        post.assert_not_called()

    @patch("core.services.whatsapp.requests.post", return_value=_accepted())
    def test_each_school_sends_from_its_own_number(self, post):
        delivery = WhatsAppDelivery(
            phone_number="+233240000009", template_name="t", language_code="en_US"
        )
        for schema_name, phone_number_id in (("school_a", "111"), ("school_b", "222")):
            with self.subTest(schema_name=schema_name):
                self._as_school(schema_name)
                send_whatsapp_template(delivery)
                self.assertIn(f"/{phone_number_id}/messages", post.call_args.args[0])

    def test_a_number_mapped_to_another_school_overrides_the_default(self):
        with override_settings(WHATSAPP_PHONE_NUMBER_TENANT_MAP={"111": "school_b"}):
            self.assertEqual(school_schema_for_phone_number_id("111"), "school_b")
            self._as_school("school_a")
            self.assertFalse(is_whatsapp_available_for_current_tenant())

    @override_settings(BACKGROUND_JOBS_ENABLED=True)
    @patch("core.tasks.process_whatsapp_webhook_payload_task.delay")
    @patch("core.tasks._tenant_context")
    def test_a_batched_webhook_is_split_between_schools(self, _context, delay):
        from core.views import _receive_whatsapp_payload

        _receive_whatsapp_payload(
            _webhook(
                _inbound("111", "wamid.a"),
                _inbound("222", "wamid.b"),
                _inbound("999", "wamid.unassigned"),
            )
        )

        received = {
            call.kwargs["tenant_schema"]: [
                message["id"]
                for entry in call.kwargs["payload"]["entry"]
                for change in entry["changes"]
                for message in change["value"]["messages"]
            ]
            for call in delay.call_args_list
        }
        self.assertEqual(received, {"school_a": ["wamid.a"], "school_b": ["wamid.b"]})


@override_settings(**WHATSAPP_TEST_SETTINGS)
class WhatsAppReliabilityTests(TestCase):
    phone = "+233240000009"

    def setUp(self):
        WhatsAppConfiguration.objects.update_or_create(
            pk=1, defaults={"enabled": True}
        )

    def _delivery(self, **fields):
        defaults = {
            "event_type": WhatsAppDelivery.EventType.GROUP,
            "phone_number": self.phone,
            "template_name": "school_notice",
            "language_code": "en_US",
            "template_parameters": ["Parent", "Notice"],
            "dedupe_key": "reliability",
        }
        return WhatsAppDelivery.objects.create(**{**defaults, **fields})

    def _reply(self, *, inbound_hours_ago=0, queued_minutes_ago=0):
        now = timezone.now()
        conversation = WhatsAppConversation.objects.create(
            phone_number=self.phone,
            last_inbound_at=now - timezone.timedelta(hours=inbound_hours_ago),
        )
        message = WhatsAppMessage.objects.create(
            conversation=conversation,
            direction=WhatsAppMessage.Direction.OUTBOUND,
            sender_type=WhatsAppMessage.SenderType.STAFF,
            body="Hello",
            delivery_status=WhatsAppMessage.DeliveryStatus.QUEUED,
        )
        WhatsAppMessage.objects.filter(pk=message.pk).update(
            updated_at=now - timezone.timedelta(minutes=queued_minutes_ago)
        )
        return message

    def test_malformed_webhooks_are_acknowledged(self):
        for payload in (
            {"entry": []},
            {"entry": None},
            {"entry": [None, {"changes": []}, {"changes": [None, {"value": None}]}]},
        ):
            with self.subTest(payload=payload):
                self.assertEqual(_post_signed(self.client, payload).status_code, 200)

    def test_verification_rejects_a_non_ascii_token(self):
        response = self.client.get(
            reverse("core:whatsapp_webhook"),
            {
                "hub.mode": "subscribe",
                "hub.verify_token": "caf\u00e9",
                "hub.challenge": "1",
            },
        )
        self.assertEqual(response.status_code, 403)

    def test_webhook_for_another_number_is_ignored(self):
        response = _post_signed(self.client, _webhook(_inbound("999")))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(WhatsAppMessage.objects.exists())

    @patch("core.services.whatsapp.requests.post", return_value=_accepted())
    def test_stop_opts_out_staff_and_cancels_waiting_messages(self, post):
        guardian = Guardian.objects.create(
            full_name="Parent", phone_number="0240000009", whatsapp_opt_in=True
        )
        user = User.objects.create_user(username="wa-stop", password="test-password")
        UserProfile.objects.update_or_create(
            user=user,
            defaults={"phone_number": self.phone, "whatsapp_opt_in": True},
        )
        waiting = self._delivery()
        other = self._delivery(phone_number="+233240000010", dedupe_key="other")

        process_webhook_messages(_webhook(_inbound(text="STOP")))

        guardian.refresh_from_db()
        waiting.refresh_from_db()
        other.refresh_from_db()
        self.assertFalse(guardian.whatsapp_opt_in)
        self.assertFalse(UserProfile.objects.get(user=user).whatsapp_opt_in)
        self.assertEqual(waiting.status, WhatsAppDelivery.Status.FAILED)
        self.assertIn("opted out", waiting.last_error)
        self.assertEqual(other.status, WhatsAppDelivery.Status.QUEUED)
        self.assertFalse(send_whatsapp_delivery_task(str(waiting.pk)))
        post.assert_not_called()

    @patch("core.services.whatsapp.requests.post", return_value=_accepted())
    def test_template_text_is_sent_on_one_line(self, post):
        send_whatsapp_template(
            self._delivery(template_parameters=["Parent", "Line one\n\nLine\ttwo"])
        )
        parameters = post.call_args.kwargs["json"]["template"]["components"][0][
            "parameters"
        ]
        self.assertEqual(parameters[1]["text"], "Line one Line two")

    @patch("core.services.whatsapp.requests.post")
    def test_only_temporary_meta_errors_are_retried(self, post):
        for status_code, code, retryable in (
            (400, 132001, False),
            (401, 190, False),
            (400, 131056, True),
            (429, 130429, True),
            (503, None, True),
        ):
            with self.subTest(status_code=status_code, code=code):
                post.return_value = _refused(status_code, code)
                with self.assertRaises(WhatsAppAPIError) as caught:
                    send_whatsapp_template(self._delivery(dedupe_key=f"{status_code}{code}"))
                self.assertEqual(caught.exception.retryable, retryable)

    @patch("core.services.whatsapp.requests.post", return_value=_refused(400, 132001))
    def test_a_permanent_error_fails_the_delivery_at_once(self, post):
        delivery = self._delivery()
        self.assertFalse(send_whatsapp_delivery_task(str(delivery.pk)))
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, WhatsAppDelivery.Status.FAILED)
        self.assertEqual(post.call_count, 1)

    @patch("core.tasks.send_whatsapp_session_message_task.apply_async")
    def test_periodic_dispatch_requeues_a_stranded_reply(self, apply_async):
        message = self._reply(queued_minutes_ago=10)
        dispatch_queued_whatsapp_deliveries()
        self.assertEqual(apply_async.call_args.kwargs["args"], [str(message.pk)])

    @patch("core.tasks.send_whatsapp_session_message_task.apply_async")
    def test_periodic_dispatch_leaves_a_fresh_reply_alone(self, apply_async):
        self._reply()
        dispatch_queued_whatsapp_deliveries()
        apply_async.assert_not_called()

    @patch("core.tasks.send_whatsapp_session_message_task.apply_async")
    def test_periodic_dispatch_fails_a_reply_after_the_window(self, apply_async):
        message = self._reply(inbound_hours_ago=25, queued_minutes_ago=10)
        dispatch_queued_whatsapp_deliveries()
        message.refresh_from_db()
        self.assertEqual(message.delivery_status, WhatsAppMessage.DeliveryStatus.FAILED)
        self.assertIn("window closed", message.last_error)
        apply_async.assert_not_called()

    def test_a_reply_being_sent_is_not_sent_twice(self):
        message = self._reply()

        def send_again(*_args, **_kwargs):
            self.assertFalse(send_whatsapp_session_message_task(str(message.pk)))
            return _accepted()

        with patch(
            "core.services.whatsapp.requests.post", side_effect=send_again
        ) as post:
            self.assertTrue(send_whatsapp_session_message_task(str(message.pk)))
        self.assertEqual(post.call_count, 1)

    @patch("core.services.whatsapp.requests.post", return_value=_accepted())
    def test_a_reaction_is_recorded_without_a_reply(self, _post):
        reaction = _webhook(
            _inbound(type="reaction", reaction={"emoji": "\U0001f44d"}, wamid="wamid.r")
        )
        self.assertEqual(process_webhook_messages(reaction), 0)

        conversation = WhatsAppConversation.objects.create(
            phone_number=self.phone, is_resolved=True
        )
        self.assertEqual(process_webhook_messages(reaction), 1)
        self.assertEqual(process_webhook_messages(reaction), 0)

        conversation.refresh_from_db()
        self.assertFalse(conversation.needs_staff_reply)
        self.assertTrue(conversation.is_resolved)
        self.assertEqual(
            conversation.messages.get().direction, WhatsAppMessage.Direction.INBOUND
        )


@override_settings(**WHATSAPP_TEST_SETTINGS)
class WhatsAppAdminScreenTests(TestCase):
    def setUp(self):
        create_active_calendar()
        self.admin = User.objects.create_user(username="wa-admin", password="x")
        UserProfile.objects.update_or_create(
            user=self.admin, defaults={"role": StaffRole.ADMIN}
        )
        WhatsAppConfiguration.objects.update_or_create(
            pk=1, defaults={"enabled": True}
        )
        self.client.force_login(self.admin)

    def _save_welcome(self, text):
        return self.client.post(
            reverse("core:set_whatsapp_welcome"), {"welcome_message": text}
        )

    @patch("core.services.whatsapp.requests.post", return_value=_accepted())
    def test_admin_edits_the_welcome_message_parents_see(self, _post):
        self.assertEqual(self._save_welcome("Akwaaba to our school.").status_code, 302)
        self.assertContains(
            self.client.get(reverse("core:configuration")), "Akwaaba to our school."
        )
        log = ConfigurationAuditLog.objects.get(
            description="WhatsApp welcome message updated."
        )
        self.assertEqual(log.actor, self.admin)

        process_webhook_messages(_webhook(_inbound()))
        menu = WhatsAppMessage.objects.get(
            direction=WhatsAppMessage.Direction.OUTBOUND
        )
        self.assertTrue(menu.body.startswith("Akwaaba to our school."))

    def test_a_long_welcome_message_is_refused(self):
        self._save_welcome("x" * 601)
        self.assertEqual(WhatsAppConfiguration.objects.get(pk=1).welcome_message, "")

    def test_only_an_admin_may_change_the_welcome_message(self):
        teacher = User.objects.create_user(username="wa-teacher", password="x")
        UserProfile.objects.update_or_create(
            user=teacher, defaults={"role": StaffRole.TEACHER}
        )
        self.client.force_login(teacher)
        self._save_welcome("Changed")
        self.assertEqual(WhatsAppConfiguration.objects.get(pk=1).welcome_message, "")

    def test_group_messages_show_whatsapp_results(self):
        campaign = GroupSMSCampaign.objects.create(
            scope=GroupSMSCampaign.Scope.ALL_BOARDERS,
            message="School closes on Friday.",
            status=GroupSMSCampaign.Status.APPROVED,
            created_by=self.admin,
        )
        status = WhatsAppDelivery.Status
        for index, value in enumerate(
            (status.READ, status.DELIVERED, status.SENT, status.QUEUED, status.FAILED)
        ):
            WhatsAppDelivery.objects.create(
                campaign=campaign,
                event_type=WhatsAppDelivery.EventType.GROUP,
                phone_number=f"+23324000010{index}",
                template_name="school_notice",
                language_code="en_US",
                status=value,
                dedupe_key=f"results:{index}",
            )
        response = self.client.get(reverse("core:group_sms"))
        self.assertContains(response, "WhatsApp: 2 delivered, 1 sent, 1 waiting")
        self.assertContains(response, "1 failed on WhatsApp")

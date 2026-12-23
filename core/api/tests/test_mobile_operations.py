import json
from datetime import date
from unittest.mock import patch

from django.core.cache import cache
from django.http import HttpResponse
from django.test import TestCase, override_settings

from core.api.tests.factories import (
    auth,
    create_guardian,
    create_house,
    create_school,
    create_staff,
    create_student,
    login,
    token_from,
)
from core.models import (
    AcademicTerm,
    AuditEvent,
    ClassGroup,
    ConfigurationAuditLog,
    DataExportLog,
    GroupSMSCampaign,
    SMSConfiguration,
    StaffRole,
)


@override_settings(TENANCY_ENABLED=False)
class MobileOperationsApiTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.house = create_house("Unity House")
        guardian = create_guardian()
        class_group = ClassGroup.objects.create(name="1A1")
        create_student(
            "MOB-001",
            house=self.house,
            guardian=guardian,
            class_group=class_group,
        )
        self.admin = create_staff("admin", role=StaffRole.ADMIN)
        create_staff("second-admin", role=StaffRole.ADMIN)
        create_staff("domestic", role=StaffRole.DOMESTIC_HEAD)
        create_staff("senior", role=StaffRole.SENIOR_HOUSEMASTER, senior=True)
        create_staff("hm", role=StaffRole.HOUSEMASTER, house=self.house)
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": True})

    def _token(self, username):
        return token_from(login(self.client, username))

    def _get(self, username, path):
        return self.client.get(path, **auth(self._token(username)))

    def _post(self, username, path, payload):
        return self.client.post(
            path,
            data=json.dumps(payload),
            content_type="application/json",
            **auth(self._token(username)),
        )

    def test_housemaster_can_read_house_scoped_report_data(self):
        response = self._get("hm", "/api/v1/reports/?report=housing")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertGreaterEqual(response.json()["data"]["record_count"], 1)

    def test_housemaster_cannot_read_kpi_or_demographics_reports(self):
        kpi = self._get(
            "hm",
            "/api/v1/reports/boarding-kpi/?page_size=100",
        )
        self.assertEqual(kpi.status_code, 403, kpi.content)

        demographics = self._get(
            "hm",
            "/api/v1/reports/demographics/?page_size=100",
        )
        self.assertEqual(demographics.status_code, 403, demographics.content)

    def test_housemaster_report_api_rejects_staff_hygiene_and_allows_selected_categories(self):
        denied_hygiene = self._get("hm", "/api/v1/reports/?report=staff_activity")
        self.assertEqual(denied_hygiene.status_code, 403, denied_hygiene.content)

        denied_normalized = self._get("hm", "/api/v1/reports/?report=conduct_normalized")
        self.assertEqual(denied_normalized.status_code, 403, denied_normalized.content)

        allowed = self._get("hm", "/api/v1/reports/?report=discipline")
        self.assertEqual(allowed.status_code, 200, allowed.content)

    @patch("core.services.reports.get_sms_usage_summary")
    def test_sms_usage_report_reuses_filters_and_house_scope(self, get_report):
        term = AcademicTerm.objects.get(is_current=True)
        get_report.return_value = {
            "title": "SMS Delivery & Usage",
            "gauge": {"used": 3, "limit": 10, "percent": 30.0},
            "sections": [
                {"title": "Deliveries by event", "rows": [("Approved", 1)]},
                {"title": "Failure reasons", "rows": []},
            ],
            "record_count": 1,
        }

        hm_denied = self._get(
            "hm",
            f"/api/v1/reports/sms-usage/?date_from=2026-11-01"
            f"&date_to=2026-11-10&term={term.pk}&page_size=1",
        )
        self.assertEqual(hm_denied.status_code, 403, hm_denied.content)

        response = self._get(
            "admin",
            f"/api/v1/reports/sms-usage/?date_from=2026-11-01"
            f"&date_to=2026-11-10&term={term.pk}&page_size=1",
        )

        self.assertEqual(response.status_code, 200, response.content)
        get_report.assert_called_once_with(
            house_id=None,
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 10),
            term_id=term.pk,
            campus_id=None,
        )
        self.assertEqual(response.json()["data"]["gauge"]["used"], 3)
        self.assertEqual(response.json()["pagination"]["total"], 1)

    def test_report_data_paginates_rows_across_report_sections(self):
        first = self._get(
            "admin",
            "/api/v1/reports/?report=exeat_analytics&page=1&page_size=1",
        )
        self.assertEqual(first.status_code, 200, first.content)
        first_body = first.json()
        first_data = first_body["data"]
        first_row_count = len(first_data.get("rows") or []) + sum(
            len(section.get("rows") or [])
            for section in first_data.get("sections") or []
        )
        self.assertEqual(first_row_count, 1)
        self.assertTrue(first_body["pagination"]["has_next"])

        second = self._get(
            "admin",
            "/api/v1/reports/?report=exeat_analytics&page=2&page_size=1",
        )
        self.assertEqual(second.status_code, 200, second.content)
        second_data = second.json()["data"]
        second_row_count = len(second_data.get("rows") or []) + sum(
            len(section.get("rows") or [])
            for section in second_data.get("sections") or []
        )
        self.assertEqual(second_row_count, 1)

    def test_housemaster_cannot_read_privileged_audit_events(self):
        response = self._get("hm", "/api/v1/audit/events/")
        self.assertEqual(response.status_code, 403)

    def test_scoped_report_export_is_csv_and_writes_export_audit_records(self):
        response = self._get(
            "hm",
            "/api/v1/reports/export/?report=housing&format=csv",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("attachment;", response["Content-Disposition"])
        export = DataExportLog.objects.get()
        self.assertEqual(export.actor.get_username(), "hm")
        self.assertEqual(export.file_format, "csv")
        event = AuditEvent.objects.get(action=AuditEvent.Action.EXPORT)
        self.assertIn("csv", event.summary)

    def test_boarding_kpi_export_remains_available_to_admins_only(self):
        denied = self._get(
            "hm",
            "/api/v1/reports/boarding-kpi/export/?format=csv",
        )
        self.assertEqual(denied.status_code, 403, denied.content)

        response = self._get(
            "admin",
            "/api/v1/reports/boarding-kpi/export/?format=csv",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        export = DataExportLog.objects.get()
        self.assertEqual(export.actor.get_username(), "admin")
        event = AuditEvent.objects.get(action=AuditEvent.Action.EXPORT)
        self.assertIn("Boarding Termly KPI Pack", event.summary)

    @patch("core.services.report_export.export_report_response")
    @patch("core.services.reports.get_boarding_kpi_pack")
    def test_housemaster_kpi_export_is_denied_before_report_generation(
        self,
        get_report,
        export_response,
    ):
        response = self._get(
            "hm",
            "/api/v1/reports/boarding-kpi/export/?date_from=2026-11-01&format=xlsx",
        )

        self.assertEqual(response.status_code, 403, response.content)
        get_report.assert_not_called()
        export_response.assert_not_called()

    def test_admin_audit_feed_is_paginated_and_excludes_private_metadata(self):
        AuditEvent.record(
            actor=self.admin,
            action=AuditEvent.Action.ADMIN_EDIT,
            summary="Updated a student allocation.",
            target_type="Student",
            target_id="student-1",
            metadata={"private": "must not be exposed"},
        )
        response = self._get("admin", "/api/v1/audit/events/?page_size=1")
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["pagination"]["total"], 1)
        self.assertEqual(body["data"][0]["summary"], "Updated a student allocation.")
        self.assertNotIn("metadata", body["data"][0])

    def test_configuration_audit_report_is_admin_only_and_date_filtered(self):
        event = ConfigurationAuditLog.objects.create(
            actor=self.admin,
            event=ConfigurationAuditLog.Event.SCHOOL_IDENTITY_CHANGED,
            description="Updated the school contact details.",
        )
        older_event = ConfigurationAuditLog.objects.create(
            actor=self.admin,
            event=ConfigurationAuditLog.Event.SCHOOL_IDENTITY_CHANGED,
            description="Older configuration change.",
        )
        ConfigurationAuditLog.objects.filter(pk=older_event.pk).update(
            created_at="2000-01-01T00:00:00Z"
        )
        report_date = event.created_at.date().isoformat()
        expected_count = ConfigurationAuditLog.objects.filter(
            created_at__date=event.created_at.date()
        ).count()
        expected_type_count = (
            ConfigurationAuditLog.objects.filter(
                created_at__date=event.created_at.date()
            )
            .values("event")
            .distinct()
            .count()
        )

        response = self._get(
            "admin",
            f"/api/v1/reports/config-audit/?date_from={report_date}"
            f"&date_to={report_date}&page_size=1",
        )

        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertEqual(data["title"], "Configuration Audit Trail")
        self.assertEqual(len(data["rows"]), 1)
        self.assertIn(
            "Updated the school contact details.",
            [row[3] for row in data["rows"]],
        )
        self.assertNotIn(
            "Older configuration change.", [row[3] for row in data["rows"]]
        )
        self.assertEqual(
            response.json()["pagination"]["total"],
            expected_count + expected_type_count,
        )

        forbidden = self._get("hm", "/api/v1/reports/config-audit/")
        self.assertEqual(forbidden.status_code, 403)
        invalid = self._get(
            "admin",
            "/api/v1/reports/config-audit/?term=unsupported",
        )
        self.assertEqual(invalid.status_code, 400)

    def test_sms_campaign_requires_admin_and_a_second_admin_decision(self):
        forbidden = self._post(
            "hm",
            "/api/v1/sms/campaigns/",
            {
                "scope": GroupSMSCampaign.Scope.ALL_BOARDERS,
                "message": "Boarding reminder",
            },
        )
        self.assertEqual(forbidden.status_code, 403)
        senior_forbidden = self._post(
            "senior",
            "/api/v1/sms/campaigns/",
            {
                "scope": GroupSMSCampaign.Scope.ALL_BOARDERS,
                "message": "Boarding reminder",
            },
        )
        self.assertEqual(senior_forbidden.status_code, 403)

        created = self._post(
            "admin",
            "/api/v1/sms/campaigns/",
            {
                "scope": GroupSMSCampaign.Scope.ALL_BOARDERS,
                "message": "Boarding reminder",
            },
        )
        self.assertEqual(created.status_code, 201, created.content)
        campaign = created.json()["data"]
        self.assertEqual(campaign["recipient_count"], 1)
        self.assertEqual(campaign["status"], GroupSMSCampaign.Status.PENDING)
        created_event = AuditEvent.objects.get(
            target_type="GroupSMSCampaign",
            target_id=campaign["id"],
            after__status=GroupSMSCampaign.Status.PENDING,
        )
        self.assertEqual(created_event.actor, self.admin)
        self.assertNotIn("message", created_event.after)

        same_admin = self._post(
            "admin",
            f"/api/v1/sms/campaigns/{campaign['id']}/decision/",
            {"approve": False, "decision_note": "Needs review"},
        )
        self.assertEqual(same_admin.status_code, 400)
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})

        rejected = self._post(
            "second-admin",
            f"/api/v1/sms/campaigns/{campaign['id']}/decision/",
            {"approve": False, "decision_note": "Do not send this notice"},
        )
        self.assertEqual(rejected.status_code, 200, rejected.content)
        self.assertEqual(
            rejected.json()["data"]["status"], GroupSMSCampaign.Status.REJECTED
        )
        decision_event = AuditEvent.objects.get(
            target_type="GroupSMSCampaign",
            target_id=campaign["id"],
            after__status=GroupSMSCampaign.Status.REJECTED,
        )
        self.assertEqual(decision_event.actor.get_username(), "second-admin")

    def test_form_campaign_preview_and_creation_use_form_and_house_scopes(self):
        payload = {
            "scope": GroupSMSCampaign.Scope.FORM,
            "form": "1",
            "message": "Form notice",
        }
        preview = self._post("admin", "/api/v1/sms/campaigns/preview/", payload)
        self.assertEqual(preview.status_code, 200, preview.content)
        preview_data = preview.json()["data"]
        self.assertEqual(preview_data["estimated_recipients"], 1)
        self.assertEqual(preview_data["withheld_opt_outs"], 0)
        self.assertEqual(preview_data["unreachable_students"], 0)
        self.assertNotIn("phone_number", preview_data)
        self.assertFalse(GroupSMSCampaign.objects.exists())

        created = self._post("admin", "/api/v1/sms/campaigns/", payload)
        self.assertEqual(created.status_code, 201, created.content)
        campaign = GroupSMSCampaign.objects.get(pk=created.json()["data"]["id"])
        self.assertEqual(campaign.scope, GroupSMSCampaign.Scope.FORM)
        self.assertEqual(campaign.form, "1")
        self.assertIsNone(campaign.house)

        approved = self._post(
            "second-admin",
            f"/api/v1/sms/campaigns/{campaign.pk}/decision/",
            {"approve": True, "decision_note": "Form verified"},
        )
        self.assertEqual(approved.status_code, 200, approved.content)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, GroupSMSCampaign.Status.APPROVED)

        in_house = self._post(
            "admin",
            "/api/v1/sms/campaigns/",
            {
                "scope": GroupSMSCampaign.Scope.FORM_IN_HOUSE,
                "form": "1",
                "house_id": str(self.house.pk),
                "message": "House form notice",
            },
        )
        self.assertEqual(in_house.status_code, 201, in_house.content)
        in_house_campaign = GroupSMSCampaign.objects.get(
            pk=in_house.json()["data"]["id"]
        )
        self.assertEqual(in_house_campaign.form, "1")
        self.assertEqual(in_house_campaign.house, self.house)

    def test_paused_sms_blocks_campaign_preview_and_creation(self):
        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        payload = {
            "scope": GroupSMSCampaign.Scope.ALL_BOARDERS,
            "message": "Boarding reminder",
        }

        preview = self._post("admin", "/api/v1/sms/campaigns/preview/", payload)
        created = self._post("admin", "/api/v1/sms/campaigns/", payload)
        senior_denied = self._get("senior", "/api/v1/sms/campaigns/")
        listing = self._get("domestic", "/api/v1/sms/campaigns/")

        self.assertEqual(preview.status_code, 409)
        self.assertEqual(preview.json()["error"]["code"], "sms_dispatch_disabled")
        self.assertEqual(created.status_code, 409)
        self.assertEqual(senior_denied.status_code, 403)
        self.assertEqual(listing.status_code, 200, listing.content)
        self.assertFalse(listing.json()["data"]["sms_enabled"])
        self.assertFalse(GroupSMSCampaign.objects.exists())

    def test_emergency_broadcast_requires_reason_and_second_person_review(self):
        payload = {
            "scope": GroupSMSCampaign.Scope.ALL_BOARDERS,
            "message": "Urgent safety notice",
            "reason": "A safety incident requires immediate contact.",
        }
        senior_denied = self._post("senior", "/api/v1/sms/campaigns/emergency/", payload)
        self.assertEqual(senior_denied.status_code, 403)

        sent = self._post("domestic", "/api/v1/sms/campaigns/emergency/", payload)
        self.assertEqual(sent.status_code, 201, sent.content)
        campaign = sent.json()["data"]
        self.assertEqual(campaign["status"], GroupSMSCampaign.Status.EMERGENCY_SENT)
        self.assertEqual(campaign["emergency_reason"], payload["reason"])
        self.assertEqual(campaign["recipient_count"], 1)

        no_reason = self._post(
            "admin",
            "/api/v1/sms/campaigns/emergency/",
            {**payload, "reason": ""},
        )
        self.assertEqual(no_reason.status_code, 400)

        SMSConfiguration.objects.update_or_create(pk=1, defaults={"enabled": False})
        self_review = self._post(
            "domestic",
            f"/api/v1/sms/campaigns/{campaign['id']}/emergency-review/",
            {"outcome": GroupSMSCampaign.ReviewOutcome.UPHELD},
        )
        self.assertEqual(self_review.status_code, 400)

        reviewed = self._post(
            "admin",
            f"/api/v1/sms/campaigns/{campaign['id']}/emergency-review/",
            {"outcome": GroupSMSCampaign.ReviewOutcome.UPHELD},
        )
        self.assertEqual(reviewed.status_code, 200, reviewed.content)
        self.assertEqual(
            reviewed.json()["data"]["review_outcome"],
            GroupSMSCampaign.ReviewOutcome.UPHELD,
        )
        self.assertEqual(reviewed.json()["data"]["reviewed_by"], "admin")

    def test_classgroup_entity_api_and_staff_role_transition_cleanup(self):
        from core.models import HouseMaster, Programme

        prog = Programme.objects.create(name="Visual Arts", code="VA")
        created = self._post(
            "admin",
            "/api/v1/configuration/entities/classgroup/",
            {"form_level": "2", "programme": str(prog.pk), "division": 3},
        )
        self.assertEqual(created.status_code, 201, created.content)
        cg_id = created.json()["data"]["id"]
        self.assertEqual(created.json()["data"]["name"], "2VA3")

        patched = self.client.patch(
            f"/api/v1/configuration/entities/classgroup/{cg_id}/",
            data=json.dumps({"division": 4}),
            content_type="application/json",
            **auth(self._token("admin")),
        )
        self.assertEqual(patched.status_code, 200, patched.content)
        self.assertEqual(patched.json()["data"]["name"], "2VA4")

        # Reassigning a Housemaster -> DOMESTIC_HEAD via API removes stale HouseMaster record
        hm_user = HouseMaster.objects.get(house=self.house).user
        hm_user.is_staff = True
        hm_user.save(update_fields=["is_staff"])
        reassigned = self.client.patch(
            f"/api/v1/configuration/staff/{hm_user.pk}/",
            data=json.dumps(
                {
                    "first_name": "Unity",
                    "last_name": "Master",
                    "role": StaffRole.DOMESTIC_HEAD,
                }
            ),
            content_type="application/json",
            **auth(self._token("admin")),
        )
        self.assertEqual(reassigned.status_code, 200, reassigned.content)
        self.assertFalse(HouseMaster.objects.filter(user=hm_user).exists())
        self.assertIsNone(reassigned.json()["data"]["house_id"])

    def test_form_master_can_create_and_list_own_exeats_via_api(self):
        from datetime import timedelta
        from django.utils import timezone
        from core.models import Exeat, ExeatCategory, Student

        fm_user = create_staff("fm_mobile", role=StaffRole.FORM_MASTER)
        student = Student.objects.get(admission_no="MOB-001")
        category = ExeatCategory.objects.filter(is_active=True).first()
        other_exeat = Exeat.objects.create(
            student=student,
            category=category,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Other staff request",
            destination="Town",
            expected_departure=timezone.now() + timedelta(hours=1),
            expected_return=timezone.now() + timedelta(hours=5),
            created_by=self.admin,
        )
        own_exeat = Exeat.objects.create(
            student=student,
            category=category,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Form master request",
            destination="Clinic",
            expected_departure=timezone.now() + timedelta(hours=2),
            expected_return=timezone.now() + timedelta(hours=6),
            created_by=fm_user,
        )

        list_resp = self._get("fm_mobile", "/api/v1/exeats/")
        self.assertEqual(list_resp.status_code, 200, list_resp.content)
        ids = [row["id"] for row in list_resp.json()["data"]]
        self.assertEqual(ids, [str(own_exeat.pk)])
        self.assertNotIn(str(other_exeat.pk), ids)

        detail_own = self._get("fm_mobile", f"/api/v1/exeats/{own_exeat.pk}/")
        self.assertEqual(detail_own.status_code, 200, detail_own.content)
        detail_other = self._get("fm_mobile", f"/api/v1/exeats/{other_exeat.pk}/")
        self.assertEqual(detail_other.status_code, 404)

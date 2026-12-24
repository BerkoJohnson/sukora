import hashlib
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django_pgschemas.schema import activate_public

from platform_console.forms.onboarding import build_onboarding_structure_formsets
from tenancy.models import (
    OnboardingSession,
    OnboardingStatus,
    PlatformJob,
    PlatformJobStatus,
)


class PlatformRequestMarkerMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.is_platform_console = True
        return self.get_response(request)


@override_settings(
    ALLOWED_HOSTS=["platform.example.test"],
    PLATFORM_ADMIN_DOMAIN="platform.example.test",
    ROOT_URLCONF="schoolsystem.urls_platform",
    TENANCY_ENABLED=True,
    AUTHENTICATION_BACKENDS=["django.contrib.auth.backends.ModelBackend"],
    MIDDLEWARE=[
        "django.middleware.security.SecurityMiddleware",
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.middleware.common.CommonMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        "django.contrib.messages.middleware.MessageMiddleware",
        "platform_console.tests.test_onboarding_wizard.PlatformRequestMarkerMiddleware",
    ],
)
class PlatformOnboardingWizardTests(TestCase):
    def setUp(self):
        activate_public()
        operator = get_user_model().objects.create_user(
            username="onboarding-owner",
            password="a-strong-test-password",
        )
        operator.groups.add(Group.objects.create(name="platform_owner"))
        self.client.force_login(operator)

    def test_pipeline_and_new_wizard_render(self):
        pipeline = self.client.get(
            "/onboarding/",
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(pipeline.status_code, 200)
        self.assertContains(pipeline, "Schools being added to Eden.")

        wizard = self.client.get(
            "/onboarding/new/",
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(wizard.status_code, 200)
        self.assertContains(wizard, "Step 1 of 10")
        self.assertFalse(OnboardingSession.objects.exists())

    def test_pipeline_shows_completed_steps_and_the_next_step(self):
        OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=6,
            completed_step=5,
            status=OnboardingStatus.IN_PROGRESS,
            step_data={"school_name": "North Senior High"},
        )

        response = self.client.get(
            "/onboarding/",
            HTTP_HOST="platform.example.test",
        )

        self.assertContains(response, "5 of 10 steps complete")
        self.assertContains(response, "Next: step 6")

    def test_wizard_does_not_allow_skipping_to_a_future_step(self):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=6,
            completed_step=5,
            status=OnboardingStatus.IN_PROGRESS,
        )

        response = self.client.get(
            f"/onboarding/{session.pk}/?step=10",
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Step 6 of 10")
        self.assertContains(response, "First school administrator")

    def test_non_owner_can_read_existing_wizard_but_cannot_create_or_edit(self):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=1,
        )
        operator = get_user_model().objects.create_user(
            username="support-read-only",
            password="a-strong-test-password",
        )
        operator.groups.add(Group.objects.create(name="platform_support"))
        self.client.force_login(operator)

        response = self.client.get(
            f"/onboarding/{session.pk}/",
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 200)

        response = self.client.get(
            "/onboarding/new/",
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(OnboardingSession.objects.count(), 1)

        response = self.client.post(
            f"/onboarding/{session.pk}/",
            {"step": "1", "school_name": "Changed School"},
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 403)
        session.refresh_from_db()
        self.assertEqual(session.step_data, {})

    @patch("tenancy.services.jobs.create_platform_job")
    def test_provisioning_cannot_be_queued_before_step_four(
        self,
        create_job,
    ):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=5,
            step_data={
                "school_name": "North Senior High",
                "schema_name": "north_senior_high",
                "domain": "north.example.test",
            },
        )

        response = self.client.post(
            reverse(
                "platform_console:onboarding_start_provision",
                args=[session.pk],
            ),
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(response.status_code, 302)
        create_job.assert_not_called()
        session.refresh_from_db()
        self.assertIsNone(session.job_id)
        self.assertEqual(session.completed_step, 0)

    def test_post_cannot_skip_a_future_step(self):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=6,
            completed_step=5,
            status=OnboardingStatus.IN_PROGRESS,
        )

        response = self.client.post(
            f"/onboarding/{session.pk}/",
            {"step": "10", "activate_after_ready": "on"},
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(response.status_code, 302)
        self.assertRedirects(
            response,
            f"/onboarding/{session.pk}/",
            fetch_redirect_response=False,
        )
        resumed = self.client.get(
            f"/onboarding/{session.pk}/",
            HTTP_HOST="platform.example.test",
        )
        self.assertContains(resumed, "Complete the current step before moving ahead.")
        session.refresh_from_db()
        self.assertEqual(session.current_step, 6)
        self.assertEqual(session.completed_step, 5)
        self.assertEqual(session.status, OnboardingStatus.IN_PROGRESS)
        self.assertEqual(session.step_data, {})

    def test_identity_step_persists_draft_values(self):
        session = OnboardingSession.objects.create(operator="onboarding-owner")
        response = self.client.post(
            f"/onboarding/{session.pk}/",
            {
                "step": "1",
                "school_name": "North Senior High",
                "schema_name": "north_senior_high",
                "domain": "north.example.test",
                "enabled_levels": ["SHS"],
                "residency_mode": "mixed",
                "confirmed": "1",
            },
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 302)
        session.refresh_from_db()
        self.assertEqual(session.step_data["school_name"], "North Senior High")
        self.assertEqual(session.step_data["schema_name"], "north_senior_high")
        self.assertEqual(session.step_data["enabled_levels"], ["SHS"])
        self.assertEqual(session.current_step, 2)

    def test_features_step_defaults_all_modules_and_allows_monthly_day_school_opt_out(self):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=4,
            completed_step=3,
            status=OnboardingStatus.IN_PROGRESS,
            step_data={
                "school_name": "Sunyani Day Senior High",
                "schema_name": "sunyani_day_shs",
                "domain": "sunyani.example.test",
                "plan_tier": "starter",
                "billing_cycle": "monthly",
                "currency": "GHS",
            },
        )

        get_response = self.client.get(
            f"/onboarding/{session.pk}/",
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(get_response.status_code, 200)
        self.assertContains(get_response, "All of these are in every plan.")

        selected_without_boarding = [
            "student_identity",
            "movement_safety",
            "student_welfare",
            "guardian_communication",
            "insights_reporting",
        ]
        post_response = self.client.post(
            f"/onboarding/{session.pk}/",
            {
                "step": "4",
                "addon_features": selected_without_boarding,
                "max_students": "500",
                "extra_student_blocks": "0",
            },
            HTTP_HOST="platform.example.test",
        )

        self.assertRedirects(
            post_response,
            f"/onboarding/{session.pk}/",
            fetch_redirect_response=False,
        )
        session.refresh_from_db()
        self.assertEqual(session.completed_step, 4)
        self.assertEqual(session.current_step, 5)
        self.assertEqual(session.step_data["addon_features"], selected_without_boarding)

    @patch("platform_console.views.onboarding.apply_onboarding_step")
    def test_admin_step_saves_after_provisioning_without_completing_session(
        self,
        apply_step,
    ):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=6,
            completed_step=5,
            status=OnboardingStatus.IN_PROGRESS,
        )

        response = self.client.post(
            f"/onboarding/{session.pk}/",
            {
                "step": "6",
                "username": "north-admin",
                "email": "north-admin@example.test",
                "create_admin": "on",
            },
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(response.status_code, 302)
        session.refresh_from_db()
        self.assertEqual(session.status, OnboardingStatus.IN_PROGRESS)
        self.assertEqual(session.current_step, 7)
        self.assertEqual(session.completed_step, 6)
        self.assertEqual(session.step_data["username"], "north-admin")
        apply_step.assert_called_once()

    @patch("platform_console.views.onboarding.apply_onboarding_step")
    def test_admin_step_requires_an_email_for_the_sign_in_link(self, apply_step):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=6,
            completed_step=5,
            status=OnboardingStatus.IN_PROGRESS,
        )

        response = self.client.post(
            f"/onboarding/{session.pk}/",
            {"step": "6", "username": "north-admin", "create_admin": "on"},
            HTTP_HOST="platform.example.test",
        )

        self.assertContains(response, "Enter an email address")
        apply_step.assert_not_called()

    def _session_with_job(self, status):
        job = PlatformJob.objects.create(
            kind="onboarding.provision", status=status, log=f"Job is {status}."
        )
        return OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=6 if status == PlatformJobStatus.SUCCEEDED else 5,
            completed_step=5 if status == PlatformJobStatus.SUCCEEDED else 4,
            status=OnboardingStatus.PROVISIONING,
            job=job,
        )

    def _provisioning_page(self, session):
        return self.client.get(
            f"/onboarding/{session.pk}/?step=5",
            HTTP_HOST="platform.example.test",
        )

    def test_wizard_shows_progress_while_a_job_is_waiting_or_running(self):
        for status, text in (
            (PlatformJobStatus.QUEUED, "Waiting to start."),
            (PlatformJobStatus.RUNNING, "Creating the school."),
        ):
            with self.subTest(status=status):
                session = self._session_with_job(status)
                page = self._provisioning_page(session)
                self.assertContains(page, text)
                self.assertContains(page, 'hx-trigger="every 3s"')
                self.assertNotContains(page, ">Create school</button>")

                # Each refresh must keep polling until the job finishes.
                refresh = self.client.get(
                    reverse(
                        "platform_console:onboarding_job_progress",
                        args=[session.pk],
                    ),
                    HTTP_HOST="platform.example.test",
                )
                self.assertContains(refresh, '<section id="job-progress"')
                self.assertContains(refresh, 'hx-trigger="every 3s"')

    def test_finished_job_links_to_the_administrator_step(self):
        session = self._session_with_job(PlatformJobStatus.SUCCEEDED)

        page = self._provisioning_page(session)

        self.assertContains(page, f'href="/onboarding/{session.pk}/?step=6"')
        self.assertNotContains(page, 'hx-trigger="every 3s"')
        self.assertNotContains(page, 'name="step" value="6"')

    def test_failed_or_interrupted_job_can_be_queued_again(self):
        failed = self._session_with_job(PlatformJobStatus.FAILED)
        interrupted = self._session_with_job(PlatformJobStatus.RUNNING)
        PlatformJob.objects.filter(pk=interrupted.job_id).update(
            updated_at=timezone.now() - timedelta(hours=1)
        )

        for session in (failed, interrupted):
            with self.subTest(session=session.pk):
                page = self._provisioning_page(session)
                self.assertContains(page, "Try again</button>")
                self.assertNotContains(page, 'hx-trigger="every 3s"')

    @patch("platform_console.views.onboarding.apply_onboarding_step")
    def test_readiness_step_marks_session_completed(self, apply_step):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=10,
            completed_step=9,
            status=OnboardingStatus.IN_PROGRESS,
        )

        response = self.client.post(
            f"/onboarding/{session.pk}/",
            {"step": "10"},
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(response.status_code, 302)
        session.refresh_from_db()
        self.assertEqual(session.status, OnboardingStatus.COMPLETED)
        self.assertEqual(session.current_step, 10)
        self.assertEqual(session.completed_step, 10)
        apply_step.assert_called_once()

    @patch(
        "platform_console.views.onboarding.apply_onboarding_step",
        side_effect=ValidationError("Readiness requirements are not met."),
    )
    def test_readiness_failure_keeps_session_open(self, _apply_step):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=10,
            completed_step=9,
            status=OnboardingStatus.IN_PROGRESS,
        )

        response = self.client.post(
            f"/onboarding/{session.pk}/",
            {"step": "10"},
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Readiness requirements are not met.")
        session.refresh_from_db()
        self.assertEqual(session.status, OnboardingStatus.IN_PROGRESS)
        self.assertEqual(session.current_step, 10)
        self.assertEqual(session.completed_step, 9)

    def test_structure_step_accepts_multiple_named_records(self):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=8,
            completed_step=7,
            status=OnboardingStatus.IN_PROGRESS,
        )
        data = self._structure_management_forms()
        data.update(
            {
                "step": "8",
                "create_houses": "on",
                "houses-0-name": "North House",
                "houses-0-display_order": "1",
                "houses-0-motto": "Together",
            }
        )

        with patch(
            "platform_console.views.onboarding.apply_onboarding_step"
        ) as apply_step:
            response = self.client.post(
                f"/onboarding/{session.pk}/",
                data,
                HTTP_HOST="platform.example.test",
            )

        self.assertEqual(response.status_code, 302, self._step_errors(response))
        structure = apply_step.call_args.kwargs["values"]["structure"]
        self.assertEqual(
            structure["houses"],
            [
                {
                    "name": "North House",
                    "display_order": 1,
                    "motto": "Together",
                }
            ],
        )
        self.assertEqual(structure["dormitories"], [])
        session.refresh_from_db()
        self.assertEqual(session.completed_step, 8)

    def _post_structure(self, values):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=8,
            completed_step=7,
            status=OnboardingStatus.IN_PROGRESS,
        )
        with patch(
            "platform_console.views.onboarding.apply_onboarding_step"
        ) as apply_step:
            response = self.client.post(
                f"/onboarding/{session.pk}/",
                {**self._structure_management_forms(), "step": "8", **values},
                HTTP_HOST="platform.example.test",
            )
        session.refresh_from_db()
        return response, session, apply_step

    def test_structure_step_can_be_skipped_from_the_browser(self):
        response, session, apply_step = self._post_structure(
            {"skip_structure": "on"}
        )

        self.assertEqual(response.status_code, 302, self._step_errors(response))
        self.assertEqual(session.current_step, 9)
        structure = apply_step.call_args.kwargs["values"]["structure"]
        self.assertFalse(any(structure.values()), structure)

    def test_rows_hidden_without_a_parent_do_not_block_the_step(self):
        # A name typed before its house was removed stays in the hidden section.
        response, session, apply_step = self._post_structure(
            {
                "skip_structure": "on",
                "dormitories-0-gender": "F",
                "dormitories-0-name": "Left behind",
            }
        )

        self.assertEqual(response.status_code, 302, self._step_errors(response))
        structure = apply_step.call_args.kwargs["values"]["structure"]
        self.assertEqual(structure["dormitories"], [])

    def test_incomplete_visible_row_is_still_rejected(self):
        response, session, apply_step = self._post_structure(
            {
                "create_houses": "on",
                "houses-0-name": "North House",
                "create_dormitories": "on",
                "dormitories-0-name": "Block A",
            }
        )

        self.assertContains(response, "This field is required.")
        self.assertEqual(session.current_step, 8)
        apply_step.assert_not_called()

    def test_row_naming_an_unknown_parent_is_still_rejected(self):
        response, session, apply_step = self._post_structure(
            {
                "create_dormitories": "on",
                "dormitories-0-house_name": "",
                "dormitories-0-name": "",
                "create_class_groups": "on",
                "class_groups-0-programme_name": "Unknown programme",
                "class_groups-0-divisions": "1",
            }
        )

        self.assertContains(response, "Select a valid choice.")
        self.assertEqual(session.current_step, 8)
        apply_step.assert_not_called()

    def test_structure_add_buttons_only_add_rows_in_the_browser(self):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=8,
            completed_step=7,
            status=OnboardingStatus.IN_PROGRESS,
        )

        response = self.client.get(
            f"/onboarding/{session.pk}/",
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        for key in ("houses", "dormitories", "rooms", "programmes", "class_groups"):
            self.assertRegex(
                html,
                rf'<button type="button"[^>]*data-add-entry="{key}"',
            )
        self.assertNotRegex(html, r'name="add_[a-z_]+"')

    def test_saved_house_rows_have_no_discard_control(self):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=8,
            completed_step=7,
            status=OnboardingStatus.IN_PROGRESS,
            step_data={
                "structure": {
                    "houses": [
                        {"name": "Saved House"},
                        {"name": "Draft House"},
                    ]
                }
            },
        )
        structure_choices = {
            "house_choices": [("Saved House", "Saved House")],
            "dormitory_choices": [],
            "programme_choices": [],
            "class_programme_choices": [],
            "house_names": ["Saved House"],
            "dormitories": [],
            "programmes": [],
            "persisted_house_names": ["Saved House"],
            "houses_available": True,
            "dormitories_available": False,
            "programmes_available": False,
        }

        with patch(
            "platform_console.views.onboarding._onboarding_structure_choices",
            return_value=structure_choices,
        ):
            response = self.client.get(
                f"/onboarding/{session.pk}/",
                HTTP_HOST="platform.example.test",
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.content.decode().count('aria-label="Discard unsaved house"'),
            3,
        )
        self.assertContains(response, "Saved House")
        self.assertContains(response, "Draft House")
        self.assertContains(response, "<svg", html=False)
        self.assertContains(response, "ml-auto flex h-11 w-11", html=False)

    def test_structure_rows_can_be_removed(self):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=8,
            completed_step=7,
            status=OnboardingStatus.IN_PROGRESS,
        )
        data = self._structure_management_forms()
        data.update(
            {
                "step": "8",
                "create_houses": "on",
                "houses-TOTAL_FORMS": "2",
                "houses-0-name": "Remove House",
                "houses-0-DELETE": "on",
                "houses-1-name": "Keep House",
            }
        )

        with patch(
            "platform_console.views.onboarding.apply_onboarding_step"
        ) as apply_step:
            response = self.client.post(
                f"/onboarding/{session.pk}/",
                data,
                HTTP_HOST="platform.example.test",
            )

        self.assertEqual(response.status_code, 302, self._step_errors(response))
        structure = apply_step.call_args.kwargs["values"]["structure"]
        self.assertEqual(
            [entry["name"] for entry in structure["houses"]],
            ["Keep House"],
        )

    def test_structure_formsets_reject_duplicate_natural_keys(self):
        cases = (
            (
                "houses",
                [{"name": "North House"}, {"name": " north house "}],
                "name",
            ),
            (
                "dormitories",
                [
                    {"house_name": "North", "name": "Block", "gender": "M"},
                    {"house_name": "North", "name": " block ", "gender": "M"},
                ],
                "name",
            ),
            (
                "rooms",
                [
                    {
                        "house_name": "North",
                        "dormitory_name": "Block",
                        "dormitory_gender": "M",
                        "name": "Room 1",
                        "capacity": "2",
                    },
                    {
                        "house_name": "North",
                        "dormitory_name": "Block",
                        "dormitory_gender": "M",
                        "name": " room 1 ",
                        "capacity": "2",
                    },
                ],
                "name",
            ),
            (
                "programmes",
                [
                    {"name": "General Arts", "code": "GA"},
                    {"name": "General Arts", "code": "ARTS"},
                ],
                "name",
            ),
            (
                "programmes",
                [
                    {"name": "General Arts", "code": "GA"},
                    {"name": "Business", "code": "ga"},
                ],
                "code",
            ),
            (
                "class_groups",
                [
                    {
                        "form_level": "1",
                        "programme_name": "General Arts",
                        "divisions": "1",
                    },
                    {
                        "form_level": "1",
                        "programme_name": "General Arts",
                        "divisions": "2",
                    },
                ],
                "programme_name",
            ),
        )
        for key, entries, duplicate_field in cases:
            with self.subTest(key=key, duplicate_field=duplicate_field):
                formset = build_onboarding_structure_formsets(
                    data=self._structure_formset_data(key, entries),
                    house_choices=(("North", "North"), ("South", "South")),
                    dormitory_choices=(
                        ("Block", "Block"),
                        ("Other Block", "Other Block"),
                    ),
                    programme_choices=(
                        ("General Arts", "General Arts"),
                        ("Business", "Business"),
                    ),
                    class_programme_choices=(
                        ("General Arts", "General Arts"),
                        ("Business", "Business"),
                    ),
                )[key]

                self.assertFalse(formset.is_valid())
                for form in formset.forms:
                    self.assertIn(duplicate_field, form.errors)

    def test_same_dormitory_and_room_names_are_allowed_under_distinct_parents(self):
        data = self._structure_formset_data(
            "dormitories",
            [
                {"house_name": "North", "name": "Block", "gender": "M"},
                {"house_name": "South", "name": "Block", "gender": "M"},
            ],
        )
        dormitory_formset = build_onboarding_structure_formsets(
            data=data,
            house_choices=(("North", "North"), ("South", "South")),
        )["dormitories"]
        self.assertTrue(dormitory_formset.is_valid(), dormitory_formset.errors)

        data = self._structure_formset_data(
            "rooms",
            [
                {
                    "house_name": "North",
                    "dormitory_name": "Block",
                    "dormitory_gender": "M",
                    "name": "Room 1",
                    "capacity": "2",
                },
                {
                    "house_name": "North",
                    "dormitory_name": "Other Block",
                    "dormitory_gender": "M",
                    "name": "Room 1",
                    "capacity": "2",
                },
            ],
        )
        room_formset = build_onboarding_structure_formsets(
            data=data,
            house_choices=(("North", "North"),),
            dormitory_choices=(
                ("Block", "Block"),
                ("Other Block", "Other Block"),
            ),
        )["rooms"]
        self.assertTrue(room_formset.is_valid(), room_formset.errors)

    def test_structure_post_blocks_duplicate_house_names_before_saving(self):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=8,
            completed_step=7,
            status=OnboardingStatus.IN_PROGRESS,
        )
        data = self._structure_management_forms()
        data.update(
            {
                "step": "8",
                "create_houses": "on",
                "houses-TOTAL_FORMS": "2",
                "houses-0-name": "North House",
                "houses-1-name": " north house ",
            }
        )

        with patch(
            "platform_console.views.onboarding.apply_onboarding_step"
        ) as apply_step:
            response = self.client.post(
                f"/onboarding/{session.pk}/",
                data,
                HTTP_HOST="platform.example.test",
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "duplicated in the submitted entries")
        apply_step.assert_not_called()

    def test_parent_options_include_unsaved_houses_and_dormitories(self):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=8,
            completed_step=7,
            status=OnboardingStatus.IN_PROGRESS,
        )
        data = self._structure_management_forms()
        data.update(
            {
                "step": "8",
                "create_houses": "on",
                "houses-0-name": "North House",
                "create_dormitories": "on",
                "dormitories-0-house_name": "North House",
                "dormitories-0-name": "North Block",
                "dormitories-0-gender": "M",
                "create_rooms": "on",
                "rooms-0-house_name": "North House",
                "rooms-0-dormitory_name": "North Block",
                "rooms-0-dormitory_gender": "M",
                "rooms-0-name": "Room 1",
                "rooms-0-capacity": "20",
            }
        )

        with patch(
            "platform_console.views.onboarding.apply_onboarding_step"
        ) as apply_step:
            response = self.client.post(
                f"/onboarding/{session.pk}/",
                data,
                HTTP_HOST="platform.example.test",
            )

        self.assertEqual(response.status_code, 302, self._step_errors(response))
        structure = apply_step.call_args.kwargs["values"]["structure"]
        self.assertEqual(structure["houses"][0]["name"], "North House")
        self.assertEqual(
            structure["dormitories"][0]["house_name"],
            "North House",
        )
        self.assertEqual(
            structure["rooms"][0]["dormitory_name"],
            "North Block",
        )

    def test_programme_code_generates_class_group_inputs(self):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=8,
            completed_step=7,
            status=OnboardingStatus.IN_PROGRESS,
        )
        data = self._structure_management_forms()
        data.update(
            {
                "step": "8",
                "create_programmes": "on",
                "programmes-0-name": "Agricultural Science",
                "programmes-0-code": "AS",
                "create_class_groups": "on",
                "class_groups-0-form_level": "1",
                "class_groups-0-programme_name": "Agricultural Science",
                "class_groups-0-divisions": "2",
            }
        )

        with patch(
            "platform_console.views.onboarding.apply_onboarding_step"
        ) as apply_step:
            response = self.client.post(
                f"/onboarding/{session.pk}/",
                data,
                HTTP_HOST="platform.example.test",
            )

        self.assertEqual(response.status_code, 302)
        structure = apply_step.call_args.kwargs["values"]["structure"]
        self.assertEqual(
            structure["class_groups"],
            [
                {
                    "form_level": "1",
                    "programme_name": "Agricultural Science",
                    "divisions": 2,
                }
            ],
        )

    @patch(
        "platform_console.views.onboarding.summarize_tenant_roster",
        return_value={"total_rows": 1, "valid_rows": 1, "invalid_rows": 0},
    )
    @patch("platform_console.views.onboarding.process_onboarding_roster")
    def test_roster_import_requires_preview_and_confirmation(
        self,
        process_roster,
        _summarize_roster,
    ):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=9,
            completed_step=8,
            status=OnboardingStatus.IN_PROGRESS,
        )
        validation = SimpleNamespace(
            is_valid=True,
            row_count=1,
            sample_rows=[],
            errors=[],
        )
        process_roster.side_effect = [
            (validation, 0, []),
            (validation, 1, []),
        ]

        preview = self.client.post(
            f"/onboarding/{session.pk}/",
            {
                "step": "9",
                "intent": "preview",
                "roster_file": SimpleUploadedFile(
                    "students.csv",
                    b"roster",
                    content_type="text/csv",
                ),
            },
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, "Import these students")
        session.refresh_from_db()
        self.assertEqual(session.current_step, 9)

        imported = self.client.post(
            f"/onboarding/{session.pk}/",
            {
                "step": "9",
                "intent": "import",
                "roster_file": SimpleUploadedFile(
                    "students.csv",
                    b"roster",
                    content_type="text/csv",
                ),
            },
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(imported.status_code, 302)
        session.refresh_from_db()
        self.assertEqual(session.current_step, 10)
        self.assertEqual(session.completed_step, 9)
        self.assertEqual(session.step_data["roster_imported_count"], 1)
        self.assertEqual(
            [call.kwargs["commit"] for call in process_roster.call_args_list],
            [False, True],
        )

    @patch(
        "platform_console.views.onboarding.summarize_tenant_roster",
        return_value={"total_rows": 8, "valid_rows": 0, "invalid_rows": 8},
    )
    @patch("platform_console.views.onboarding.process_onboarding_roster")
    def test_roster_error_preview_groups_and_limits_distinct_issues(
        self,
        process_roster,
        _summarize_roster,
    ):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=9,
            completed_step=8,
            status=OnboardingStatus.IN_PROGRESS,
        )
        errors = [
            "Roster, row 2: unknown programme 'AGRIC'.",
            "Roster, row 3: unknown programme 'AGRIC'.",
            "Roster, row 3: unknown class '1AS1'.",
            "Roster, row 4: unknown class '1AS1'.",
            "Roster, row 5: unknown house 'Blue'.",
            "Roster, row 6: unknown dormitory 'Boys'.",
            "Roster, row 7: invalid gender 'other'.",
            "Roster, row 8: unknown room 'A1'.",
        ]
        validation = SimpleNamespace(
            is_valid=False,
            row_count=8,
            sample_rows=[],
            errors=errors,
        )
        process_roster.return_value = (validation, 0, errors)

        response = self.client.post(
            f"/onboarding/{session.pk}/",
            {
                "step": "9",
                "intent": "preview",
                "roster_file": SimpleUploadedFile(
                    "students.csv",
                    b"roster",
                    content_type="text/csv",
                ),
            },
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Showing 5 of 6 distinct issues (8 occurrences).")
        self.assertContains(response, "unknown programme &#x27;AGRIC&#x27;. (2 occurrences)")
        self.assertContains(response, "unknown dormitory &#x27;Boys&#x27;.")
        self.assertContains(response, "invalid gender &#x27;other&#x27;.")
        self.assertNotContains(response, "unknown room")

    @patch(
        "platform_console.views.onboarding.summarize_tenant_roster",
        return_value={"total_rows": 1, "valid_rows": 1, "invalid_rows": 0},
    )
    @patch("platform_console.views.onboarding.process_onboarding_roster")
    def test_roster_import_without_matching_preview_only_previews(
        self,
        process_roster,
        _summarize_roster,
    ):
        session = OnboardingSession.objects.create(
            operator="onboarding-owner",
            current_step=9,
            completed_step=8,
            status=OnboardingStatus.IN_PROGRESS,
            step_data={
                "roster_preview_sha256": hashlib.sha256(
                    b"previous-preview"
                ).hexdigest()
            },
        )
        validation = SimpleNamespace(
            is_valid=True,
            row_count=1,
            sample_rows=[],
            errors=[],
        )
        process_roster.return_value = (validation, 0, [])

        response = self.client.post(
            f"/onboarding/{session.pk}/",
            {
                "step": "9",
                "intent": "import",
                "roster_file": SimpleUploadedFile(
                    "students.csv",
                    b"not-previewed",
                    content_type="text/csv",
                ),
            },
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Check this file first, then confirm the import.",
        )
        self.assertContains(response, "Import these students")
        process_roster.assert_called_once_with(
            session,
            process_roster.call_args.args[1],
            commit=False,
        )
        session.refresh_from_db()
        self.assertEqual(session.current_step, 9)
        self.assertEqual(
            session.step_data["roster_preview_sha256"],
            hashlib.sha256(
                b"students.csv\0text/csv\0not-previewed"
            ).hexdigest(),
        )

    @staticmethod
    def _structure_management_forms():
        data = {}
        for key in (
            "houses",
            "dormitories",
            "rooms",
            "programmes",
            "class_groups",
        ):
            data.update(
                {
                    f"{key}-TOTAL_FORMS": "1",
                    f"{key}-INITIAL_FORMS": "0",
                    f"{key}-MIN_NUM_FORMS": "0",
                    f"{key}-MAX_NUM_FORMS": "20",
                }
            )
        # Browsers submit the first option of a dropdown with no blank choice,
        # even when its row is untouched or its section is hidden.
        data.update(
            {
                "dormitories-0-gender": "M",
                "rooms-0-dormitory_gender": "M",
                "class_groups-0-form_level": "1",
            }
        )
        return data

    @staticmethod
    def _structure_formset_data(key, entries):
        data = {}
        keys = ("houses", "dormitories", "rooms", "programmes", "class_groups")
        for formset_key in keys:
            count = len(entries) if formset_key == key else 0
            data.update(
                {
                    f"{formset_key}-TOTAL_FORMS": str(count),
                    f"{formset_key}-INITIAL_FORMS": "0",
                    f"{formset_key}-MIN_NUM_FORMS": "0",
                    f"{formset_key}-MAX_NUM_FORMS": "20",
                }
            )
            if formset_key == key:
                for index, row in enumerate(entries):
                    for field, value in row.items():
                        data[f"{formset_key}-{index}-{field}"] = value
        return data

    @staticmethod
    def _step_errors(response):
        context = response.context or {}
        step_form = context.get("step_form")
        formsets = context.get("structure_formsets", {})
        return (
            f"step errors: {getattr(step_form, 'errors', None)}; "
            f"formset errors: {[formset.errors for formset in formsets.values()]}"
        )

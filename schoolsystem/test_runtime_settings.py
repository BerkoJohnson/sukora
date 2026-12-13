import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from django.test import override_settings
from whitenoise.storage import CompressedManifestStaticFilesStorage

import manage
from schoolsystem.settings.runtime import select_settings


class RuntimeSettingsSelectionTests(TestCase):
    def test_explicit_settings_take_precedence(self):
        self.assertEqual(
            select_settings(
                {
                    "DJANGO_SETTINGS_MODULE": "schoolsystem.settings.test",
                    "RENDER": "true",
                    "PORT": "10000",
                }
            ),
            "schoolsystem.settings.test",
        )

    def test_render_selects_production(self):
        self.assertEqual(
            select_settings({"RENDER": "true", "PORT": "10000"}),
            "schoolsystem.settings.production",
        )

    def test_port_alone_does_not_select_production(self):
        self.assertEqual(
            select_settings({"PORT": "10000"}),
            "schoolsystem.settings.development",
        )

    def test_dotenv_settings_module_is_used_when_absent_from_environ(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text(
                "DJANGO_SETTINGS_MODULE=schoolsystem.settings.production\n",
                encoding="utf-8",
            )
            self.assertEqual(
                select_settings({}, env_path=env_file),
                "schoolsystem.settings.production",
            )

    def test_manage_collectstatic_defaults_to_build_settings(self):
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("sys.argv", ["manage.py", "collectstatic", "--noinput"]),
            patch(
                "schoolsystem.settings.runtime.select_settings",
                return_value="schoolsystem.settings.development",
            ),
            patch(
                "django.core.management.execute_from_command_line"
            ) as mock_exec,
        ):
            manage.main()
            import os

            self.assertEqual(
                os.environ.get("DJANGO_SETTINGS_MODULE"),
                "schoolsystem.settings.build",
            )
            mock_exec.assert_called_once()

    def test_manifest_storage_falls_back_to_unhashed_url_when_hashed_file_missing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            static_root = Path(tmpdir)
            js_dir = static_root / "js"
            js_dir.mkdir(parents=True, exist_ok=True)
            unhashed_file = js_dir / "modal_controller.js"
            unhashed_file.write_text("window.ModalController = {};\n", encoding="utf-8")

            with override_settings(
                STATIC_ROOT=static_root,
                STATIC_URL="/static/",
                WHITENOISE_MANIFEST_STRICT=False,
            ):
                storage = CompressedManifestStaticFilesStorage(location=str(static_root))
                # No staticfiles.json and no hashed copy on disk -> must return
                # the unhashed path that exists on disk rather than a 404 hashed URL.
                self.assertEqual(
                    storage.url("js/modal_controller.js"),
                    "/static/js/modal_controller.js",
                )

                # Once the hashed file exists on disk, the hashed URL is served.
                hashed_rel = storage.clean_name(storage.hashed_name("js/modal_controller.js"))
                (static_root / hashed_rel).write_text(
                    "window.ModalController = {};\n",
                    encoding="utf-8",
                )
                storage.hashed_files[storage.hash_key("js/modal_controller.js")] = hashed_rel
                self.assertEqual(
                    storage.url("js/modal_controller.js"),
                    f"/static/{hashed_rel}",
                )

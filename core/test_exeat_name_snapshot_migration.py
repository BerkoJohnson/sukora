from importlib import import_module
from types import SimpleNamespace

from django.test import SimpleTestCase


migration = import_module(
    "core.migrations.0052_exeat_approver_name_snapshot_and_more"
)


class ExeatNameSnapshotMigrationTests(SimpleTestCase):
    def test_historical_user_fields_are_used_without_model_methods(self):
        user = SimpleNamespace(
            first_name="Ada",
            last_name="Lovelace",
            username="ada",
        )

        self.assertFalse(hasattr(user, "get_full_name"))
        self.assertFalse(hasattr(user, "get_username"))
        self.assertEqual(migration._user_name_snapshot(user), "Ada Lovelace")

    def test_username_is_used_when_historical_name_fields_are_blank(self):
        user = SimpleNamespace(
            first_name="",
            last_name="",
            username="ada",
        )

        self.assertEqual(migration._user_name_snapshot(user), "ada")

    def test_unavailable_name_is_used_when_no_snapshot_fields_exist(self):
        self.assertEqual(
            migration._user_name_snapshot(SimpleNamespace()),
            "Unavailable (legacy record)",
        )

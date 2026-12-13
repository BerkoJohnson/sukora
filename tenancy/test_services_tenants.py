from django.test import SimpleTestCase

from tenancy.services.features import (
    BOOLEAN_FEATURES,
    LIMIT_FEATURES,
)


class TenantServiceCatalogTests(SimpleTestCase):
    def test_feature_and_limit_catalogues_are_explicit(self):
        self.assertIn("roll_call", BOOLEAN_FEATURES)
        self.assertIn("academic_features", BOOLEAN_FEATURES)
        self.assertIn("max_students", LIMIT_FEATURES)
        self.assertIn("max_sms_monthly", LIMIT_FEATURES)

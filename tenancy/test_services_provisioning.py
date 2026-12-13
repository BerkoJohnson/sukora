from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings

from tenancy.services.provisioning import provision_tenant


@override_settings(TENANCY_ENABLED=True)
class ProvisioningServiceTests(SimpleTestCase):
    def test_empty_school_name_is_rejected(self):
        with self.assertRaisesMessage(ValidationError, "School name cannot be empty"):
            provision_tenant(
                name=" ",
                schema_name="north_school",
                domain_name="north.example.test",
            )

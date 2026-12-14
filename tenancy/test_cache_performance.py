"""Focused tenancy cache and invalidation tests for Batch 1."""

import uuid
from unittest import skipUnless

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.test import RequestFactory, TransactionTestCase, override_settings
from django_pgschemas.schema import activate_public

from tenancy.entitlements import feature_enabled, subscription_cache_key
from tenancy.middleware import VerifiedDomainRoutingMiddleware, domain_cache_key
from tenancy.models import Domain, PlanTier, Tenant, TenantSubscription
from tenancy.testing import create_public_tenant


@skipUnless(settings.TENANCY_ENABLED, "Requires TENANCY_ENABLED=true")
class DomainRoutingAndEntitlementCachingTests(TransactionTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        activate_public()
        suffix = uuid.uuid4().hex[:8]
        self.schema_name = f"perf_tenant_{suffix}"
        self.host = f"perf-{suffix}.example.org"
        self.tenant = create_public_tenant(
            None,
            name="Perf Tenant High",
            schema_name=self.schema_name,
            is_active=True,
        )
        self.domain = Domain.objects.create(
            tenant=self.tenant,
            domain=self.host,
            is_verified=True,
        )
        self.subscription = TenantSubscription.objects.create(
            tenant=self.tenant,
            plan_tier=PlanTier.PILOT,
            features={"sms_dispatch": True},
        )
        activate_public()
        self._flush_search_path()

    def tearDown(self):
        activate_public()
        try:
            Domain.objects.filter(tenant_id=self.tenant.pk).delete()
            TenantSubscription.objects.filter(tenant_id=self.tenant.pk).delete()
            Tenant.objects.filter(pk=self.tenant.pk).delete()
            with connection.cursor() as cursor:
                cursor.execute(f'DROP SCHEMA IF EXISTS "{self.schema_name}" CASCADE')
        finally:
            cache.clear()
            super().tearDown()

    @staticmethod
    def _flush_search_path():
        Tenant.objects.exists()

    @override_settings(ALLOWED_HOSTS=["*"])
    def test_verified_domain_middleware_caches_tenant_and_invalidates_on_changes(self):
        def run_in_tenant(_req):
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_schema()")
                return cursor.fetchone()[0]

        middleware = VerifiedDomainRoutingMiddleware(run_in_tenant)
        rf = RequestFactory()

        req1 = rf.get("/", HTTP_HOST=self.host)
        self.assertEqual(middleware(req1), self.schema_name)
        self.assertIsNotNone(cache.get(domain_cache_key(self.host)))
        self._flush_search_path()

        req2 = rf.get("/", HTTP_HOST=self.host)
        self.assertEqual(middleware(req2), self.schema_name)
        self.assertEqual(req2.tenant.schema_name, self.schema_name)
        self.assertEqual(req2.tenant.name, "Perf Tenant High")

        # Verify query count drops on cache hit vs cache miss
        cache.clear()
        self._flush_search_path()
        expected_miss_queries = (
            3 if getattr(settings, "PGSCHEMAS_LIMIT_SET_CALLS", False) else 4
        )
        with self.assertNumQueries(expected_miss_queries):
            # Domain SELECT + SET search_path=tenant + SELECT current_schema()
            # (plus SET search_path=public when PGSCHEMAS_LIMIT_SET_CALLS=False)
            self.assertEqual(
                middleware(rf.get("/", HTTP_HOST=self.host)), self.schema_name
            )
        self._flush_search_path()
        with self.assertNumQueries(2):
            # SET search_path=tenant + SELECT current_schema() (0 Domain SELECTs)
            self.assertEqual(
                middleware(rf.get("/", HTTP_HOST=self.host)), self.schema_name
            )
        self._flush_search_path()

        # Saving domain invalidates domain cache
        renamed_host = f"renamed-{uuid.uuid4().hex[:6]}.example.org"
        self.domain.domain = renamed_host
        self.domain.save()
        self.assertIsNone(cache.get(domain_cache_key(self.host)))
        self.assertIsNone(cache.get(domain_cache_key(renamed_host)))

        # Warm renamed domain, then deactivate tenant and ensure cache invalidates
        self.assertEqual(middleware(rf.get("/", HTTP_HOST=renamed_host)), self.schema_name)
        self.assertIsNotNone(cache.get(domain_cache_key(renamed_host)))
        self.tenant.is_active = False
        self.tenant.save()
        self.assertIsNone(cache.get(domain_cache_key(renamed_host)))

    def test_subscription_entitlements_cache_and_invalidate_on_save_and_delete(self):
        key = subscription_cache_key(self.tenant.schema_name)
        self.assertIsNone(cache.get(key))

        # Cold lookup reads TenantSubscription, active feature grants, and
        # package capacities (plus SET search_path = public when limit disabled).
        expected_sub_queries = (
            3 if getattr(settings, "PGSCHEMAS_LIMIT_SET_CALLS", False) else 4
        )
        with self.assertNumQueries(expected_sub_queries):
            self.assertTrue(
                feature_enabled("sms_dispatch", schema_name=self.tenant.schema_name)
            )
        self.assertIsNotNone(cache.get(key))

        with self.assertNumQueries(0):
            self.assertTrue(
                feature_enabled("sms_dispatch", schema_name=self.tenant.schema_name)
            )

        self.subscription.features = {"sms_dispatch": False}
        self.subscription.save()
        self.assertIsNone(cache.get(key))

        with self.assertNumQueries(expected_sub_queries):
            self.assertFalse(
                feature_enabled("sms_dispatch", schema_name=self.tenant.schema_name)
            )

        self.subscription.delete()
        self.assertIsNone(cache.get(key))

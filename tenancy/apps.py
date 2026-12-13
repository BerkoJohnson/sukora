from django.apps import AppConfig


class TenancyConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "tenancy"

    def ready(self):
        from django.conf import settings
        from django.db import DatabaseError
        from django.db.models.signals import post_delete, post_save

        from schoolsystem.cache import cache_delete_now_and_on_commit
        from tenancy.models import (
            Domain,
            Tenant,
            TenantCapacityException,
            TenantFeatureEntitlement,
            TenantSubscription,
        )

        def invalidate_csrf_domain_cache(sender, instance=None, **kwargs):
            """Clear DynamicCsrfMiddleware's and Redis platform caches whenever
            a Domain or Tenant record is created, updated, or deleted."""
            from tenancy.entitlements import subscription_cache_key
            from tenancy.middleware import DynamicCsrfMiddleware, domain_cache_key

            DynamicCsrfMiddleware.invalidate_cache()
            if instance is None:
                return
            if isinstance(instance, Domain):
                keys = []
                if getattr(instance, "domain", None):
                    keys.append(domain_cache_key(instance.domain))
                initial_domain = getattr(instance, "_initial_domain", None)
                if initial_domain and initial_domain != getattr(instance, "domain", None):
                    keys.append(domain_cache_key(initial_domain))
                if keys:
                    cache_delete_now_and_on_commit(*keys)
                    instance._initial_domain = getattr(instance, "domain", None)
            elif isinstance(instance, Tenant):
                keys = []
                if getattr(instance, "schema_name", None):
                    keys.append(subscription_cache_key(instance.schema_name))
                if getattr(instance, "pk", None) and getattr(
                    settings, "TENANCY_ENABLED", False
                ):
                    try:
                        hosts = list(
                            Domain.objects.filter(tenant_id=instance.pk).values_list(
                                "domain", flat=True
                            )
                        )
                    except DatabaseError:
                        hosts = []
                    for host in hosts:
                        keys.append(domain_cache_key(host))
                if keys:
                    cache_delete_now_and_on_commit(*keys)

        def invalidate_subscription_cache(sender, instance=None, **kwargs):
            """Clear cached TenantSubscription entitlements on save/delete."""
            if instance is None:
                return
            from tenancy.entitlements import subscription_cache_key

            cached_tenant = TenantSubscription.tenant.field.get_cached_value(
                instance, default=None
            )
            schema_name = getattr(cached_tenant, "schema_name", None)
            if not schema_name and getattr(instance, "tenant_id", None):
                try:
                    schema_name = (
                        Tenant.objects.filter(pk=instance.tenant_id)
                        .values_list("schema_name", flat=True)
                        .first()
                    )
                except DatabaseError:
                    schema_name = None
            if schema_name:
                cache_delete_now_and_on_commit(subscription_cache_key(schema_name))

        post_save.connect(
            invalidate_csrf_domain_cache,
            sender=Domain,
            dispatch_uid="csrf_cache_domain_save",
            weak=False,
        )
        post_delete.connect(
            invalidate_csrf_domain_cache,
            sender=Domain,
            dispatch_uid="csrf_cache_domain_delete",
            weak=False,
        )
        post_save.connect(
            invalidate_csrf_domain_cache,
            sender=Tenant,
            dispatch_uid="csrf_cache_tenant_save",
            weak=False,
        )
        post_delete.connect(
            invalidate_csrf_domain_cache,
            sender=Tenant,
            dispatch_uid="csrf_cache_tenant_delete",
            weak=False,
        )
        post_save.connect(
            invalidate_subscription_cache,
            sender=TenantSubscription,
            dispatch_uid="entitlement_cache_subscription_save",
            weak=False,
        )
        post_delete.connect(
            invalidate_subscription_cache,
            sender=TenantSubscription,
            dispatch_uid="entitlement_cache_subscription_delete",
            weak=False,
        )
        post_save.connect(
            invalidate_subscription_cache,
            sender=TenantFeatureEntitlement,
            dispatch_uid="entitlement_cache_feature_grant_save",
            weak=False,
        )
        post_delete.connect(
            invalidate_subscription_cache,
            sender=TenantFeatureEntitlement,
            dispatch_uid="entitlement_cache_feature_grant_delete",
            weak=False,
        )
        post_save.connect(
            invalidate_subscription_cache,
            sender=TenantCapacityException,
            dispatch_uid="entitlement_cache_capacity_exc_save",
            weak=False,
        )
        post_delete.connect(
            invalidate_subscription_cache,
            sender=TenantCapacityException,
            dispatch_uid="entitlement_cache_capacity_exc_delete",
            weak=False,
        )

"""Authentication backend that preloads staff profile and housemaster relations."""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db import DatabaseError


class PrefetchStaffAuthBackend(ModelBackend):
    """Fetch User + profile + housemaster + house + dorm in a single SQL query."""

    def get_user(self, user_id):
        if getattr(settings, "TENANCY_ENABLED", False):
            from django_pgschemas.schema import get_current_schema

            # Platform console requests authenticate against auth_user on the
            # public schema, where tenant-only core_userprofile tables do not exist.
            if getattr(get_current_schema(), "schema_name", None) == "public":
                return super().get_user(user_id)

        UserModel = get_user_model()
        try:
            user = (
                UserModel._default_manager.select_related(
                    "profile",
                    "housemaster",
                    "housemaster__house",
                    "housemaster__assigned_dormitory",
                ).get(pk=user_id)
            )
        except UserModel.DoesNotExist:
            return None
        except DatabaseError:
            return super().get_user(user_id)
        return user if self.user_can_authenticate(user) else None

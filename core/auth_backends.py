"""Authentication backend that preloads staff profile and housemaster relations."""

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db import DatabaseError


class PrefetchStaffAuthBackend(ModelBackend):
    """Fetch User + profile + housemaster + house + dorm in a single SQL query."""

    def get_user(self, user_id):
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

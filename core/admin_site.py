from django.contrib.admin import AdminSite


class InstitutionalAdminSite(AdminSite):
    def has_permission(self, request):
        if not super().has_permission(request):
            return False
        return bool(request.user.is_superuser)

"""URLconf for the host-restricted Platform Console."""

from django.urls import include, path

urlpatterns = [
    path("", include("platform_console.urls")),
]

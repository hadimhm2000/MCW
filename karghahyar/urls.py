"""Root URL configuration."""

from django.urls import path

from core import file_views, pwa_views
from core import views as core_views

urlpatterns = [
    path("", pwa_views.home, name="home"),
    path("health", core_views.health, name="health"),
    path("manifest.webmanifest", pwa_views.manifest, name="pwa_manifest"),
    path("sw.js", pwa_views.service_worker, name="pwa_sw"),
    path("offline/", pwa_views.offline, name="offline"),
    path("dev/styleguide/", pwa_views.styleguide, name="styleguide"),
    path("files/upload", file_views.upload, name="file_upload"),
    path("files/<int:file_id>/", file_views.download, name="file_download"),
    path("files/d/<str:token>/", file_views.signed_download, name="file_signed_download"),
]

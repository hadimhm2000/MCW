"""Root URL configuration."""

from django.urls import path

from core import admin_views, file_views, pwa_views, setup_views
from core import views as core_views
from org import role_views
from org import views as org_views

urlpatterns = [
    path("", pwa_views.home, name="home"),
    path("health", core_views.health, name="health"),
    path("manifest.webmanifest", pwa_views.manifest, name="pwa_manifest"),
    path("sw.js", pwa_views.service_worker, name="pwa_sw"),
    path("offline/", pwa_views.offline, name="offline"),
    path("dev/styleguide/", pwa_views.styleguide, name="styleguide"),
    path("setup/", setup_views.wizard, name="setup"),
    path("admin/settings/", admin_views.factory_settings, name="factory_settings"),
    path("admin/settings/logo/", admin_views.upload_logo, name="factory_logo"),
    path("admin/holidays/", admin_views.holidays, name="holidays"),
    path("admin/config/", admin_views.config_import, name="config_import"),
    path("admin/config/export/", admin_views.config_export, name="config_export"),
    path("org/", org_views.org_tree, name="org_tree"),
    path("org/export/", org_views.tree_export, name="org_tree_export"),
    path("org/positions/new/", role_views.new_role, name="org_role_new"),
    path("org/positions/<int:position_id>/edit/", role_views.edit_role, name="org_role_edit"),
    path("org/import/", org_views.tree_import, name="org_tree_import"),
    path("files/upload", file_views.upload, name="file_upload"),
    path("files/<int:file_id>/", file_views.download, name="file_download"),
    path("files/d/<str:token>/", file_views.signed_download, name="file_signed_download"),
]

"""Root URL configuration."""

from django.urls import path

from core import admin_views, file_views, notification_views, pwa_views, setup_views
from core import views as core_views
from identity import auth_views, invite_views
from identity import people_views as people
from org import role_views
from org import views as org_views
from work import admin_views as work_admin
from work import request_views, task_views
from work import views as work_views

urlpatterns = [
    path("", work_views.home, name="home"),
    path("dashboard/", work_views.dashboard, name="dashboard"),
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
    path("admin/request-types/", work_admin.type_list, name="request_types"),
    path("admin/request-types/new/", work_admin.type_edit, name="request_type_new"),
    path("admin/request-types/<int:type_id>/", work_admin.type_edit, name="request_type_edit"),
    path("admin/request-types/import/", work_admin.type_import, name="request_types_import"),
    path("admin/request-types/export.<str:fmt>", work_admin.type_export, name="request_types_export"),
    path("admin/home-buttons/", work_admin.home_buttons, name="home_buttons"),
    path("admin/home-buttons/<int:position_id>/", work_admin.home_buttons_edit, name="home_buttons_edit"),
    path(
        "admin/home-buttons/<int:position_id>/copy/", work_admin.home_buttons_copy, name="home_buttons_copy"
    ),
    path("requests/new/<slug:code>/", work_views.new_request, name="request_new"),
    path("requests/<int:request_id>/sent/", work_views.request_sent, name="request_sent"),
    path("requests/mine/", work_views.my_requests_page, name="my_requests"),
    path("requests/<int:request_id>/", request_views.request_detail, name="request_detail"),
    path("requests/<int:request_id>/act/", request_views.request_action, name="request_action"),
    path("requests/<int:request_id>/approve/", request_views.quick_approve, name="request_quick_approve"),
    path("approvals/", request_views.approvals, name="approvals"),
    path("tasks/", task_views.my_tasks, name="my_tasks"),
    path("tasks/<int:task_id>/", task_views.task_detail, name="task_detail"),
    path("tasks/<int:task_id>/seen/", task_views.task_seen, name="task_seen"),
    path("tasks/<int:task_id>/done/", task_views.task_done, name="task_done"),
    path("tasks/<int:task_id>/cant/", task_views.task_cant, name="task_cant"),
    path("forms/", work_views.forms_library, name="forms_library"),
    path("notifications/", notification_views.bell, name="notifications"),
    path("notifications/<int:note_id>/open/", notification_views.open_notification, name="notification_open"),
    path("notifications/read-all/", notification_views.read_all, name="notifications_read_all"),
    path("notifications/settings/", notification_views.preferences, name="notification_prefs"),
    path("notifications/push/key/", notification_views.push_key, name="push_key"),
    path("notifications/push/subscribe/", notification_views.push_subscribe, name="push_subscribe"),
    path("notifications/push/unsubscribe/", notification_views.push_unsubscribe, name="push_unsubscribe"),
    path("org/", org_views.org_tree, name="org_tree"),
    path("org/export/", org_views.tree_export, name="org_tree_export"),
    path("org/positions/new/", role_views.new_role, name="org_role_new"),
    path("org/positions/<int:position_id>/edit/", role_views.edit_role, name="org_role_edit"),
    path("org/import/", org_views.tree_import, name="org_tree_import"),
    path("login/", auth_views.login_view, name="login"),
    path("login/verify/", auth_views.login_verify, name="login_verify"),
    path("login/deny/<str:token>/", auth_views.deny_view, name="login_deny"),
    path("logout/", auth_views.logout_view, name="logout"),
    path("security/", auth_views.security_settings, name="security_settings"),
    path("security/verify/", auth_views.security_verify, name="security_verify"),
    path("security/sessions/", auth_views.sessions_view, name="sessions"),
    path("security/logins/", auth_views.recent_logins, name="recent_logins"),
    path("invites/", invite_views.my_invites, name="my_invites"),
    path("invites/<int:link_id>/revoke/", invite_views.revoke_invite, name="revoke_invite"),
    path("i/<str:token>/", invite_views.use_invite, name="use_invite"),
    path("me/", people.profile_me, name="profile_me"),
    path("people/search/", people.people_search, name="people_search"),
    path("people/<int:person_id>/", people.person_profile, name="person_profile"),
    path("people/import/", people.people_import, name="people_import"),
    path("people/import/map/", people.people_import_map, name="people_import_map"),
    path("people/import/<int:job_id>/", people.people_import_preview, name="people_import_preview"),
    path("people/import/template.xlsx", people.people_import_template, name="people_import_template"),
    path("people/add/", people.people_add, name="people_add"),
    path("people/hr-api/new/", people.hr_api_source, name="hr_api_source_new"),
    path("people/hr-api/<int:source_id>/", people.hr_api_source, name="hr_api_source_edit"),
    path("people/bulk/", people.bulk_assign, name="bulk_assign"),
    path("people/bulk/apply/", people.bulk_apply, name="bulk_apply"),
    path("people/bulk/<int:op_id>/undo/", people.bulk_undo, name="bulk_undo"),
    path("files/upload", file_views.upload, name="file_upload"),
    path("files/<int:file_id>/", file_views.download, name="file_download"),
    path("files/d/<str:token>/", file_views.signed_download, name="file_signed_download"),
]

from django.urls import path

from reports import views

urlpatterns = [
    path("reports/", views.index, name="reports_index"),
    path("reports/schedules/", views.schedule_list, name="report_schedules"),
    path("reports/schedules/<int:schedule_id>/stop/", views.schedule_stop, name="report_schedule_stop"),
    path("reports/schedules/<int:schedule_id>/open/", views.schedule_open, name="report_schedule_open"),
    path("reports/<slug:key>/", views.report_page, name="report_page"),
    path("reports/<slug:key>/list/", views.drill, name="report_drill"),
    path("archive/", views.archive_page, name="archive"),
    path("timeline/<slug:kind>/<int:object_id>/", views.timeline_page, name="timeline"),
    path("me/history/", views.my_history, name="my_history"),
    path("me/history/viewers/", views.my_viewers, name="my_viewers"),
]

"""Public announcement URLs."""

from django.urls import path

from chat import announcement_views as views

urlpatterns = [
    path("announcements/", views.announcement_list, name="announcements"),
    path("announcements/new/", views.announcement_new, name="announcement_new"),
    path("announcements/posters/", views.posters, name="announcement_posters"),
    path("announcements/<int:ann_id>/", views.announcement_detail, name="announcement_detail"),
    path("announcements/<int:ann_id>/read/", views.announcement_read, name="announcement_read"),
    path("announcements/<int:ann_id>/comment/", views.announcement_comment, name="announcement_comment"),
]

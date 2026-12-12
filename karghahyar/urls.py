"""Root URL configuration."""

from django.urls import path

from core import file_views
from core import views as core_views

urlpatterns = [
    path("health", core_views.health, name="health"),
    path("files/upload", file_views.upload, name="file_upload"),
    path("files/<int:file_id>/", file_views.download, name="file_download"),
    path("files/d/<str:token>/", file_views.signed_download, name="file_signed_download"),
]

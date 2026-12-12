"""Root URL configuration."""

from django.urls import path

from core import views as core_views

urlpatterns = [
    path("health", core_views.health, name="health"),
]

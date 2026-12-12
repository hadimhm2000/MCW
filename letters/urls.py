from django.urls import path

from letters import views

urlpatterns = [
    path("", views.inbox, name="letters_inbox"),
    path("new/", views.compose, name="letter_new"),
    path("incoming/new/", views.register_incoming, name="letter_register"),
    path("search/", views.search, name="letters_search"),
    path("<int:letter_id>/", views.view, name="letter_view"),
    path("<int:letter_id>/edit/", views.compose, name="letter_edit"),
    path("<int:letter_id>/send/", views.send, name="letter_send"),
    path("<int:letter_id>/<str:action>/", views.act, name="letter_act"),
]

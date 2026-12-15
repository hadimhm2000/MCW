"""Messenger URLs."""

from django.urls import path

from chat import views

urlpatterns = [
    path("chat/", views.chat_home, name="chat_home"),
    path("chat/search/", views.chat_search, name="chat_search"),
    path("chat/since/", views.chat_since, name="chat_since"),
    path("chat/dnd/", views.chat_dnd, name="chat_dnd"),
    path("chat/group/new/", views.chat_new_group, name="chat_new_group"),
    path("chat/spaces/new/", views.chat_new_space, name="chat_new_space"),
    path("chat/spaces/<int:space_id>/channels/new/", views.chat_new_channel, name="chat_new_channel"),
    path("chat/upload/<uuid:upload_id>/", views.chat_upload_chunk, name="chat_upload_chunk"),
    path("chat/dm/<int:person_id>/", views.chat_dm, name="chat_dm"),
    path("chat/dm/search/", views.chat_dm_search, name="chat_dm_search"),
    path("chat/m/<int:message_id>/<str:action>/", views.chat_message_action, name="chat_message_action"),
    path("chat/<str:room_key>/", views.chat_room, name="chat_room"),
    path("chat/<str:room_key>/send/", views.chat_send, name="chat_send"),
    path("chat/<str:room_key>/mute/", views.chat_mute, name="chat_mute"),
    path("chat/<str:room_key>/upload/", views.chat_upload_start, name="chat_upload_start"),
    path("chat/<str:room_key>/members/", views.chat_members, name="chat_members"),
    path("chat/<str:room_key>/invite/", views.chat_invite, name="chat_invite"),
    path("chat/<str:room_key>/archive/", views.chat_archive, name="chat_archive"),
]

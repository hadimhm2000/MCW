from django.urls import path

from shift import views

urlpatterns = [
    path("handover/", views.my_handover, name="my_handover"),
    path("handover/received/", views.received, name="handover_received"),
    path("handover/review/", views.review, name="handover_review"),
    path("handover/review/confirm/", views.confirm, name="handover_confirm"),
    path("handover/receipt/<int:receipt_id>/read/", views.mark_read, name="handover_read"),
    path("handover/<int:handover_id>/", views.detail, name="handover_detail"),
    path("handover/<int:handover_id>/item/", views.save_item, name="handover_item"),
    path("handover/<int:handover_id>/submit/", views.submit, name="handover_submit"),
    path("followup/done/", views.followed_up, name="followup_done"),
    path("delays/", views.my_delays, name="my_delays"),
    path("delays/<int:delay_id>/excuse/", views.excuse, name="delay_excuse"),
    path("admin/shifts/", views.shift_admin, name="shift_admin"),
]

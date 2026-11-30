from django.urls import path

from . import views

app_name = "onboarding"

urlpatterns = [
    path("register/", views.register, name="register"),
    path("field/", views.field_home, name="field_home"),
    path("field/new/", views.field_new, name="field_new"),
    path("field/<uuid:tenant_id>/", views.field_detail, name="field_detail"),
    path("field/<uuid:tenant_id>/submit/", views.field_submit, name="field_submit"),
    path("platform/verification/", views.review_list, name="review_list"),
    path("platform/verification/<uuid:tenant_id>/", views.review_detail, name="review_detail"),
    path(
        "platform/verification/<uuid:tenant_id>/action/", views.review_action, name="review_action"
    ),
    path(
        "platform/verification/<uuid:tenant_id>/owner/",
        views.review_assign_owner,
        name="review_assign_owner",
    ),
    path(
        "platform/verification/<uuid:tenant_id>/documents/<uuid:document_id>/",
        views.review_document,
        name="review_document",
    ),
]

from django.urls import path

from . import views

app_name = "plans"

urlpatterns = [
    path("platform/plans/", views.plan_list, name="list"),
    path("platform/plans/new/", views.plan_edit, name="new"),
    path("platform/plans/<int:plan_id>/", views.plan_edit, name="edit"),
    path("platform/tenants/<uuid:tenant_id>/plan/", views.assign, name="assign"),
]

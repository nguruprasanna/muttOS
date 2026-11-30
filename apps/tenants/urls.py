"""Tenant-scoped routes. Mounted at /<tenant_slug>/ (path mode) and at / on
{slug}.{base-domain} (host mode). Views get the tenant from request.tenant only."""

from django.urls import path

from . import views

app_name = "tenant"

urlpatterns = [
    path("", views.tenant_home, name="home"),
    path("manage/", views.manage_dashboard, name="manage"),
    path("manage/submit/", views.submit_for_verification, name="submit"),
    path("manage/publication/", views.set_publication, name="publication"),
]

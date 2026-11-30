from django.urls import path

from . import views

app_name = "studio"

urlpatterns = [
    path("studio/", views.dashboard, name="dashboard"),
    path("studio/mutts/", views.mutts, name="mutts"),
    path("studio/mutts/new/", views.mutt_new, name="mutt_new"),
    path("studio/mutts/<uuid:tenant_id>/", views.workspace, name="workspace"),
    path("studio/mutts/<uuid:tenant_id>/ask/", views.ask, name="ask"),
    path(
        "studio/mutts/<uuid:tenant_id>/messages/<uuid:message_id>/",
        views.message_status,
        name="message_status",
    ),
    path("studio/options/<uuid:option_id>/preview/", views.option_preview, name="preview"),
    path("studio/options/<uuid:option_id>/apply/", views.option_apply, name="apply"),
    path("studio/team/", views.team, name="team"),
]

from django.urls import path

from . import views

app_name = "integrations"

urlpatterns = [
    path("integrations/google/oauth/callback/", views.oauth_callback, name="google_callback"),
    path("integrations/google/fake/authorize/", views.fake_authorize, name="google_fake"),
]

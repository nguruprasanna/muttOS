from django.urls import path

from . import views

app_name = "identity"

urlpatterns = [
    path("login/", views.login_start, name="login"),
    path("login/verify/", views.login_verify, name="verify"),
    path("logout/", views.logout_view, name="logout"),
    path("oidc/<slug:provider>/start/", views.oidc_start, name="oidc_start"),
    path("oidc/<slug:provider>/callback/", views.oidc_callback, name="oidc_callback"),
    path("oidc/fake/<slug:provider>/authorize/", views.oidc_fake_authorize, name="oidc_fake"),
]

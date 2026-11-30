from django.urls import path

from . import views

app_name = "identity"

urlpatterns = [
    path("login/", views.login_start, name="login"),
    path("login/verify/", views.login_verify, name="verify"),
    path("logout/", views.logout_view, name="logout"),
]

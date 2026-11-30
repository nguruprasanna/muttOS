import uuid

from django.contrib.auth import login, logout
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from apps.audit import service as audit
from apps.core.ratelimit import client_ip
from apps.core.urlutils import platform_hosts, platform_url

from .decorators import mark_authenticated_now
from .forms import LoginStartForm, LoginVerifyForm
from .models import User
from .normalize import Identifier
from .otp import OTPError, request_otp, verify_otp

SESSION_CHALLENGE = "muttos_otp_challenge"
SESSION_IDENTIFIER = "muttos_otp_identifier"
SESSION_NEXT = "muttos_login_next"


def _safe_next(request: HttpRequest, candidate: str | None) -> str:
    if candidate and url_has_allowed_host_and_scheme(
        candidate, allowed_hosts=platform_hosts(request), require_https=request.is_secure()
    ):
        return candidate
    return platform_url(request, "home")


@require_http_methods(["GET", "POST"])
def login_start(request: HttpRequest) -> HttpResponse:
    form = LoginStartForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        identifier: Identifier = form.cleaned_data["identifier"]
        try:
            issued = request_otp(identifier, ip=client_ip(request))
        except OTPError as exc:
            form.add_error(None, exc.user_message)
        else:
            request.session[SESSION_CHALLENGE] = str(issued.challenge_id)
            request.session[SESSION_IDENTIFIER] = [identifier.channel, identifier.value]
            request.session[SESSION_NEXT] = _safe_next(request, request.GET.get("next"))
            return redirect("identity:verify")
    return render(request, "identity/login.html", {"form": form})


@require_http_methods(["GET", "POST"])
def login_verify(request: HttpRequest) -> HttpResponse:
    challenge = request.session.get(SESSION_CHALLENGE)
    stored = request.session.get(SESSION_IDENTIFIER)
    if not challenge or not stored:
        return redirect("identity:login")
    identifier = Identifier(stored[0], stored[1])
    form = LoginVerifyForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            verify_otp(uuid.UUID(challenge), identifier, form.cleaned_data["code"])
        except OTPError as exc:
            form.add_error("code", exc.user_message)
        else:
            lookup = (
                {"email": identifier.value}
                if identifier.channel == "EMAIL"
                else {"phone": identifier.value}
            )
            user = User.objects.filter(**lookup).first()
            created = user is None
            if user is None:
                user = User.objects.create_user(**lookup)
            if not user.is_active:
                form.add_error(None, "This account is disabled.")
            else:
                next_url = request.session.get(SESSION_NEXT) or platform_url(request, "home")
                for key in (SESSION_CHALLENGE, SESSION_IDENTIFIER, SESSION_NEXT):
                    request.session.pop(key, None)
                # login() rotates the session key (prevents session fixation).
                login(request, user, backend="django.contrib.auth.backends.ModelBackend")
                mark_authenticated_now(request)
                audit.record(
                    "auth.login",
                    actor=user,
                    obj=user,
                    metadata={"channel": identifier.channel, "new_user": created},
                )
                return HttpResponseRedirect(_safe_next(request, next_url))
    masked = identifier.value[:3] + "•••" + identifier.value[-2:]
    return render(request, "identity/verify.html", {"form": form, "masked": masked})


@require_POST
def logout_view(request: HttpRequest) -> HttpResponse:
    logout(request)
    return HttpResponseRedirect(platform_url(request, "home"))

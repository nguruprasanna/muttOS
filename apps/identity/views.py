import uuid

from django.contrib.auth import login, logout
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse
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


def landing_url(request: HttpRequest, user: User) -> str:
    """One sign-in for everyone; each person lands where their work is:
    platform staff in the studio, a mutt admin on their mutt's dashboard."""
    from django.urls import reverse

    from apps.identity.permissions import platform_capabilities, user_tenants
    from apps.identity.roles import PlatformCapability
    from apps.tenants.routing import tenant_reverse

    caps = platform_capabilities(user)
    if PlatformCapability.VIEW_TENANTS in caps:
        return reverse("studio:dashboard")
    if PlatformCapability.FIELD_ONBOARD in caps:
        return reverse("onboarding:field_home")
    tenants = user_tenants(user)
    if len(tenants) == 1:
        return tenant_reverse("tenant:manage", tenants[0])
    return platform_url(request, "home")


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
            # Only remember an explicitly requested page; otherwise land by role.
            requested = request.GET.get("next") or request.POST.get("next")
            if requested and _safe_next(request, requested) == requested:
                request.session[SESSION_NEXT] = requested
            else:
                request.session.pop(SESSION_NEXT, None)
            return redirect("identity:verify")
    from .social import enabled as social_enabled

    return render(
        request,
        "identity/login.html",
        {"form": form, "social_enabled": social_enabled(), "next": request.GET.get("next", "")},
    )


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
                next_url = request.session.get(SESSION_NEXT) or landing_url(request, user)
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
    if request.POST.get("switch"):  # "sign in with another account"
        return HttpResponseRedirect(reverse("identity:login"))
    return HttpResponseRedirect(platform_url(request, "home"))


# --- Google / Microsoft --------------------------------------------------------------------


@require_http_methods(["GET"])
def oidc_start(request: HttpRequest, provider: str) -> HttpResponse:
    from . import social

    try:
        chosen = social.get_provider(provider)
    except social.SocialLoginError as exc:
        raise Http404 from exc
    requested = request.GET.get("next")
    next_url = _safe_next(request, requested) if requested else ""
    return HttpResponseRedirect(social.start(request.session, chosen, next_url))


@require_http_methods(["GET"])
def oidc_callback(request: HttpRequest, provider: str) -> HttpResponse:
    from django.contrib import messages

    from . import social
    from .models import SocialIdentity

    try:
        chosen = social.get_provider(provider)
        identity, next_url = social.complete(
            request.session,
            chosen,
            code=request.GET.get("code", ""),
            state=request.GET.get("state", ""),
            error=request.GET.get("error", ""),
        )
        link = (
            SocialIdentity.objects.select_related("user")
            .filter(provider=identity.provider, subject=identity.subject)
            .first()
        )
        if link is not None:
            user = link.user
        else:
            if not identity.email or not identity.email_verified:
                raise social.UnverifiedEmail("unverified")
            user = User.objects.filter(email=identity.email).first() or User.objects.create_user(
                email=identity.email, first_name=identity.name[:150]
            )
            link = SocialIdentity.objects.create(
                user=user,
                provider=identity.provider,
                subject=identity.subject,
                email=identity.email,
            )
        if not user.is_active:
            raise social.SocialLoginError("inactive")
    except social.SocialLoginError as exc:
        messages.error(request, exc.user_message)
        return redirect("identity:login")
    link.save(update_fields=["last_used_at"])
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    mark_authenticated_now(request)
    audit.record("auth.login", actor=user, obj=user, metadata={"channel": provider.upper()})
    return HttpResponseRedirect(
        _safe_next(request, next_url) if next_url else landing_url(request, user)
    )


@require_http_methods(["GET", "POST"])
def oidc_fake_authorize(request: HttpRequest, provider: str) -> HttpResponse:
    """Local stand-in for Google's / Microsoft's sign-in page (SOCIAL_LOGIN_MODE=fake)."""
    from urllib.parse import urlencode

    from django.conf import settings

    from . import social

    if settings.SOCIAL_LOGIN_MODE != "fake":
        raise Http404
    chosen = social.get_provider(provider)
    params = request.GET.dict()
    if params.get("redirect_uri") != chosen.redirect_uri:
        raise Http404
    if request.method == "POST":
        code = social.fake_issue_code(
            provider=chosen,
            params=params,
            email=request.POST.get("email", "").strip().lower(),
            name=request.POST.get("name", ""),
            verified=request.POST.get("verified") != "no",
        )
        return HttpResponseRedirect(
            f"{chosen.redirect_uri}?" + urlencode({"code": code, "state": params.get("state", "")})
        )
    return render(request, "identity/fake_oidc.html", {"provider": chosen})

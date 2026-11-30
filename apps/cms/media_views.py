"""The "Photos & videos" screen of the mutt admin console."""

from __future__ import annotations

from typing import Any

from django import forms
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_http_methods

from apps.plans.services import usage as plan_usage
from apps.tenants.routing import request_tenant_reverse

from . import media


def _done(request: HttpRequest, published: bool, live_text: str) -> None:
    if published:
        messages.success(request, live_text)
    else:
        messages.success(request, _("Saved as a draft. Someone who can publish will make it live."))


@require_http_methods(["GET", "POST"])
def media_page(request: HttpRequest) -> HttpResponse:
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        raise Http404
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    if not media.can_edit(request.user, tenant):
        raise PermissionDenied
    if request.method == "POST":
        action = request.POST.get("action", "")
        try:
            if action == "upload":
                published = media.add_photos(
                    actor=request.user,
                    tenant=tenant,
                    uploads=request.FILES.getlist("photos"),
                    caption=request.POST.get("caption", ""),
                )
                count = len(request.FILES.getlist("photos"))
                _done(
                    request,
                    published,
                    _("%(n)s photo(s) added to the website.") % {"n": count},
                )
            elif action == "caption":
                published = media.update_caption(
                    actor=request.user,
                    tenant=tenant,
                    image_id=int(request.POST.get("image", 0)),
                    caption=request.POST.get("caption", ""),
                )
                _done(request, published, _("Caption saved."))
            elif action == "remove":
                published = media.remove_photo(
                    actor=request.user, tenant=tenant, image_id=int(request.POST.get("image", 0))
                )
                _done(request, published, _("Photo removed."))
            elif action == "cover":
                published = media.set_cover(
                    actor=request.user, tenant=tenant, image_id=int(request.POST.get("image", 0))
                )
                _done(request, published, _("This photo is now the home-page cover."))
            elif action == "video":
                published = media.add_video(
                    actor=request.user,
                    tenant=tenant,
                    url=request.POST.get("url", ""),
                    title=request.POST.get("title", ""),
                )
                _done(request, published, _("Video added to the website."))
            elif action == "publish":
                from .posts import publish_gallery

                publish_gallery(actor=request.user, tenant=tenant)
                messages.success(request, _("Photo and video changes are now live."))
            elif action == "remove_video":
                published = media.remove_video(
                    actor=request.user, tenant=tenant, youtube_id=request.POST.get("video", "")
                )
                _done(request, published, _("Video removed."))
            else:
                raise ValidationError(_("Unknown action."))
        except ValidationError as exc:
            for message in exc.messages:
                messages.error(request, message)
        except ValueError:
            messages.error(request, _("Unknown action."))
        return redirect(request_tenant_reverse(request, "tenant:media"))

    gallery = media.gallery_for(tenant)
    return render(
        request,
        "console/mutt_media.html",
        {
            "nav": "media",
            "gallery": gallery,
            "usage": plan_usage(tenant),
            "max_photos": media.MAX_PHOTOS_PER_UPLOAD,
            "can_publish": media.can_publish(request.user, tenant),
        },
    )


class NewsForm(forms.Form):
    title = forms.CharField(label=_lazy("Title"), max_length=200)
    on = forms.DateField(
        label=_lazy("Date"), required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    summary = forms.CharField(
        label=_lazy("One-line summary (optional)"), max_length=250, required=False
    )
    text = forms.CharField(
        label=_lazy("Text"), required=False, widget=forms.Textarea(attrs={"rows": 6})
    )
    photo = forms.FileField(
        label=_lazy("Photo (optional)"),
        required=False,
        widget=forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
    )


class EventForm(forms.Form):
    title = forms.CharField(label=_lazy("Festival or event"), max_length=200)
    day = forms.DateField(label=_lazy("Date"), widget=forms.DateInput(attrs={"type": "date"}))
    starts_at = forms.TimeField(
        label=_lazy("Starts (optional)"),
        required=False,
        widget=forms.TimeInput(attrs={"type": "time"}),
    )
    ends_at = forms.TimeField(
        label=_lazy("Ends (optional)"),
        required=False,
        widget=forms.TimeInput(attrs={"type": "time"}),
    )
    location = forms.CharField(label=_lazy("Place (optional)"), max_length=200, required=False)
    summary = forms.CharField(
        label=_lazy("One-line summary (optional)"), max_length=250, required=False
    )
    text = forms.CharField(
        label=_lazy("Details (optional)"), required=False, widget=forms.Textarea(attrs={"rows": 4})
    )
    photo = forms.FileField(
        label=_lazy("Photo (optional)"),
        required=False,
        widget=forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
    )


@require_http_methods(["GET", "POST"])
def news_page(request: HttpRequest) -> HttpResponse:
    from . import posts

    tenant = getattr(request, "tenant", None)
    if tenant is None:
        raise Http404
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    if not media.can_edit(request.user, tenant):
        raise PermissionDenied
    news_form, event_form = NewsForm(prefix="news"), EventForm(prefix="event")
    if request.method == "POST":
        action = request.POST.get("action", "")
        try:
            if action == "news":
                news_form = NewsForm(request.POST, request.FILES, prefix="news")
                if news_form.is_valid():
                    d = news_form.cleaned_data
                    published = posts.add_news(
                        actor=request.user,
                        tenant=tenant,
                        title=d["title"],
                        text=d["text"],
                        summary=d["summary"],
                        on=d["on"],
                        photo=d["photo"],
                    )
                    _done(request, published, _("News published on the website."))
                    return redirect(request_tenant_reverse(request, "tenant:news"))
            elif action == "event":
                event_form = EventForm(request.POST, request.FILES, prefix="event")
                if event_form.is_valid():
                    d = event_form.cleaned_data
                    published = posts.add_event(
                        actor=request.user,
                        tenant=tenant,
                        title=d["title"],
                        day=d["day"],
                        starts_at=d["starts_at"],
                        ends_at=d["ends_at"],
                        location=d["location"],
                        summary=d["summary"],
                        text=d["text"],
                        photo=d["photo"],
                    )
                    _done(request, published, _("Event added to the website."))
                    return redirect(request_tenant_reverse(request, "tenant:news"))
            elif action == "publish":
                posts.publish(actor=request.user, tenant=tenant, page_id=int(request.POST["page"]))
                messages.success(request, _("Published."))
                return redirect(request_tenant_reverse(request, "tenant:news"))
            elif action == "delete":
                posts.delete(actor=request.user, tenant=tenant, page_id=int(request.POST["page"]))
                messages.success(request, _("Removed from the website."))
                return redirect(request_tenant_reverse(request, "tenant:news"))
            else:
                raise ValidationError(_("Unknown action."))
        except ValidationError as exc:
            if action not in ("news", "event"):
                for message in exc.messages:
                    messages.error(request, message)
                return redirect(request_tenant_reverse(request, "tenant:news"))
            target = event_form if action == "event" else news_form
            for message in exc.messages:
                target.add_error(None, message)
        except (KeyError, ValueError):
            messages.error(request, _("Unknown action."))
            return redirect(request_tenant_reverse(request, "tenant:news"))

    return render(
        request,
        "console/mutt_news.html",
        {
            "nav": "news",
            "news_form": news_form,
            "event_form": event_form,
            "news": posts.list_news(tenant),
            "events": posts.list_events(tenant),
            "can_publish": media.can_publish(request.user, tenant),
            "open": request.POST.get("action", "") if request.method == "POST" else "",
        },
    )


def _media_tenant(request: HttpRequest, *, publish: bool = False) -> Any:
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        raise Http404
    check = media.can_publish if publish else media.can_edit
    if not request.user.is_authenticated or not check(request.user, tenant):
        raise PermissionDenied
    return tenant


@require_http_methods(["GET", "POST"])
def design_page(request: HttpRequest) -> HttpResponse:
    from .models import Palette, SiteTemplate, TenantSite

    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    tenant = _media_tenant(request, publish=True)
    if request.method == "POST":
        try:
            media.set_design(
                actor=request.user,
                tenant=tenant,
                template=request.POST.get("template", ""),
                palette=request.POST.get("palette", ""),
            )
            messages.success(request, _("The new design is live on your website."))
        except ValidationError as exc:
            for message in exc.messages:
                messages.error(request, message)
        return redirect(request_tenant_reverse(request, "tenant:design"))
    home = TenantSite.objects.get(tenant=tenant).home_page.specific
    return render(
        request,
        "console/mutt_design.html",
        {
            "nav": "design",
            "home": home,
            "templates": SiteTemplate.choices,
            "palettes": Palette.choices,
            "preview_url": request_tenant_reverse(request, "tenant:design_preview"),
        },
    )


@xframe_options_sameorigin
def design_preview(request: HttpRequest) -> HttpResponse:
    """The mutt's real home page in another template/palette (nothing is saved)."""
    from django.conf import settings

    from .models import Palette, SiteTemplate, TenantSite
    from .sitevm import build_from_home

    tenant = _media_tenant(request, publish=True)
    home = TenantSite.objects.get(tenant=tenant).home_page.specific
    site = build_from_home(home, request)
    template = request.GET.get("template", "")
    palette = request.GET.get("palette", "")
    if template in SiteTemplate.values:
        site["template"] = template.lower()
    if palette in Palette.values:
        site["palette"] = palette.lower()
    site["preview"] = True
    response = render(request, "sites/home.html", {"site": site, "is_home": True})
    response["Content-Security-Policy"] = settings.CONTENT_SECURITY_POLICY.replace(
        "frame-ancestors 'none'", "frame-ancestors 'self'"
    )
    response["Cache-Control"] = "private, no-store"
    return response

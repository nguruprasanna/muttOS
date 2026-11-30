"""Studio workflows. Platform-team only; every material action is audited."""

from __future__ import annotations

from datetime import date, time
from typing import Any

from django.db import transaction
from django.utils import timezone
from django.utils.html import escape

from apps.audit import service as audit
from apps.identity.permissions import require_platform_capability
from apps.identity.roles import PlatformCapability
from apps.tenants import services as tenant_services
from apps.tenants.models import Tenant

from .models import MessageRole, MessageStatus, SiteOption, StudioMessage, StudioProject


def _home(tenant: Tenant) -> Any:
    from apps.cms.models import TenantSite

    return TenantSite.objects.get(tenant=tenant).home_page.specific


def project_for(tenant: Tenant, actor: Any = None) -> StudioProject:
    project, _ = StudioProject.objects.get_or_create(tenant=tenant, defaults={"created_by": actor})
    return project


# --- Add a mutt ---------------------------------------------------------------------------


@transaction.atomic
def add_mutt(
    *,
    actor: Any,
    name: str,
    slug: str,
    locality: str,
    state: str,
    default_language: str,
    tradition: str = "",
    brief: str = "",
    address: str = "",
    phone: str = "",
) -> Tenant:
    """The platform team adds a mutt (self-registration comes later). The mutt starts
    as a DRAFT with its website skeleton; the first AI draft is requested at once."""
    require_platform_capability(actor, PlatformCapability.ADD_TENANTS)
    tenant = tenant_services.register_tenant(
        registrant=actor,
        name=name,
        slug=slug,
        locality=locality,
        state=state,
        tradition=tradition,
        default_language=default_language,
        make_registrant_owner=False,
    )
    home = _home(tenant)
    home.address, home.phone = address.strip(), phone.strip()
    home.save_revision(log_action=False).publish(log_action=False)
    project = StudioProject.objects.create(tenant=tenant, brief=brief.strip(), created_by=actor)
    audit.record("studio.mutt_added", tenant=tenant, actor=actor, metadata={"slug": slug})
    ask(project=project, actor=actor, instruction="Create the first four website options.")
    return tenant


# --- Chat ---------------------------------------------------------------------------------


def facts_for(project: StudioProject) -> dict[str, Any]:
    """Only PUBLIC website facts go to the AI – never devotee, finance or private data."""
    from apps.cms.models import BlogPage, EventPage

    tenant = project.tenant
    home = _home(tenant)
    return {
        "name": tenant.name,
        "place": f"{tenant.locality}, {tenant.state}",
        "tradition": tenant.tradition,
        "main_language": tenant.default_language,
        "brief": project.brief,
        "public_address": home.address,
        "public_phone": home.phone,
        "current_timings": [
            {
                "label": b.value["label"],
                "opens": str(b.value["opens"])[:5],
                "closes": str(b.value["closes"])[:5],
            }
            for b in home.timings
        ],
        "next_important_day": (
            {"title": home.important_day_title, "date": str(home.important_day_date or "")}
            if home.important_day_title
            else None
        ),
        "upcoming_events": list(
            EventPage.objects.live()
            .descendant_of(home)
            .filter(start__gte=timezone.now())
            .values_list("title", flat=True)[:5]
        ),
        "recent_news": list(
            BlogPage.objects.live().descendant_of(home).values_list("title", flat=True)[:5]
        ),
        "has_photos": bool(home.hero_image_id),
    }


def latest_result(project: StudioProject) -> dict[str, Any] | None:
    message = (
        project.messages.filter(
            role=MessageRole.AI, status=MessageStatus.DONE, result__isnull=False
        )
        .order_by("-created_at")
        .first()
    )
    return message.result if message else None


def ask(*, project: StudioProject, actor: Any, instruction: str) -> StudioMessage:
    require_platform_capability(actor, PlatformCapability.USE_STUDIO)
    if project.messages.filter(status=MessageStatus.PENDING).exists():
        raise ValueError("The AI is still working on the previous request.")
    StudioMessage.objects.create(
        project=project, role=MessageRole.TEAM, text=instruction.strip()[:4000], author=actor
    )
    pending = StudioMessage.objects.create(
        project=project, role=MessageRole.AI, status=MessageStatus.PENDING
    )
    from .tasks import generate_options

    transaction.on_commit(lambda: generate_options.delay(message_id=str(pending.pk)))
    return pending


def _audience(message: StudioMessage) -> str:
    """Whose API key pays: the platform team's, or (later) the mutt's own studio key."""
    from apps.identity.permissions import has_platform_capability

    author = (
        message.project.messages.filter(
            role=MessageRole.TEAM, created_at__lte=message.created_at, author__isnull=False
        )
        .order_by("-created_at")
        .first()
    )
    if author and has_platform_capability(author.author, PlatformCapability.USE_STUDIO):
        return "team"
    return "mutt"


def run_generation(message: StudioMessage) -> None:
    from . import ai

    project = message.project
    team_messages = project.messages.filter(created_at__lte=message.created_at)
    history = [
        {"role": "Team" if m.role == MessageRole.TEAM else "AI", "text": m.text}
        for m in team_messages.exclude(pk=message.pk)
        if m.text
    ]
    instruction = next(
        (m.text for m in reversed(list(team_messages)) if m.role == MessageRole.TEAM), ""
    )
    current = latest_result(project)
    try:
        generation = ai.generate(
            facts=facts_for(project),
            current=current["content"] if current else None,
            history=history[:-1],
            instruction=instruction,
            audience=_audience(message),
        )
    except ai.GenerationError as exc:
        message.status, message.error = MessageStatus.FAILED, str(exc)[:200]
        message.save(update_fields=["status", "error"])
        return
    with transaction.atomic():
        result = generation.result
        message.result = result
        message.text = result.get("reply", "")
        message.engine = generation.engine[:40]
        message.input_tokens, message.output_tokens = (
            generation.input_tokens,
            generation.output_tokens,
        )
        message.status = MessageStatus.DONE
        message.save()
        for position, option in enumerate(result["options"]):
            SiteOption.objects.create(
                message=message,
                position=position,
                template=option["template"],
                palette=option["palette"],
                name=str(option.get("name", ""))[:80],
                spec={"content": result["content"], "option": option},
            )
        audit.record(
            "studio.generated",
            tenant=project.tenant,
            metadata={
                "engine": message.engine,
                "input_tokens": message.input_tokens,
                "output_tokens": message.output_tokens,
            },
        )


# --- Apply --------------------------------------------------------------------------------


def _time(value: str) -> time | None:
    try:
        hours, minutes = value.split(":")[:2]
        return time(int(hours), int(minutes))
    except (ValueError, AttributeError):
        return None


@transaction.atomic
def apply_option(*, option: SiteOption, actor: Any, publish: bool) -> None:
    """Write an option into the mutt's Wagtail pages (a new revision; history kept).
    `publish` makes the revision live; the site itself is only public once the mutt is
    verified and its website is switched on."""
    from apps.cms.models import AboutPage, EventIndexPage

    require_platform_capability(actor, PlatformCapability.USE_STUDIO)
    tenant = option.message.project.tenant
    content, design = option.spec["content"], option.spec["option"]
    home = _home(tenant)
    home.site_template, home.palette = design["template"], design["palette"]
    home.hero_headline = (design.get("headline") or "")[:140]
    home.hero_subheadline = (design.get("subheadline") or "")[:240]
    home.tagline = (content.get("tagline") or home.tagline)[:200]
    home.welcome_title = (content.get("welcome_title") or "")[:120]
    home.welcome_text = content.get("welcome_text") or ""
    home.about_summary = "\n\n".join(content.get("about_paragraphs") or [])
    home.highlights = [
        (
            "card",
            {
                "icon": h.get("icon", "")[:4],
                "title": h.get("title", "")[:80],
                "text": h.get("text", "")[:300],
                "link": None,
            },
        )
        for h in content.get("highlights") or []
    ]
    home.cta_title = (content.get("cta_title") or "")[:120]
    home.cta_text = (content.get("cta_text") or "")[:300]
    home.cta_label = (content.get("cta_label") or "")[:40]
    home.cta_page = home.get_children().type(EventIndexPage).first()
    home.section_order = design.get("section_order") or []
    timings = [
        t
        for t in content.get("timings") or []
        if _time(t.get("opens", "")) and _time(t.get("closes", ""))
    ]
    if timings:
        home.timings = [
            (
                "timing",
                {
                    "label": t["label"][:80],
                    "opens": _time(t["opens"]),
                    "closes": _time(t["closes"]),
                    "note": t.get("note", "")[:120],
                },
            )
            for t in timings
        ]
    day = next(iter(content.get("important_days") or []), None)
    if day and day.get("title"):
        home.important_day_title = day["title"][:120]
        try:
            home.important_day_date = date.fromisoformat(day.get("date") or "")
        except ValueError:
            home.important_day_date = None
    revision = home.save_revision(user=actor, log_action=True)
    # Authorized above by platform.use_studio; the platform team holds no per-mutt Wagtail
    # groups, so Wagtail's own page-permission check is skipped (the user is still recorded).
    if publish:
        revision.publish(user=actor, skip_permission_checks=True)
    about = AboutPage.objects.child_of(home).first()
    if about is not None and content.get("about_paragraphs"):
        # AI text is plain text: escape it before it becomes rich text.
        about.body = [
            ("paragraph", "".join(f"<p>{escape(p)}</p>" for p in content["about_paragraphs"]))
        ]
        about_revision = about.save_revision(user=actor, log_action=True)
        if publish:
            about_revision.publish(user=actor, skip_permission_checks=True)
    option.applied_at, option.applied_by = timezone.now(), actor
    option.save(update_fields=["applied_at", "applied_by"])
    audit.record(
        "studio.applied",
        tenant=tenant,
        actor=actor,
        metadata={
            "template": design["template"],
            "palette": design["palette"],
            "published": publish,
        },
    )

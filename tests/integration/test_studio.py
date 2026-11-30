"""AI Website Studio and platform console."""

from types import SimpleNamespace

import pytest

from apps.audit.models import AuditEvent
from apps.cms.models import AboutPage, TenantSite
from apps.identity.roles import PlatformRole, Role
from apps.studio import ai
from apps.studio.models import MessageStatus, SiteOption, StudioMessage
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant, TenantStatus
from tests.factories import add_member, login, make_cms_tenant, make_user

BRIEF = (
    "Small Rayaru mutt near 8th Cross. Daily pooja 6:30-12:00 and 5:30-8:30. "
    "Annadana every Thursday, bhajans on Saturday, Aradhana in August."
)


@pytest.fixture
def team_member(db):  # type: ignore[no-untyped-def]
    return make_user("builder@team.example.test", platform_role=PlatformRole.PLATFORM_TEAM)


def add_mutt(client, django_capture_on_commit_callbacks, **extra):  # type: ignore[no-untyped-def]
    data = {
        "name": "Sample Studio Mutt",
        "locality": "Malleswaram",
        "state": "Karnataka",
        "slug": "",
        "default_language": "en",
        "tradition": "Madhva",
        "brief": BRIEF,
        "address": "8th Cross (sample)",
        "phone": "",
        **extra,
    }
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post("/studio/mutts/new/", data)
    tenant = Tenant.objects.get(name=data["name"])
    return response, tenant


def test_team_adds_mutt_and_gets_four_distinct_designs(
    client, team_member, django_capture_on_commit_callbacks
) -> None:  # type: ignore[no-untyped-def]
    login(client, team_member)
    response, tenant = add_mutt(client, django_capture_on_commit_callbacks)
    assert response.status_code == 302 and response.url == f"/studio/mutts/{tenant.pk}/"
    assert tenant.status == TenantStatus.DRAFT
    ai_message = StudioMessage.objects.get(project__tenant=tenant, role="AI")
    assert ai_message.status == MessageStatus.DONE and ai_message.engine == "starter"
    options = list(SiteOption.objects.filter(message=ai_message))
    assert sorted(o.template for o in options) == ["DIVYA", "PARAMPARA", "SHANTI", "UTSAVA"]
    content = options[0].spec["content"]
    assert [t["opens"] for t in content["timings"]] == ["06:30", "17:30"]  # read from the brief
    assert {h["title"] for h in content["highlights"]} >= {"Annadana", "Bhajans", "Aradhana"}
    page = client.get(f"/studio/mutts/{tenant.pk}/").content.decode()
    assert page.count('class="panel option') == 4


def test_preview_renders_the_option_and_is_frameable_only_by_us(
    client, team_member, django_capture_on_commit_callbacks
) -> None:  # type: ignore[no-untyped-def]
    login(client, team_member)
    _, tenant = add_mutt(client, django_capture_on_commit_callbacks)
    option = SiteOption.objects.get(message__project__tenant=tenant, template="PARAMPARA")
    response = client.get(f"/studio/options/{option.pk}/preview/")
    html = response.content.decode()
    assert response.status_code == 200 and 'data-template="parampara"' in html
    assert "Studio preview" in html
    assert response["X-Frame-Options"] == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in response["Content-Security-Policy"]
    assert (
        TenantSite.objects.get(tenant=tenant).home_page.specific.site_template == "DIVYA"
    )  # untouched


def test_apply_writes_the_design_into_the_site(
    client, team_member, django_capture_on_commit_callbacks
) -> None:  # type: ignore[no-untyped-def]
    login(client, team_member)
    _, tenant = add_mutt(client, django_capture_on_commit_callbacks)
    option = SiteOption.objects.get(message__project__tenant=tenant, template="UTSAVA")
    response = client.post(f"/studio/options/{option.pk}/apply/", {"publish": "1"})
    assert response.status_code == 302, response.content[:3000]
    home = TenantSite.objects.get(tenant=tenant).home_page.specific
    assert home.site_template == "UTSAVA" and home.palette == option.palette
    assert home.hero_headline == option.spec["option"]["headline"]
    assert len(home.highlights) >= 3 and len(home.timings) == 2
    assert home.section_order == option.spec["option"]["section_order"]
    assert AboutPage.objects.child_of(home).get().live
    option.refresh_from_db()
    assert option.applied_at is not None
    with tenant_context(tenant):
        assert AuditEvent.objects.filter(action="studio.applied").exists()


def test_refining_in_chat_changes_the_designs(
    client, team_member, django_capture_on_commit_callbacks
) -> None:  # type: ignore[no-untyped-def]
    login(client, team_member)
    _, tenant = add_mutt(client, django_capture_on_commit_callbacks)
    with django_capture_on_commit_callbacks(execute=True):
        client.post(
            f"/studio/mutts/{tenant.pk}/ask/", {"instruction": "Make it festive, in green colours"}
        )
    latest = StudioMessage.objects.filter(project__tenant=tenant, role="AI").last()
    first = latest.options.get(position=0)
    assert first.template == "UTSAVA" and first.palette == "TULASI"


def test_only_one_request_at_a_time(client, team_member) -> None:  # type: ignore[no-untyped-def]
    from apps.studio import services

    tenant, _ = make_cms_tenant("busy-mutt", name="Busy", owner_email="o@busy.example.test")
    project = services.project_for(tenant, team_member)
    services.ask(project=project, actor=team_member, instruction="first")  # never processed
    with pytest.raises(ValueError):
        services.ask(project=project, actor=team_member, instruction="second")


@pytest.mark.parametrize("url", ["/studio/", "/studio/mutts/", "/studio/mutts/new/"])
def test_studio_is_for_the_platform_team_only(client, db, url) -> None:  # type: ignore[no-untyped-def]
    assert client.get(url).status_code == 302  # anonymous → sign in
    tenant, owner = make_cms_tenant("own-mutt", name="Own", owner_email="o@own.example.test")
    login(client, owner)
    assert client.get(url).status_code == 403  # a mutt owner is not platform staff
    login(client, make_user("fv@example.test", platform_role=PlatformRole.FIELD_VOLUNTEER))
    assert client.get(url).status_code == 403


def test_team_role_limits(client, team_member) -> None:  # type: ignore[no-untyped-def]
    login(client, team_member)
    assert client.get("/studio/").status_code == 200
    assert client.get("/studio/team/").status_code == 403
    assert client.get("/platform/verification/").status_code == 403
    assert client.get("/platform/plans/").status_code == 403


def test_admin_manages_team(client, platform_admin) -> None:  # type: ignore[no-untyped-def]
    login(client, platform_admin)
    client.post(
        "/studio/team/",
        {"email": "New.Person@Example.test", "name": "New", "role": PlatformRole.PLATFORM_TEAM},
    )
    from apps.identity.models import User

    member = User.objects.get(email="new.person@example.test")
    assert member.platform_role == PlatformRole.PLATFORM_TEAM
    client.post("/studio/team/", {"remove": str(member.pk)})
    member.refresh_from_db()
    assert member.platform_role == ""
    assert client.post("/studio/team/", {"remove": str(platform_admin.pk)}).status_code == 403


def test_only_public_facts_are_sent_to_the_ai(team_member) -> None:  # type: ignore[no-untyped-def]
    from apps.onboarding import services as onboarding
    from apps.studio import services

    owner = make_user("secret-owner@example.test")
    tenant = onboarding.register_self(
        user=owner,
        data={
            "name": "Private Data Mutt",
            "slug": "private-mutt",
            "locality": "L",
            "state": "Goa",
            "default_language": "en",
            "representative_name": "Very Private Person",
            "contact_phone": "9845099999",
            "contact_email": "private@example.test",
        },
    )
    add_member(tenant, make_user("staff@example.test"), Role.FINANCE_OPERATOR)
    facts = services.facts_for(services.project_for(tenant, team_member))
    dumped = str(facts)
    for secret in (
        "Very Private Person",
        "9845099999",
        "private@example.test",
        "secret-owner",
        "staff@example.test",
    ):
        assert secret not in dumped


# --- Claude engine (stubbed client – no real API calls) ----------------------------------


def _result(**overrides):  # type: ignore[no-untyped-def]
    content = ai.SiteContent(
        tagline="t",
        welcome_title="w",
        welcome_text="x",
        about_paragraphs=["a"],
        highlights=[],
        timings=[],
        important_days=[],
        cta_title="c",
        cta_text="",
        cta_label="go",
    )
    options = [
        ai.DesignOption(
            template=t,
            palette="SAFFRON",
            name=t,
            headline="h",
            subheadline="s",
            rationale="r",
            section_order=["about"],
        )
        for t in ("DIVYA", "DIVYA", "SHANTI")
    ]  # duplicate + missing on purpose
    return ai.StudioResult(
        reply="done", facts_to_confirm=["timings?"], content=content, options=options, **overrides
    )


@pytest.fixture
def fake_claude(monkeypatch, settings):  # type: ignore[no-untyped-def]
    settings.STUDIO_AI_ENGINE = "claude"
    settings.ANTHROPIC_API_KEY = "test-shared-key"
    calls = {}

    class Messages:
        def parse(self, **kwargs):  # type: ignore[no-untyped-def]
            calls.update(kwargs)
            return calls.get("_response") or SimpleNamespace(
                stop_reason="end_turn",
                parsed_output=_result(),
                model="claude-opus-5-5",
                usage=SimpleNamespace(input_tokens=1200, output_tokens=900),
            )

    class Client:
        def __init__(self, **kwargs):  # type: ignore[no-untyped-def]
            calls["_api_key"] = kwargs.get("api_key")
            self.beta = SimpleNamespace(messages=Messages())

    import anthropic

    monkeypatch.setattr(anthropic, "Anthropic", Client)
    return calls


def test_claude_request_shape_and_normalisation(fake_claude) -> None:  # type: ignore[no-untyped-def]
    generation = ai.generate(facts={"name": "M"}, current=None, history=[], instruction="go")
    assert fake_claude["model"] == "claude-opus-5-5"
    assert fake_claude["output_format"] is ai.StudioResult
    assert fake_claude["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in fake_claude["betas"]
    assert fake_claude["output_config"] == {"effort": "medium"}
    assert fake_claude["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "Never invent dates" in fake_claude["system"][0]["text"]
    templates = [o["template"] for o in generation.result["options"]]
    assert sorted(templates) == ["DIVYA", "PARAMPARA", "SHANTI", "UTSAVA"]
    assert generation.input_tokens == 1200 and generation.engine == "claude-opus-5-5"


def test_claude_refusal_becomes_a_friendly_failure(fake_claude, team_member) -> None:  # type: ignore[no-untyped-def]
    from apps.studio import services

    fake_claude["_response"] = SimpleNamespace(
        stop_reason="refusal", parsed_output=None, model="x", usage=None
    )
    tenant, _ = make_cms_tenant("refuse-mutt", name="R", owner_email="o@r.example.test")
    project = services.project_for(tenant, team_member)
    message = services.ask(project=project, actor=team_member, instruction="go")
    services.run_generation(message)
    message.refresh_from_db()
    assert message.status == MessageStatus.FAILED and "declined" in message.error
    assert not message.options.exists()


def test_team_and_mutt_generations_use_separate_api_keys(fake_claude, settings) -> None:  # type: ignore[no-untyped-def]
    ai.generate(facts={}, current=None, history=[], instruction="go", audience="team")
    assert fake_claude["_api_key"] == "test-shared-key"  # falls back to ANTHROPIC_API_KEY
    settings.STUDIO_AI_TEAM_API_KEY = "team-key"
    settings.STUDIO_AI_MUTT_API_KEY = "mutt-key"
    ai.generate(facts={}, current=None, history=[], instruction="go", audience="team")
    assert fake_claude["_api_key"] == "team-key"
    ai.generate(facts={}, current=None, history=[], instruction="go", audience="mutt")
    assert fake_claude["_api_key"] == "mutt-key"


def test_missing_api_key_is_a_clear_failure(fake_claude, settings) -> None:  # type: ignore[no-untyped-def]
    settings.ANTHROPIC_API_KEY = ""
    with pytest.raises(ai.GenerationError, match="No Anthropic API key"):
        ai.generate(facts={}, current=None, history=[], instruction="go", audience="mutt")


def test_team_requests_are_billed_to_the_team_key(fake_claude, settings, team_member) -> None:  # type: ignore[no-untyped-def]
    from apps.studio import services

    settings.STUDIO_AI_TEAM_API_KEY = "team-key"
    tenant, _ = make_cms_tenant("key-mutt", name="K", owner_email="o@k.example.test")
    project = services.project_for(tenant, team_member)
    message = services.ask(project=project, actor=team_member, instruction="go")
    services.run_generation(message)
    assert fake_claude["_api_key"] == "team-key"


def test_ai_text_is_escaped_before_it_becomes_page_html(fake_claude, team_member) -> None:  # type: ignore[no-untyped-def]
    from apps.studio import services

    result = _result()
    result.content.about_paragraphs = ['<script>alert("x")</script>Hello & welcome']
    fake_claude["_response"] = SimpleNamespace(
        stop_reason="end_turn",
        parsed_output=result,
        model="claude-opus-5-5",
        usage=SimpleNamespace(input_tokens=1, output_tokens=1),
    )
    tenant, _ = make_cms_tenant("xss-mutt", name="X", owner_email="o@x.example.test")
    project = services.project_for(tenant, team_member)
    message = services.ask(project=project, actor=team_member, instruction="go")
    services.run_generation(message)
    option = SiteOption.objects.filter(message__project=project).first()
    services.apply_option(option=option, actor=team_member, publish=True)
    about = AboutPage.objects.child_of(TenantSite.objects.get(tenant=tenant).home_page).get()
    html = str(about.body[0].value)
    assert "<script>" not in html and "&lt;script&gt;" in html

"""Fictional development data. Never real devotees, institutions or credentials.

Everything is created through the domain services, so seeding also exercises the
same authorization, state machine and audit paths as production.
"""

from datetime import time, timedelta
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.cms.permissions import sync_all_cms_groups
from apps.cms.provisioning import ensure_cms_bootstrap, provision_tenant_cms
from apps.identity import services as membership_services
from apps.identity.models import User
from apps.identity.roles import PlatformRole, Role
from apps.onboarding import services as onboarding_services
from apps.tenants import services as tenant_services
from apps.tenants.models import Tenant

DOMAIN = "example.test"  # reserved TLD: can never be a real mailbox

TENANTS: list[dict[str, Any]] = [
    {
        "slug": "sample-bengaluru",
        "name": "Rayaru Mutt – Sample Bengaluru",
        "locality": "Jayanagar (sample)",
        "state": "Karnataka",
        "tradition": "Madhva",
        "language": "kn",
        "target": "PUBLISHED",
    },
    {
        "slug": "sample-chennai",
        "name": "Rayaru Mutt – Sample Chennai",
        "locality": "Mylapore (sample)",
        "state": "Tamil Nadu",
        "tradition": "Madhva",
        "language": "ta",
        "target": "UNDER_REVIEW",
    },
    {
        "slug": "sample-udupi",
        "name": "Generic Hindu Mutt – Sample Udupi",
        "locality": "Car Street (sample)",
        "state": "Karnataka",
        "tradition": "",
        "language": "kn",
        "target": "DRAFT",
    },
]

STAFF_ROLES = [
    Role.TENANT_MANAGER,
    Role.CONTENT_EDITOR,
    Role.SEVA_OPERATOR,
    Role.FINANCE_OPERATOR,
    Role.FINANCE_APPROVER,
    Role.AUDITOR,
    Role.VOLUNTEER_COORDINATOR,
    Role.GRIEVANCE_OFFICER,
]


def _user(email: str, name: str, **extra: Any) -> User:
    user = User.objects.filter(email=email).first()
    return user or User.objects.create_user(email=email, first_name=name, **extra)


class Command(BaseCommand):
    help = "Load fictional development tenants, users and roles (idempotent)."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--force",
            action="store_true",
            help="Allow running when DEBUG is off (never in production).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        if not settings.DEBUG and not options["force"]:
            raise CommandError("seed_dev only runs with DEBUG=True (use --force for CI).")

        with transaction.atomic():
            ensure_cms_bootstrap()
            admin = _user(
                f"platform-admin@{DOMAIN}",
                "Platform Admin (sample)",
                platform_role=PlatformRole.PLATFORM_ADMIN,
            )
            _user(
                f"team@{DOMAIN}", "Website Team (sample)", platform_role=PlatformRole.PLATFORM_TEAM
            )
            volunteer = _user(
                f"field-volunteer@{DOMAIN}",
                "Field Volunteer (sample)",
                platform_role=PlatformRole.FIELD_VOLUNTEER,
            )

            for spec in TENANTS:
                existing = Tenant.objects.filter(primary_slug=spec["slug"]).first()
                if existing is not None:
                    # Upgrade data seeded by older versions (CMS site, Wagtail groups).
                    provision_tenant_cms(existing)
                    sync_all_cms_groups(existing)
                    if spec["target"] == "PUBLISHED":
                        _showcase(existing, layout="FESTIVAL", theme="SAFFRON")
                    self.stdout.write(f"  exists: {spec['slug']}")
                    continue
                owner = _user(f"owner@{spec['slug']}.{DOMAIN}", f"Owner – {spec['slug']}")
                tenant = onboarding_services.register_self(
                    user=owner,
                    data={
                        "name": spec["name"],
                        "slug": spec["slug"],
                        "locality": spec["locality"],
                        "state": spec["state"],
                        "tradition": spec["tradition"],
                        "default_language": spec["language"],
                        "representative_name": f"Owner – {spec['slug']}",
                        "representative_role": "Trustee (sample)",
                        "contact_phone": "+919800000001",
                        "contact_email": f"office@{spec['slug']}.{DOMAIN}",
                    },
                )
                for role in STAFF_ROLES:
                    staff = _user(
                        f"{role.lower().replace('_', '-')}@{spec['slug']}.{DOMAIN}",
                        f"{role.label} – {spec['slug']}",
                    )
                    membership_services.grant_role(
                        actor=owner, tenant=tenant, user=staff, role=role
                    )

                if spec["target"] in ("UNDER_REVIEW", "PUBLISHED"):
                    tenant_services.submit_for_verification(tenant, actor=owner)
                    tenant_services.start_review(tenant, actor=admin)
                if spec["target"] == "PUBLISHED":
                    tenant_services.verify(tenant, actor=admin)
                    tenant_services.set_publication(tenant, actor=owner, published=True)
                    _sample_content(tenant)
                    _showcase(tenant, layout="FESTIVAL", theme="SAFFRON")
                self.stdout.write(
                    self.style.SUCCESS(f"  created: {spec['slug']} ({spec['target']})")
                )

            if not Tenant.objects.filter(primary_slug="sample-mysuru").exists():
                onboarding_services.register_by_field_volunteer(
                    volunteer=volunteer,
                    data={
                        "name": "Rayaru Mutt – Sample Mysuru",
                        "slug": "sample-mysuru",
                        "locality": "Agrahara (sample)",
                        "state": "Karnataka",
                        "default_language": "kn",
                        "representative_name": "Sample Archaka",
                        "representative_role": "Archaka",
                        "contact_phone": "+919800000002",
                        "latitude": Decimal("12.300000"),
                        "longitude": Decimal("76.650000"),
                        "field_notes": "Fictional field visit for development.",
                    },
                )
                self.stdout.write(self.style.SUCCESS("  created: sample-mysuru (field, DRAFT)"))

        self.stdout.write(
            "Sign in at /accounts/login/ with e.g. owner@sample-bengaluru.example.test; "
            "the code arrives in Mailpit (http://localhost:8025)."
        )


def _sample_content(tenant: Tenant) -> None:
    """Fictional website content so the published sample site looks real."""
    from apps.cms.models import BlogIndexPage, BlogPage, EventPage, TenantSite

    home = TenantSite.objects.get(tenant=tenant).home_page
    home.tagline = "Sample welcome line – fictional development data"
    home.important_day_title = "Aradhana Mahotsava (sample)"
    home.important_day_date = timezone.localdate() + timedelta(days=20)
    home.announcement = "<p>Annadana every Thursday after the noon pooja (sample).</p>"
    home.timings = [
        (
            "timing",
            {"label": "Morning darshan", "opens": time(6, 0), "closes": time(12, 30), "note": ""},
        ),
        (
            "timing",
            {
                "label": "Evening darshan",
                "opens": time(17, 0),
                "closes": time(20, 30),
                "note": "Closed during eclipses",
            },
        ),
    ]
    home.phone = "+919800000001"
    home.map_url = "https://www.openstreetmap.org/"
    home.save_revision(log_action=False).publish(log_action=False)

    events = home.get_children().type(EventIndexPage).first().specific
    event = EventPage(
        title="Rathotsava (sample)",
        slug="rathotsava",
        start=timezone.now() + timedelta(days=10),
        location="Mutt courtyard",
        summary="Fictional event for development.",
    )
    events.add_child(instance=event)
    event.save_revision(log_action=False).publish(log_action=False)

    news = home.get_children().type(BlogIndexPage).first().specific
    post = BlogPage(
        title="Renovation of the prakara begins (sample)",
        slug="renovation",
        intro="Fictional news item for development.",
        body=[("paragraph", "<p>This is sample content.</p>")],
    )
    news.add_child(instance=post)
    post.save_revision(log_action=False).publish(log_action=False)


from apps.cms.models import BlogIndexPage, EventIndexPage  # noqa: E402


def _showcase(tenant: Tenant, *, layout: str, theme: str) -> None:
    """Idempotently give the sample site photos, a design, and home-page sections."""
    from django.core.files.base import ContentFile

    from apps.cms.models import BlogPage, GalleryImage, GalleryPage, TenantImage, TenantSite

    from ._sample_images import sample_photo

    site = TenantSite.objects.get(tenant=tenant)
    home = site.home_page.specific
    _sample_story(home)
    home = TenantSite.objects.get(tenant=tenant).home_page.specific
    if home.hero_image_id:
        return
    titles = [
        "Gopuram at sunrise",
        "Evening deepa",
        "Utsava procession",
        "Annadana hall",
        "Tulasi brindavana",
        "Festival lamps",
    ]
    images = [
        TenantImage.objects.create(
            title=f"{title} (sample)",
            collection=site.collection,
            file=ContentFile(sample_photo(i, title), name=f"sample-{i}.jpg"),
        )
        for i, title in enumerate(titles)
    ]
    for image in images:
        image._set_image_file_metadata()
        image.save()

    gallery = home.get_children().type(GalleryPage).first().specific
    gallery.intro = "<p>Moments from the mutt (fictional sample photos).</p>"
    gallery.gallery_images.all().delete()
    for i, image in enumerate(images):
        gallery.gallery_images.add(GalleryImage(image=image, caption=image.title, sort_order=i))
    gallery.save_revision(log_action=False).publish(log_action=False)

    news = home.get_children().type(BlogIndexPage).first()
    for post in BlogPage.objects.child_of(news):
        post.feed_image = images[3]
        post.save_revision(log_action=False).publish(log_action=False)

    home.hero_image = images[0]
    home.save_revision(log_action=False).publish(log_action=False)


def _sample_story(home: Any) -> None:
    """Website words for the sample mutt (fictional). Only fills empty fields."""
    if home.hero_headline:
        return

    home.site_template, home.palette = "DIVYA", "SAFFRON"
    home.hero_headline = "Sri Raghavendra Swamy Mutt, Jayanagar"
    home.hero_subheadline = (
        "A home for devotion, learning and annadana in the heart of Bengaluru (sample)."
    )
    home.welcome_title = "Welcome, devotees"
    home.welcome_text = (
        "Join us for daily pooja, weekly parayana and the joy of shared "
        "prasada. Everyone is welcome."
    )
    home.about_summary = (
        "This is fictional sample text. The mutt serves devotees of Sri Raghavendra Swamy "
        "with daily abhisheka, alankara and mangalarati.\n\nVolunteers run annadana for "
        "visitors every Thursday, and children's classes in shlokas every weekend."
    )
    home.highlights = [
        (
            "card",
            {
                "icon": "🪔",
                "title": "Daily pooja",
                "text": "Abhisheka, alankara and mangalarati every morning and evening.",
                "link": None,
            },
        ),
        (
            "card",
            {
                "icon": "🍛",
                "title": "Annadana",
                "text": "Prasada for all devotees after the noon pooja on Thursdays.",
                "link": None,
            },
        ),
        (
            "card",
            {
                "icon": "📿",
                "title": "Parayana",
                "text": "Group recitation every Thursday evening – join in person.",
                "link": None,
            },
        ),
    ]
    home.cta_title = "Celebrate the Aradhana with us"
    home.cta_text = "Three days of pooja, bhajans and annadana. All devotees are welcome."
    home.cta_label = "See festivals"
    home.cta_page = home.get_children().type(EventIndexPage).first()
    home.section_order = [
        "highlights",
        "timings",
        "events",
        "about",
        "gallery",
        "news",
        "visit",
        "cta",
    ]
    home.body = []
    home.save_revision(log_action=False).publish(log_action=False)

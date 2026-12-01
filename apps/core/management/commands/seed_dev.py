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
                        _temple_sample(existing)
                        _payments_sample(existing)
                        _halls_sample(existing)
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
                    _temple_sample(tenant)
                    _payments_sample(tenant)
                    _halls_sample(tenant)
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

            _saligramam(admin, self.stdout)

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


# --- Showcase: Sri Raghavendra Swamy Mutt, Saligramam (Chennai) --------------------------
# Built by the platform team from PUBLIC listings only (address and history). Timings,
# phone and real photos are NOT published anywhere we could confirm, so the site says
# they are being confirmed, and the photos are clearly labelled illustrations until the
# mutt adds its own. Sign-in addresses use the reserved example.test domain.

SALIGRAMAM = {
    "slug": "saligramammutt",
    "name": "Sri Raghavendra Swamy Mutt, Saligramam",
    "locality": "Saligramam",
    "state": "Tamil Nadu",
    "tradition": "Madhva",
    "language": "en",
}


def _saligramam(admin: User, stdout: Any) -> None:
    from django.core.files.base import ContentFile

    from apps.cms.models import GalleryImage, GalleryPage, TenantImage, TenantSite

    from ._sample_images import sample_photo

    spec = SALIGRAMAM
    tenant = Tenant.objects.filter(primary_slug=spec["slug"]).first()
    if tenant is not None:
        stdout.write(f"  exists: {spec['slug']}")
        return
    owner = _user(f"owner@{spec['slug']}.{DOMAIN}", "Mutt Admin – Saligramam (sample)")
    tenant = onboarding_services.register_self(
        user=owner,
        data={
            "name": spec["name"],
            "slug": spec["slug"],
            "locality": spec["locality"],
            "state": spec["state"],
            "tradition": spec["tradition"],
            "default_language": spec["language"],
            "representative_name": "Mutt office (to be confirmed)",
            "representative_role": "Mutt office",
            "contact_phone": "+919800000003",
            "contact_email": f"office@{spec['slug']}.{DOMAIN}",
        },
    )
    editor = _user(f"editor@{spec['slug']}.{DOMAIN}", "Website Editor – Saligramam (sample)")
    membership_services.grant_role(
        actor=owner, tenant=tenant, user=editor, role=Role.CONTENT_EDITOR
    )
    tenant_services.submit_for_verification(tenant, actor=owner)
    tenant_services.start_review(tenant, actor=admin)
    tenant_services.verify(tenant, actor=admin)
    tenant_services.set_publication(tenant, actor=owner, published=True)

    site = TenantSite.objects.get(tenant=tenant)
    home = site.home_page.specific
    titles = ["Brindavanam at dusk", "Evening deepa", "Festival flowers", "Temple tank"]
    images = []
    for i, title in enumerate(titles):
        image = TenantImage.objects.create(
            title=f"{title} (illustration)",
            collection=site.collection,
            file=ContentFile(sample_photo(i, title), name=f"saligramam-{i}.jpg"),
        )
        image._set_image_file_metadata()
        image.save()
        images.append(image)

    home.hero_image = images[0]
    home.save_revision(log_action=False).publish(log_action=False)
    saligramam_story(home)

    gallery = GalleryPage.objects.child_of(home).first()
    if gallery is not None:
        gallery = gallery.specific
        gallery.intro = (
            "<p>Illustrations for now – the mutt's own photos and videos will appear here.</p>"
        )
        gallery.gallery_images = [
            GalleryImage(image=img, caption=img.title, sort_order=i) for i, img in enumerate(images)
        ]
        gallery.save_revision(log_action=False).publish(log_action=False)
    stdout.write("  created: saligramammutt (showcase, published)")


def saligramam_story(home: Any) -> None:
    """Website words for Saligramam, from the mutt's current public website
    (saligramammutt.srirayaru.com) and public listings. Timings and phone numbers are
    not published there, so they are left for the mutt office to confirm."""
    from apps.cms.models import AboutPage

    home.site_template, home.palette = "PARAMPARA", "KUMKUM"
    home.hero_headline = "Sri Raghavendra Swamy Mutt, Saligramam"
    home.hero_subheadline = (
        "The Mruthika Brindavanam of Sri Guru Raghavendra Swamy in Devaraja Nagar, Chennai, "
        "a place of prayer for devotees since 1975."
    )
    home.tagline = "Om Sri Raghavendraya Namaha"
    home.welcome_title = "Welcome to Rayara Mutt, Saligramam"
    home.welcome_text = (
        "Devotees of Sri Guru Raghavendra Swamy come here for darshan of the Brindavanam, "
        "for the daily sevas and for annadhana. Everyone is welcome."
    )
    about = [
        "The Mruthika Brindavanam at Saligramam was installed on 15 July 1975 by Sri Sri "
        "Vishwesha Theertha Sripadangalavaru, Peetadhipathi of Sri Pejawar Mutt, Udupi. The "
        "place was identified by Smt. Savithri Ammal, wife of Sri B. S. Srinivas Rao.",
        "In 1992 a Brindavanam of Sri Raghuttama Theertha was also installed here by Sri Sri "
        "Satyapramoda Theertha Sripadangalavaru of Sri Uttaradi Mutt.",
        "Daily sevas and annadhana are held at the mutt, and devotees support the care of "
        "cows through go-dhana.",
    ]
    home.about_summary = "\n\n".join(about)
    home.announcement = (
        "<p>Darshan timings and contact numbers will appear here once the mutt office "
        "confirms them.</p>"
    )
    card = lambda icon, title, text: (  # noqa: E731
        "card",
        {"icon": icon, "title": title, "text": text, "link": None},
    )
    home.highlights = [
        card(
            "🛕",
            "Two Brindavanams",
            "The Mruthika Brindavanam of Sri Raghavendra Swamy (1975) and the Brindavanam "
            "of Sri Raghuttama Theertha (1992).",
        ),
        card("🪔", "Daily sevas", "Pooja and sevas are offered at the mutt every day."),
        card("🍛", "Annadhana", "Prasada is shared with devotees as annadhana."),
        card("🐄", "Go samrakshana", "Devotees support the care of cows through go-dhana."),
    ]
    home.address = "No. 22, Sriramar Street, Devaraja Nagar\nSaligramam, Chennai 600093"
    home.map_url = (
        "https://www.google.com/maps/search/?api=1&query="
        "Sri+Raghavendra+Swamy+Mutt+Sriramar+Street+Saligramam+Chennai"
    )
    home.cta_title = "Visit the Brindavanam"
    home.cta_text = "Find us on Sriramar Street, Devaraja Nagar, Saligramam."
    home.cta_label = "About the mutt"
    home.cta_page = AboutPage.objects.child_of(home).first()
    home.section_order = ["highlights", "about", "gallery", "events", "news", "visit", "cta"]
    home.body = [
        ("quote", "Right knowledge is greater than any miracle. – Sri Raghavendra Swamy"),
    ]
    home.save_revision(log_action=False).publish(log_action=False)

    page = AboutPage.objects.child_of(home).first()
    if page is not None:
        page.body = [("paragraph", "".join(f"<p>{p}</p>" for p in about))]
        page.save_revision(log_action=False).publish(log_action=False)


def _sample_qr_png() -> bytes:
    """A placeholder picture clearly marked as NOT a payment QR code."""
    import io

    from PIL import Image, ImageDraw

    img = Image.new("RGB", (480, 480), "white")
    draw = ImageDraw.Draw(img)
    for i in range(0, 480, 40):  # a checker pattern, so it looks like a code
        for j in range(0, 480, 40):
            if (i // 40 + j // 40) % 3 == 0 and 60 < i < 420 and 60 < j < 420:
                draw.rectangle([i, j, i + 30, j + 30], fill="#bbbbbb")
    draw.rectangle([0, 200, 480, 280], fill="#7a1f1f")
    draw.text((40, 215), "SAMPLE - NOT A REAL UPI QR", fill="white")
    draw.text((40, 245), "Do not pay. Upload your bank's QR.", fill="white")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _payments_sample(tenant: Tenant) -> None:
    """Phase E: direct UPI (placeholder QR, fictional UPI ID) and – in development
    only – the built-in test gateway, so the whole payment flow can be tried."""
    from django.conf import settings
    from django.core.files.uploadedfile import SimpleUploadedFile

    from apps.identity.models import TenantMembership
    from apps.payments import services as payments
    from apps.payments.models import PaymentAccount, Provider
    from apps.tenants.context import tenant_context

    with tenant_context(tenant):
        if PaymentAccount.objects.exists():
            return
        owner = TenantMembership.objects.get(role=Role.TENANT_OWNER).user
    payments.save_upi(
        actor=owner,
        tenant=tenant,
        enabled=True,
        upi_id="sample.mutt@example",  # not a real UPI handle
        payee_name="Sample Mutt (sample)",
        instructions="SAMPLE MUTT: this is test data. Do not send real money.",
        qr_upload=SimpleUploadedFile("sample-qr.png", _sample_qr_png(), content_type="image/png"),
    )
    if settings.PAYMENTS_MOCK_ENABLED:
        payments.save_gateway(
            actor=owner, tenant=tenant, provider=Provider.MOCK, enabled=True, mode="TEST", key_id=""
        )


def _halls_sample(tenant: Tenant) -> None:
    """Phase F: a fictional hall with sessions and a guest room, with SAMPLE rents,
    deposit and cancellation policy (each mutt sets its own), plus a few bookings."""
    from apps.devotees.services import find_or_create
    from apps.identity.models import TenantMembership
    from apps.reservations import services as halls
    from apps.reservations.models import (
        BookingUnit,
        CancellationRule,
        ReservationChannel,
        Resource,
        ResourceKind,
        ResourceSlot,
    )
    from apps.tenants.context import tenant_context

    with tenant_context(tenant):
        if Resource.objects.exists():
            return
        owner = TenantMembership.objects.get(role=Role.TENANT_OWNER).user
        hall = Resource.objects.create(
            name="Kalyana Mantapa (sample)",
            kind=ResourceKind.HALL,
            description="Hall for upanayana, weddings and family functions. Sample data.",
            facilities="Dining hall for 150\nKitchen with gas\nStage\nGenerator back-up",
            capacity=300,
            deposit_paise=5_000_00,
            advance_days=120,
            notice_hours=48,
            terms="SAMPLE RULES: vegetarian food only; no alcohol or smoking; vacate by the "
            "end of the session. Each mutt writes its own rules.",
        )
        for position, (name, start, end, rent) in enumerate(
            [
                ("Morning", time(6), time(14), 8_000_00),
                ("Evening", time(16), time(22, 30), 8_000_00),
                ("Full day", time(6), time(22, 30), 15_000_00),
            ]
        ):
            ResourceSlot.objects.create(
                resource=hall,
                name=name,
                start_time=start,
                end_time=end,
                rent_paise=rent,
                position=position,
            )
        for days, percent in ((30, 90), (7, 50)):  # SAMPLE policy
            CancellationRule.objects.create(resource=hall, days_before=days, refund_percent=percent)
        room = Resource.objects.create(
            name="Guest room (sample)",
            kind=ResourceKind.ROOM,
            unit=BookingUnit.NIGHT,
            description="Simple room for visiting devotees. Sample data.",
            facilities="2 cots\nAttached bathroom\nHot water",
            capacity=4,
            nightly_rate_paise=800_00,
            deposit_paise=500_00,
            check_in_time=time(12),
            check_out_time=time(11),
            max_nights=3,
            notice_hours=4,
            active=False,  # the free plan offers one; switch on with a bigger plan
        )
        CancellationRule.objects.create(resource=room, days_before=2, refund_percent=100)
        slots = {s.name: s for s in hall.slots.all()}
        family = find_or_create(tenant=tenant, name="Kulkarni family (sample)", phone="9800000201")
    today = timezone.localdate()
    halls.reserve(
        tenant=tenant,
        resource=hall,
        day=today + timedelta(days=4),
        slot=slots["Full day"],
        channel=ReservationChannel.OFFICE,
        actor=owner,
        devotee=family,
        contact_name=family.name,
        occasion="Upanayana (sample)",
        guests=180,
        payment=halls.Payment("UPI", "SAMPLE-UTR"),
    )
    halls.reserve(
        tenant=tenant,
        resource=hall,
        day=today + timedelta(days=9),
        slot=slots["Evening"],
        channel=ReservationChannel.PHONE,
        actor=owner,
        contact_name="Hegde family (sample)",
        occasion="Seemantha (sample)",
        hold_until=timezone.now() + timedelta(days=3),
    )
    halls.reserve(
        tenant=tenant,
        resource=hall,
        day=today + timedelta(days=12),
        slot=slots["Morning"],
        channel=ReservationChannel.MUTT_USE,
        actor=owner,
        contact_name="Mutt's own use",
        occasion="Aradhana prasada (sample)",
    )


def _temple_sample(tenant: Tenant) -> None:
    """Fictional sevas, calendar entries, a campaign and a few receipts for the sample
    mutt (Phase D). Idempotent. Every name is marked (sample); no real ritual rules."""
    from apps.calendars.models import ReligiousDate
    from apps.calendars.services import manual_source
    from apps.campaigns.models import Campaign, CampaignStatus, Fund
    from apps.campaigns.services import general_fund
    from apps.devotees.services import find_or_create
    from apps.donations import services as donations
    from apps.identity.models import TenantMembership
    from apps.sevas import services as sevas
    from apps.sevas.catalogue import ensure_default_fields
    from apps.sevas.models import Seva
    from apps.tenants.context import tenant_context

    with tenant_context(tenant):
        if Seva.objects.exists():
            return
        owner = TenantMembership.objects.get(role=Role.TENANT_OWNER).user
        operator = TenantMembership.objects.get(role=Role.SEVA_OPERATOR).user
        catalogue = [
            ("Panchamrita Abhisheka (sample)", 10000, time(7, 0), 20, [], ["Ekadashi"]),
            ("Kanakabhisheka (sample)", 100100, time(8, 30), 5, [3], []),
            ("Sarva Seva (sample)", 250000, time(9, 0), 2, [], ["Ekadashi"]),
            ("Annadana Seva (sample)", 50100, time(12, 30), None, [], []),
            ("Archana (sample)", 0, None, None, [], []),
        ]
        made = []
        for i, (name, paise, at, cap, days, blocked) in enumerate(catalogue):
            made.append(
                Seva.objects.create(
                    name=name,
                    description="Fictional seva for development.",
                    amount_paise=paise,
                    time_of_day=at,
                    capacity_per_day=cap,
                    weekdays=days,
                    blocked_tags=blocked,
                    advance_days=90,
                    presence_required=i in (1, 2),
                    position=i,
                )
            )
    ensure_default_fields(tenant)
    source = manual_source(tenant)
    today = timezone.localdate()
    with tenant_context(tenant):
        for offset, name, tags, allowed in [
            (5, "Ekadashi (sample date)", ["Ekadashi"], None),
            (20, "Aradhana Mahotsava (sample)", [], None),
            (35, "Eclipse – mutt closed (sample)", ["Eclipse"], False),
        ]:
            ReligiousDate.objects.get_or_create(
                source=source,
                date=today + timedelta(days=offset),
                festival_name=name,
                defaults={"tags": tags, "seva_allowed": allowed, "notes": "Fictional sample date."},
            )
        general_fund(tenant)
        fund, _ = Fund.objects.get_or_create(
            name="Prakara renovation (sample)",
            defaults={"purpose": "Repairing the outer courtyard (fictional)", "restricted": True},
        )
        campaign, _ = Campaign.objects.get_or_create(
            slug="prakara-renovation",
            defaults={
                "fund": fund,
                "title": "Renovate the prakara (sample)",
                "summary": "Help repair the outer courtyard before the Aradhana (fictional).",
                "story": "This is a fictional campaign for development data.\n\n"
                "Every contribution is acknowledged with a receipt.",
                "target_paise": 500000_00,
                "status": CampaignStatus.ACTIVE,
            },
        )
    devotee = find_or_create(
        tenant=tenant, name="Sample Devotee", phone="+919800000011", actor=owner
    )
    donor = find_or_create(tenant=tenant, name="Sample Donor", phone="+919800000012", actor=owner)
    day = next(d.day for d in sevas.choices(made[0], staff=True) if d.open)
    sevas.book(
        tenant=tenant,
        seva=made[0],
        day=day,
        devotee=devotee,
        channel="COUNTER",
        actor=operator,
        payment=sevas.Payment("CASH"),
    )
    sevas.book(
        tenant=tenant, seva=made[3], day=day, devotee=devotee, channel="PHONE", actor=operator
    )
    for amount in (25000_00, 5001_00):
        donations.record(
            actor=operator,
            tenant=tenant,
            amount_paise=amount,
            fund=fund,
            campaign=campaign,
            payment_mode="UPI",
            payment_reference="SAMPLE",
            devotee=donor,
            show_name_publicly=True,
        )

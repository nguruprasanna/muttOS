"""Blueprint E2E gates for Phase B, driven through a real browser:

1. register → verify → publish → public site
2. a publisher adds news in the Wagtail editor (under our CSP) → visible publicly
3. accessibility smoke checks (axe-core) on key public and staff pages
"""

import re
from typing import Any

import pytest
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import expect

from apps.cms.models import BlogIndexPage, TenantSite
from apps.identity.roles import PlatformRole
from tests.factories import make_cms_tenant, make_user

pytestmark = pytest.mark.e2e
PDF = b"%PDF-1.4\n% e2e sample\n"


def _watch_csp(page: Any) -> list[str]:
    violations: list[str] = []
    page.on(
        "console",
        lambda m: (
            violations.append(m.text)
            if "Content Security Policy" in m.text or "Content-Security-Policy" in m.text
            else None
        ),
    )
    return violations


def test_register_verify_publish_and_visit(live_server, browser, otp_login) -> None:  # type: ignore[no-untyped-def]
    admin = make_user("admin@e2e.example.test", platform_role=PlatformRole.PLATFORM_ADMIN)

    founder = browser.new_context().new_page()
    csp = _watch_csp(founder)
    otp_login(founder, "founder@e2e.example.test")
    founder.goto(f"{live_server.url}/register/")
    founder.get_by_label("Name of the mutt").fill("E2E Sample Mutt")
    founder.get_by_label("Area / town").fill("Eetown")
    founder.get_by_label("Your name").fill("Founder")
    founder.get_by_label("Mutt phone number").fill("9845033333")
    founder.get_by_role("button", name="Register").click()
    expect(founder).to_have_url(re.compile(r"/eetown/manage/$"))

    founder.get_by_role("link", name="Upload documents").click()
    founder.get_by_label("What is this document?").select_option("AFFILIATION_LETTER")
    founder.get_by_label("File (PDF").set_input_files(
        files=[{"name": "letter.pdf", "mimeType": "application/pdf", "buffer": PDF}]
    )
    founder.get_by_role("button", name="Upload").click()
    expect(founder.get_by_text("Document uploaded.")).to_be_visible()

    founder.goto(f"{live_server.url}/eetown/manage/")
    founder.get_by_role("button", name="Send for verification").click()
    expect(founder.get_by_text("Sent for verification. We will contact you soon.")).to_be_visible()

    reviewer = browser.new_context().new_page()
    otp_login(reviewer, admin.email)
    reviewer.goto(f"{live_server.url}/platform/verification/")
    reviewer.get_by_role("link", name="E2E Sample Mutt").click()
    expect(reviewer.get_by_role("link", name="Letter from parent matha")).to_be_visible()
    reviewer.get_by_role("button", name="Start review").click()
    reviewer.get_by_role("button", name="Verify").click()
    expect(reviewer.get_by_text("Verified").first).to_be_visible()

    founder.goto(f"{live_server.url}/eetown/manage/")
    founder.get_by_role("button", name="Make website live").click()
    expect(founder.get_by_text("Website is now live.")).to_be_visible()

    visitor = browser.new_context().new_page()
    visitor.goto(f"{live_server.url}/eetown/")
    expect(visitor.get_by_role("heading", level=1, name="E2E Sample Mutt")).to_be_visible()
    visitor.get_by_role("link", name="Events").first.click()
    expect(visitor.get_by_text("No upcoming events yet.")).to_be_visible()
    assert csp == []


def test_publisher_adds_news_in_wagtail(live_server, browser, otp_login) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = make_cms_tenant(
        "e2e-cms", name="E2E CMS Mutt", owner_email="owner@e2e-cms.example.test"
    )
    news = (
        TenantSite.objects.get(tenant=tenant).home_page.get_children().type(BlogIndexPage).first()
    )

    page = browser.new_context().new_page()
    csp = _watch_csp(page)
    otp_login(page, owner.email)
    page.goto(f"{live_server.url}/e2e-cms/manage/")
    page.get_by_role("link", name="Edit pages").first.click()
    expect(page.get_by_text("E2E CMS Mutt").first).to_be_visible()

    page.goto(f"{live_server.url}/cms/pages/add/cms/blogpage/{news.pk}/")
    page.wait_for_load_state("networkidle")  # Wagtail's editor JS must be bound
    title = page.locator("#id_title")
    title.press_sequentially("Hello from the browser")  # real key events, like a person
    title.press("Tab")
    # Wagtail derives the URL slug from the title in JS; publishing before that has
    # happened fails validation, so wait for it explicitly.
    expect(page.locator("#id_slug")).to_have_value("hello-from-the-browser")
    page.get_by_role("button", name="More actions").first.click()
    page.get_by_role("button", name="Publish").click()
    expect(page.get_by_text("created and published")).to_be_visible()

    visitor = browser.new_context().new_page()
    visitor.goto(f"{live_server.url}/e2e-cms/news/")
    visitor.get_by_role("link", name="Hello from the browser").click()
    expect(visitor.get_by_role("heading", level=1, name="Hello from the browser")).to_be_visible()
    assert csp == [], csp


def test_accessibility_smoke(live_server, browser, otp_login) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = make_cms_tenant(
        "a11y-site", name="A11y Sample Mutt", owner_email="owner@a11y.example.test"
    )
    from datetime import time, timedelta

    from django.utils import timezone

    from apps.reservations import services as halls
    from apps.reservations.models import Resource, ResourceSlot
    from apps.tenants.context import tenant_context

    with tenant_context(tenant):
        hall = Resource.objects.create(name="Main hall", capacity=200, deposit_paise=100000)
        slot = ResourceSlot.objects.create(
            resource=hall, name="Morning", start_time=time(6), end_time=time(14), rent_paise=500000
        )
    booking = halls.reserve(
        tenant=tenant,
        resource=hall,
        day=timezone.localdate() + timedelta(days=5),
        slot=slot,
        channel="OFFICE",
        actor=owner,
        contact_name="Sample family",
        payment=halls.Payment("CASH"),
    )
    axe = Axe()
    page = browser.new_context().new_page()
    public = [
        "/a11y-site/halls/",
        f"/a11y-site/halls/{hall.pk}/",
        "/",
        "/accounts/login/",
        "/a11y-site/",
        "/a11y-site/events/",
        "/a11y-site/news/",
        "/a11y-site/photos/",
        "/a11y-site/sevas/",
        "/a11y-site/calendar/",
        "/a11y-site/donate/",
    ]
    staff = [
        "/register/",
        "/a11y-site/manage/",
        "/a11y-site/manage/media/",
        "/a11y-site/manage/news/",
        "/a11y-site/manage/design/",
        "/a11y-site/manage/counter/",
        "/a11y-site/manage/bookings/",
        "/a11y-site/manage/sevas/",
        "/a11y-site/manage/sevas/new/",
        "/a11y-site/manage/calendar/",
        "/a11y-site/manage/donations/",
        "/a11y-site/manage/campaigns/",
        "/a11y-site/manage/tax/",
        "/a11y-site/manage/reports/",
        "/a11y-site/manage/profile/",
        "/a11y-site/manage/documents/",
        "/a11y-site/manage/payments/",
        "/a11y-site/manage/payments/bank/",
        "/a11y-site/manage/payments/all/",
        "/a11y-site/manage/payments/exceptions/",
        "/a11y-site/manage/payments/settings/",
        "/a11y-site/manage/reservations/",
        "/a11y-site/manage/reservations/new/",
        f"/a11y-site/manage/reservations/{booking.pk}/",
        "/a11y-site/manage/halls/",
        "/a11y-site/manage/halls/new/",
        f"/a11y-site/manage/halls/{hall.pk}/",
    ]
    failures: dict[str, list[str]] = {}

    def check(path: str) -> None:
        page.goto(f"{live_server.url}{path}")
        results = axe.run(page)
        assert results.response["passes"], f"axe did not evaluate {path}"
        serious = [
            f"{v['id']}: {v['help']}"
            for v in results.response["violations"]
            if v.get("impact") in ("serious", "critical")
        ]
        if serious:
            failures[path] = serious

    for path in public:
        check(path)
    otp_login(page, owner.email)
    for path in staff:
        check(path)
    assert failures == {}, failures


def test_owner_connects_google_drive_and_stores_a_file(
    live_server, browser, otp_login, settings
) -> None:  # type: ignore[no-untyped-def]
    settings.GOOGLE_OAUTH_REDIRECT_URI = f"{live_server.url}/integrations/google/oauth/callback/"
    tenant, owner = make_cms_tenant(
        "e2e-drive", name="E2E Drive Mutt", owner_email="owner@e2e-drive.example.test"
    )
    page = browser.new_context().new_page()
    csp = _watch_csp(page)
    otp_login(page, owner.email)
    page.goto(f"{live_server.url}/e2e-drive/manage/")
    page.get_by_role("link", name="Google Drive").click()
    page.get_by_role("button", name="Connect Google Drive").click()
    expect(page.get_by_text("Simulated Google sign-in")).to_be_visible()
    page.get_by_role("button", name="Allow").click()
    expect(page.get_by_text("Google Drive connected.")).to_be_visible()
    expect(page.get_by_text("mutt-drive@example.test")).to_be_visible()

    page.goto(f"{live_server.url}/e2e-drive/manage/files/")
    page.get_by_label("Folder").select_option("committees")
    page.get_by_label("File (PDF").set_input_files(
        files=[{"name": "minutes.pdf", "mimeType": "application/pdf", "buffer": PDF}]
    )
    page.get_by_role("button", name="Upload").click()
    expect(page.get_by_text("File saved.")).to_be_visible()
    expect(page.get_by_role("link", name="minutes.pdf")).to_be_visible()
    expect(page.get_by_text("Your Google Drive").first).to_be_visible()
    with page.expect_download() as download:
        page.get_by_role("link", name="minutes.pdf").click()
    assert download.value.suggested_filename == "minutes.pdf"
    assert csp == [], csp


def test_team_member_builds_a_site_with_the_ai_studio(live_server, browser, settings) -> None:  # type: ignore[no-untyped-def]
    """Google sign-in → add a mutt → four AI designs → preview → apply → site shows it."""
    settings.PLATFORM_PUBLIC_URL = live_server.url
    make_user("builder@team.example.test", platform_role=PlatformRole.PLATFORM_TEAM)
    page = browser.new_context(viewport={"width": 1440, "height": 1000}).new_page()
    csp = _watch_csp(page)
    page.goto(f"{live_server.url}/accounts/login/")
    page.get_by_role("link", name="Continue with Google").click()
    page.get_by_label("Google account email").fill("builder@team.example.test")
    page.get_by_role("button", name="Continue").click()
    expect(page).to_have_url(re.compile(r"/studio/$"))

    page.get_by_role("link", name="Add a mutt").first.click()
    page.get_by_label("Name of the mutt").fill("E2E Studio Mutt")
    page.get_by_label("Area / town").fill("Basavanagudi")
    page.get_by_label("Main language of the website").select_option("en")
    page.get_by_label("Tell the AI about this mutt").fill(
        "Daily pooja 6:00-11:30 and 5:00-8:30. Annadana on Thursdays. Festive feel."
    )
    page.get_by_role("button", name="Create and design with AI").click()
    expect(page.locator(".option")).to_have_count(4, timeout=30_000)
    expect(page.get_by_text("Festival joy")).to_be_visible()

    page.get_by_role("button", name="Preview").first.click()
    frame = page.frame_locator("dialog.viewer iframe")
    expect(frame.locator("h1")).to_be_visible()
    page.get_by_role("button", name="Phone").click()
    page.locator("dialog.viewer").get_by_role("button", name="Use this design").click()
    expect(page.get_by_text("Design applied")).to_be_visible()

    from apps.cms.models import TenantSite

    home = TenantSite.objects.get(tenant__name="E2E Studio Mutt").home_page.specific
    assert home.site_template == "UTSAVA" and len(home.timings) == 2
    # Close the browser before teardown: an in-flight preview request must not hold
    # table locks while the test database is flushed (it deadlocked intermittently).
    page.context.close()
    assert csp == [], csp


def _jpeg(color: tuple[int, int, int]) -> bytes:
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (1600, 1000), color).save(buffer, "JPEG")
    return buffer.getvalue()


def test_mutt_admin_adds_photos_and_a_video_and_visitors_browse_them(
    live_server, browser, settings
) -> None:  # type: ignore[no-untyped-def]
    """Google sign-in lands the mutt admin on their dashboard → add photos and a YouTube
    link → the public gallery shows thumbnails that open in the viewer."""
    settings.PLATFORM_PUBLIC_URL = live_server.url
    make_cms_tenant("photo-mutt", name="Photo Mutt", owner_email="owner@photo.example.test")
    page = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
    csp = _watch_csp(page)
    page.goto(f"{live_server.url}/accounts/login/")
    page.get_by_role("link", name="Continue with Google").click()
    page.get_by_label("Google account email").fill("owner@photo.example.test")
    page.get_by_role("button", name="Continue").click()
    expect(page).to_have_url(re.compile(r"/photo-mutt/manage/$"))

    page.get_by_role("link", name="Add photos & videos").click()
    page.locator("#photos").set_input_files(
        [
            {"name": "aradhana.jpg", "mimeType": "image/jpeg", "buffer": _jpeg((170, 60, 20))},
            {"name": "deepa.jpg", "mimeType": "image/jpeg", "buffer": _jpeg((30, 90, 120))},
        ]
    )
    expect(page.get_by_text("2 photos selected")).to_be_visible()
    page.get_by_label("Caption (optional)").fill("Aradhana 2026")
    page.get_by_role("button", name="Add to website").click()
    expect(page.get_by_text("2 photo(s) added to the website.")).to_be_visible()
    page.get_by_label("YouTube link").fill("https://youtu.be/dQw4w9WgXcQ")
    page.get_by_role("button", name="Add video").click()
    expect(page.get_by_text("Video added to the website.")).to_be_visible()

    visitor = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
    public_csp = _watch_csp(visitor)
    visitor.route("https://i.ytimg.com/**", lambda route: route.fulfill(status=204))
    visitor.route("https://www.youtube-nocookie.com/**", lambda route: route.fulfill(body="ok"))
    visitor.goto(f"{live_server.url}/photo-mutt/photos/")
    thumbs = visitor.locator(".s-media:not(.s-media--videos) img")
    expect(thumbs).to_have_count(2)
    assert "fill-480x360" in (thumbs.first.get_attribute("src") or "")
    thumbs.first.click()
    viewer = visitor.locator("dialog.lightbox")
    expect(viewer).to_be_visible()
    expect(viewer.locator(".lightbox__media img")).to_have_attribute(
        "src", re.compile(r"max-1600x1200")
    )
    expect(viewer.locator("[data-caption]")).to_have_text("Aradhana 2026")
    visitor.keyboard.press("ArrowRight")
    expect(viewer.locator("[data-count]")).to_have_text("3 / 3")
    visitor.keyboard.press("Escape")
    expect(viewer).to_be_hidden()
    visitor.locator("[data-youtube]").click()
    expect(viewer.locator("iframe")).to_have_attribute(
        "src", re.compile(r"^https://www\.youtube-nocookie\.com/embed/dQw4w9WgXcQ")
    )
    visitor.get_by_role("button", name="Close").click()
    expect(viewer.locator("iframe")).to_have_count(0)  # closing stops the video
    visitor.context.close()  # no requests may still be in flight when the DB is flushed
    page.context.close()
    assert csp == [] and public_csp == [], (csp, public_csp)


def test_counter_operator_books_a_seva_and_prints_a_receipt(live_server, browser, settings) -> None:  # type: ignore[no-untyped-def]
    """Phase D gate: mobile → devotee → seva → pay → receipt (+ PDF), and a devotee
    books a free seva on a phone."""
    from apps.identity.roles import Role
    from apps.sevas.models import Seva
    from apps.tenants.context import tenant_context
    from tests.factories import add_member

    settings.PLATFORM_PUBLIC_URL = live_server.url
    tenant, _owner = make_cms_tenant(
        "seva-mutt", name="Seva Mutt", owner_email="owner@seva.example.test"
    )
    add_member(tenant, make_user("counter@seva.example.test"), Role.SEVA_OPERATOR)
    with tenant_context(tenant):
        Seva.objects.create(name="Panchamrita Abhisheka", amount_paise=101_00, capacity_per_day=10)
        Seva.objects.create(name="Archana", amount_paise=0)
    page = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
    csp = _watch_csp(page)
    page.goto(f"{live_server.url}/accounts/login/")
    page.get_by_role("link", name="Continue with Google").click()
    page.get_by_label("Google account email").fill("counter@seva.example.test")
    page.get_by_role("button", name="Continue").click()
    expect(page).to_have_url(re.compile(r"/seva-mutt/manage/$"))
    expect(page.get_by_text("You run the counter")).to_be_visible()

    page.get_by_role("link", name="Open counter").click()
    page.get_by_label("Devotee's mobile number").fill("98450 12345")
    page.get_by_role("button", name="Find").click()
    page.get_by_label("Name", exact=True).fill("Lakshmi")
    page.get_by_role("button", name="Continue").click()
    page.get_by_role("link", name=re.compile("Panchamrita Abhisheka")).click()
    page.locator("label.paymode", has_text="UPI").click()
    page.get_by_label("Reference (UPI/cheque number, optional)").fill("UTR123")
    page.get_by_role("button", name="Take payment & print receipt").click()
    expect(page.get_by_text("Booked and paid")).to_be_visible()
    expect(page.locator(".receipt__amount")).to_have_text("₹101")
    from urllib.parse import urljoin

    href = page.get_by_role("link", name="Download PDF").get_attribute("href") or ""
    pdf = page.request.get(urljoin(page.url, href))
    assert pdf.headers["content-type"] == "application/pdf" and pdf.body().startswith(b"%PDF")

    phone = browser.new_context(
        viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
    ).new_page()
    public_csp = _watch_csp(phone)
    phone.goto(f"{live_server.url}/seva-mutt/sevas/")
    phone.get_by_role("link", name=re.compile("Archana")).click()
    phone.locator("label.s-day-choice:not(.is-closed)").first.tap()
    phone.get_by_label("Your name").fill("Online Devotee")
    phone.get_by_label("Mobile number").fill("9123456780")
    phone.get_by_role("button", name="Book this seva").click()
    expect(phone.get_by_text("Your seva is booked.")).to_be_visible()
    expect(phone).to_have_url(re.compile(r"/r/[0-9a-f-]{36}/$"))
    phone.context.close()
    page.context.close()
    assert csp == [] and public_csp == [], (csp, public_csp)


def test_devotee_books_a_paid_seva_pays_and_gets_a_receipt(live_server, browser, settings) -> None:  # type: ignore[no-untyped-def]
    """Phase E gate (blueprint E2E 11): create seva → book → (test) payment →
    signed webhook → receipt; and a UPI payment confirmed by the accounts team."""
    from apps.identity.roles import Role
    from apps.payments import services as payments
    from apps.payments.models import Provider
    from apps.sevas.models import Seva
    from apps.tenants.context import tenant_context
    from tests.factories import add_member

    settings.PLATFORM_PUBLIC_URL = live_server.url
    tenant, owner = make_cms_tenant(
        "pay-mutt", name="Pay Mutt", owner_email="owner@pay.example.test"
    )
    add_member(tenant, make_user("accounts@pay.example.test"), Role.FINANCE_APPROVER)
    with tenant_context(tenant):
        Seva.objects.create(name="Kanakabhisheka", amount_paise=501_00, capacity_per_day=5)
    payments.save_upi(
        actor=owner,
        tenant=tenant,
        enabled=True,
        upi_id="paymutt@okbank",
        payee_name="Pay Mutt",
        qr_with_amount=True,
    )
    payments.save_gateway(
        actor=owner, tenant=tenant, provider=Provider.MOCK, enabled=True, mode="TEST", key_id=""
    )

    def book(page: Any, name: str, phone: str) -> None:
        page.goto(f"{live_server.url}/pay-mutt/sevas/")
        page.get_by_role("link", name=re.compile("Kanakabhisheka")).click()
        page.locator("label.s-day-choice:not(.is-closed)").first.click()
        page.get_by_label("Your name").fill(name)
        page.get_by_label("Mobile number").fill(phone)
        page.get_by_role("button", name="Book and pay").click()
        expect(page.get_by_role("heading", name="Make your offering")).to_be_visible()

    # 1. Online gateway (the built-in test gateway) on a phone.
    phone = browser.new_context(
        viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
    ).new_page()
    phone_csp = _watch_csp(phone)
    book(phone, "Gateway Devotee", "9123400001")
    expect(phone.get_by_text("₹501").first).to_be_visible()
    phone.get_by_role("button", name=re.compile("Pay with Test gateway")).click()
    phone.get_by_role("button", name="Pay (success)").click()
    expect(phone.get_by_text("Received with thanks")).to_be_visible()
    phone.get_by_role("link", name="View your receipt").click()
    expect(phone).to_have_url(re.compile(r"/r/[0-9a-f-]{36}/$"))
    expect(phone.get_by_text("Kanakabhisheka").first).to_be_visible()

    # 2. Direct UPI: the devotee enters the UTR; the accounts team confirms it.
    desk = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
    desk_csp = _watch_csp(desk)
    book(desk, "UPI Devotee", "9123400002")
    expect(desk.get_by_role("img", name="UPI QR code with the amount filled in")).to_be_visible()
    desk.get_by_label("UPI transaction ID (UTR)").fill("412345678901")
    desk.get_by_role("button", name="I have paid").click()
    expect(desk.get_by_text("we are checking")).to_be_visible()
    pay_url = desk.url

    staff = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
    staff_csp = _watch_csp(staff)
    staff.goto(f"{live_server.url}/accounts/login/")
    staff.get_by_role("link", name="Continue with Google").click()
    staff.get_by_label("Google account email").fill("accounts@pay.example.test")
    staff.get_by_role("button", name="Continue").click()
    staff.goto(f"{live_server.url}/pay-mutt/manage/payments/")
    expect(staff.get_by_text("412345678901")).to_be_visible()
    staff.get_by_role("button", name="Received").click()
    expect(staff.get_by_text("Marked as received")).to_be_visible()
    desk.goto(pay_url)
    expect(desk.get_by_text("Received with thanks")).to_be_visible()
    for page in (phone, desk, staff):
        page.context.close()
    assert phone_csp == [] and desk_csp == [] and staff_csp == [], (phone_csp, desk_csp, staff_csp)


def test_hall_is_set_up_booked_paid_cancelled_and_refunded(live_server, browser, settings) -> None:  # type: ignore[no-untyped-def]
    """Phase F gate (blueprint E2E 12): create hall → availability → reserve → pay
    (rent + deposit) → confirm → cancellation → refund."""
    from apps.payments import services as payments
    from apps.payments.models import Provider, Refund
    from apps.reservations.models import Reservation
    from apps.tenants.context import tenant_context

    settings.PLATFORM_PUBLIC_URL = live_server.url
    tenant, owner = make_cms_tenant(
        "hall-mutt", name="Hall Mutt", owner_email="owner@hall.example.test"
    )
    payments.save_gateway(
        actor=owner, tenant=tenant, provider=Provider.MOCK, enabled=True, mode="TEST", key_id=""
    )

    # 1. The owner sets up the hall: rent per session, deposit, cancellation policy.
    staff = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
    staff_csp = _watch_csp(staff)
    staff.goto(f"{live_server.url}/accounts/login/")
    staff.get_by_role("link", name="Continue with Google").click()
    staff.get_by_label("Google account email").fill("owner@hall.example.test")
    staff.get_by_role("button", name="Continue").click()
    staff.goto(f"{live_server.url}/hall-mutt/manage/halls/")
    staff.get_by_role("link", name="Add a hall or room").click()
    staff.get_by_label("Name", exact=True).fill("Kalyana mantapa")
    staff.get_by_label("Refundable deposit in ₹").fill("2000")
    staff.get_by_role("button", name="Save").click()
    expect(staff.get_by_text("Sessions and rent")).to_be_visible()
    staff.get_by_label("Session name").fill("Morning")
    staff.get_by_label("From", exact=True).fill("06:00")
    staff.get_by_label("To", exact=True).fill("14:00")
    staff.get_by_label("Rent (₹)").fill("5000")
    staff.get_by_role("button", name="Add session").click()
    expect(staff.get_by_text("Session added.")).to_be_visible()
    staff.get_by_label("Cancelled at least (days before)").fill("3")
    staff.get_by_label("Rent refunded (%)").fill("50")
    staff.get_by_role("button", name="Add / change rule").click()
    expect(staff.get_by_text("3 or more days before: 50% of the rent back.")).to_be_visible()

    # 2. A devotee sees the free dates on a phone, books and pays rent + deposit.
    phone = browser.new_context(
        viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
    ).new_page()
    phone_csp = _watch_csp(phone)
    phone.goto(f"{live_server.url}/hall-mutt/halls/")
    phone.get_by_role("link", name=re.compile("Kalyana mantapa")).click()
    expect(phone.get_by_text("Free").first).to_be_visible()
    phone.locator("label.s-slot-choice:not(.is-closed)").nth(5).click()
    phone.get_by_label("Your name").fill("Lakshmi Rao")
    phone.get_by_label("Mobile number").fill("9123400009")
    phone.get_by_label("Occasion (e.g. upanayana, wedding)").fill("Upanayana")
    phone.get_by_label("I have read the rules and the cancellation policy.").check()
    phone.get_by_role("button", name="Book and pay").click()
    expect(phone.get_by_role("heading", name="Make your offering")).to_be_visible()
    expect(phone.get_by_text("₹7,000").first).to_be_visible()
    phone.get_by_role("button", name=re.compile("Pay with Test gateway")).click()
    phone.get_by_role("button", name="Pay (success)").click()
    expect(phone.get_by_text("Your booking is confirmed.")).to_be_visible()
    phone.get_by_role("link", name="View your receipt").click()
    expect(phone.get_by_text("refundable deposit ₹2,000")).to_be_visible()
    with tenant_context(tenant):
        booking = Reservation.objects.get()
    assert booking.status == "CONFIRMED" and booking.deposit_status == "HELD"

    # 3. The office sees it on the board, cancels (policy: 50% rent + deposit back) and
    #    refunds through the gateway.
    staff.goto(f"{live_server.url}/hall-mutt/manage/reservations/")
    staff.locator("li.post", has_text="Lakshmi Rao").get_by_role("link", name="Open").click()
    staff.get_by_text("Cancel this booking").click()
    expect(staff.get_by_text("₹4,500 in all")).to_be_visible()
    staff.get_by_label("Reason").fill("Family postponed the function")
    staff.get_by_role("button", name="Cancel booking").click()
    expect(staff.get_by_text("₹4,500 is due back by the policy.")).to_be_visible()
    staff.get_by_role("button", name=re.compile("Refund through Test gateway")).click()
    expect(staff.get_by_text("Refund recorded.")).to_be_visible()
    with tenant_context(tenant):
        booking.refresh_from_db()
        refund = Refund.objects.get()
    assert booking.status == "CANCELLED" and booking.refund_due_paise == 0
    assert refund.amount_paise == 4_500_00
    for page in (phone, staff):
        page.context.close()
    assert phone_csp == [] and staff_csp == [], (phone_csp, staff_csp)

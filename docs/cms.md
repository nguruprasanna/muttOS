# Websites (Wagtail CMS)

Every mutt gets a website the moment it registers. Mutt staff edit it in Wagtail at
`/cms/`, reached from the dashboard's **"Edit website"** button. It goes public only
when the mutt is verified **and** the owner presses **"Make website live"**.

## What a new mutt gets

| Page | Address | State |
|---|---|---|
| Home | `/{slug}/` | live: name, address; editors add timings, next important day, announcement, contact, main photo |
| Events | `/{slug}/events/` | live, shows "No upcoming events yet" until events are added |
| News | `/{slug}/news/` | live, paginated articles |
| Photos | `/{slug}/photos/` | live gallery |
| About | `/{slug}/about/` | **draft** until written, so an empty page is never public |

Other building blocks:

- **Information page:** can be nested, for timings, history, seva details and so on.
- **Body content:** headings, text, photos with captions, and quotes/shlokas.
- **Home page order:** Today / next important day → quick buttons → timings → coming
  up → news → contact.

## Home page designs

In the editor, the home page has a **Design** tab with four templates and four colour
themes. The content is the same in all of them, so a mutt can switch at any time and
use Preview to compare.

| Design | Best for |
|---|---|
| **Classic** | photo on top, then important day, announcement, quick buttons, timings, events, news |
| **Festival banner** | a big photo with the mutt's name and the next important day on it; timings and events side by side |
| **Simple & light** | text first with no large photo, so it loads fast on slow phones and connections |
| **Photo showcase** | a wall of the latest gallery photos |

Colour themes: **Saffron**, **Kumkum maroon**, **Tulasi green** and **Peacock blue**.
Each has a dark-mode variant, and all keep text and buttons at AA contrast.

Building blocks for any page body:

- heading, text, photo, **video**, **row of photos**, **highlight cards** (emoji, title,
  text, link), **button banner** (call to action) and quote/shloka.

## Who can do what

Wagtail access is **derived** from MuttOS roles, never assigned by hand. It is
recomputed on every role grant or revoke and on suspension or reinstatement.

| MuttOS capability | Wagtail group (per mutt) | Can |
|---|---|---|
| `content.edit` (website editor, manager, owner) | `tenant:<id>:editors` | create and edit pages, upload/choose photos and documents, submit for approval |
| `content.publish` (manager, owner) | `tenant:<id>:publishers` | all of the above, plus publish, approve, lock, delete media |

Each mutt has its own approval workflow: editors submit and the mutt's publishers
approve. Platform admins have no Wagtail access unless they are Django superusers
(operators only).

## Languages

- The content language is the mutt's main language, chosen at registration.
- Owners and managers add languages from the dashboard. This copies the home page as
  a **draft** in the new language.
- Editors translate pages with Wagtail's **Translate** action. There is no machine
  translation.
- URLs:
  - main language: `/{slug}/…`
  - other languages: `/{slug}/{lang}/…` (e.g. `/saligrama/en/events/`)
- The public pages show a language switcher once two or more versions of a page are
  live.

## Addresses

- Page URLs are computed from the **tenant's current slug**, not the Wagtail tree.
  Changing the slug therefore moves the whole site, and old links 301-redirect.
- On `{slug}.{domain}` hosts the same pages are served at the root.
- `TENANT_CANONICAL_ROUTING` (`path` or `host`) decides which form appears in links
  generated outside a request.

## How tenant isolation works in Wagtail

Wagtail is built for a single organisation. See ADR 0004 for the full reasoning. The
controls, each covered by `tests/isolation/test_cms_admin_isolation.py`:

1. **Tree:** one subtree per mutt. Groups hold page permissions only on their own
   mutt's home page, in every language.
2. **Media:** one collection per mutt; image and document permissions are granted only
   on it. Custom image and document models drop the tag field, because tags are
   global.
3. **Hooks:** the page chooser and explorer (including the v3 explorer API) are
   filtered to the user's own mutts.
4. **Admin guard:** deny by default (`apps/cms/admin_guard.py`). Mutt staff can only
   reach pages, media, choosers, account, translation and the explorer API. Reports,
   users, groups, sites, locales, collections, workflow admin, snippets and tag
   autocomplete return 403.
5. **No password login:** `/cms/login/` redirects to OTP sign-in.
6. **Stock groups removed:** Wagtail's default "Editors"/"Moderators" groups, which
   have rights over the whole tree, are deleted at bootstrap.
7. **Public serving:** a tenant's URL can only route inside that tenant's subtree.
   Wagtail's global `serve` view is never reachable.

Content in Wagtail is meant to be public, and drafts are treated as semi-private.
Nothing sensitive (money, complaints, personal data) is stored in pages; those live in
RLS-protected Django models.

## Operations

- `python manage.py seed_dev` provisions sample sites, including example content on
  `sample-bengaluru`.
- `apps.cms.provisioning.provision_tenant_cms(tenant)` is idempotent and safe to re-run.
- Uploaded images and documents currently go to `MEDIA_ROOT`. Phase C moves them behind
  the storage backend (Google Drive / S3).

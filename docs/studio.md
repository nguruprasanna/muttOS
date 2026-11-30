# Platform console and AI Studio (Release 1)

The platform team builds each mutt's website. Mutt self-registration stays off
(`SELF_REGISTRATION_ENABLED=false`) until the studio has been tested internally.

## Flow

1. Sign in at `/accounts/login/` with Google, Microsoft or an email code. Platform staff
   land on `/studio/`.
2. **Add a mutt with AI** (`/studio/mutts/new/`): name, place, public address and
   phone, plus a short description in plain words (the *brief*).
3. The AI drafts the site straight away. The workspace (`/studio/mutts/<id>/`) shows:
   - a chat with the AI's reply;
   - **facts to confirm**: anything the AI was not sure of;
   - **four design options**, one per template, each with a live thumbnail.
4. Open an option to preview it full size, on desktop or phone width. Ask for changes
   in the chat ("warmer colours, lead with the Aradhana, add annadana"). Each request
   produces four new options.
5. **Use this design** writes the content into the mutt's Wagtail pages and publishes
   them. The mutt's site is still only public once the mutt is verified. Wagtail keeps
   every revision, so an earlier version can be restored, or another option applied.

## Templates and palettes

| Template | Feel | Hero |
|---|---|---|
| Divya | classic, devotional, centred | full-bleed photo with a mandala |
| Utsava | festive, bold | split layout, festival banner, toran |
| Shanti | calm, minimal, lots of space | quiet typographic hero |
| Parampara | heritage, editorial | gopuram-arch portrait with a lineage feel |

Palettes: Saffron, Kumkum, Tulasi, Peacock, Lotus. Every palette passes WCAG AA
contrast (checked by axe in the E2E suite). Any section can be reordered or hidden:
highlights, about, timings, events, news, gallery, visit, CTA.

All templates render from one view-model (`apps/cms/sitevm.py`). The preview of an
option and the applied site use the same code, so what the team sees is what goes live.

## AI engines

| `STUDIO_AI_ENGINE` | What it does |
|---|---|
| `starter` (default) | Offline. Builds four sensible drafts from the brief with simple rules: timings parsed from text, activity keywords, preferred colours. No API calls; good for testing the flow |
| `claude` | Claude (`STUDIO_AI_MODEL`, default `claude-opus-5-5`) through the Anthropic SDK with structured output (Pydantic `StudioResult`). Needs `ANTHROPIC_API_KEY`. Generation runs in a Celery task; the page polls until it is done |

What is sent: name, place, tradition, main language, brief, public address and phone,
current timings and the next important day. Nothing else. The system prompt tells the
model to stay truthful, avoid ritual, tax, 80G, FCRA or legal claims, and to list
uncertain facts under "facts to confirm" rather than invent them.

Failures (no key, refusal, timeout, output cut off) mark the message *failed*. The
team sees a plain message and can ask again. Only one request per mutt runs at a time.

## Team

`/studio/team/` (capability `MANAGE_TEAM`, platform admins): invite people by email
as **Platform team** (studio, add mutts) or **Platform admin**, change roles or remove
them. Nobody can change their own role.

## Photos & videos (mutt admins and the team)

`/{slug}/manage/media/`. Also linked as **Photos & videos** from the studio workspace.

- **Photos:** pick up to 20 JPG, PNG or WebP files at once, with an optional caption.
  - Each file is checked before anything is saved: the real file signature, at most
    25 MB, a pixel-count limit against decompression bombs, and the plan's storage quota.
  - Photos become Wagtail images in the mutt's own collection. The gallery page gets a
    new revision, so changes can be undone from the page history.
  - Captions can be edited. "Use as cover" sets the big home-page photo. "Remove"
    deletes the file unless it is still used elsewhere.
- **YouTube:** paste any usual link (youtu.be, watch, shorts, live, embed). Only the
  11-character video id is stored.
  - Visitors see a thumbnail from `i.ytimg.com`. The player
    (`youtube-nocookie.com`) loads only after they tap play. The CSP allows exactly
    those two origins.
- **Public gallery:** thumbnails (480×360) in a grid. Tapping one opens a full-screen
  viewer with the large version (max 1600×1200), captions, previous/next, arrow keys,
  swipe and Esc. Without JavaScript the thumbnails are plain links.
- **Who may change it:**

  | Who | Can do |
  |---|---|
  | Owner and manager | Changes go live straight away |
  | Website editor | Changes are saved as a draft for a publisher |
  | Platform team (`platform.use_studio`) | Any mutt, live straight away |
  | Anyone else | Refused |

  Every change is audited (`website.*`).

## One sign-in for everyone

`/accounts/login/` (Google, Microsoft or an email code) sends each person to their work:
- platform team and admins → `/studio/`;
- field volunteers → `/field/`;
- someone with a role in exactly one mutt → that mutt's dashboard.

The "not allowed" page shows who is signed in and where they *can* go, and offers
"Sign in with another account".

The first administrator, or anyone who needs a platform role without an invitation:

```bash
docker compose run --rm manage python manage.py grant_platform_role you@your-domain PLATFORM_ADMIN
```

## Who pays for the AI

The studio calls Claude through the **Anthropic API** with an API key from
console.anthropic.com, billed per use. A Claude.ai or Claude Code *subscription*
cannot be used as the engine behind this app.

Use two Console workspaces with their own spend limits:
- `STUDIO_AI_TEAM_API_KEY` for the team's own site building;
- `STUDIO_AI_MUTT_API_KEY` for when mutts use the studio themselves.

Requests by platform staff use the team key. Both fall back to `ANTHROPIC_API_KEY`.

## News & events and Design (mutt admin console)

- **News & events** (`/{slug}/manage/news/`):
  - write news with a date, summary, text and optional photo;
  - add festivals and events with a date, optional start and end times, place and photo
    (without a time, an event shows as a whole-day event);
  - text is plain text, escaped and split into paragraphs;
  - a website editor's items are drafts with a **Publish** button for the owner;
  - editors may delete only their own unpublished drafts.
- **Design & colours** (`/{slug}/manage/design/`, owner, manager or platform team): four
  live previews of the mutt's real home page. Pick a colour theme (including **Pure
  white**) and a template, then press Apply.
- **Pure white** is the sixth palette. It works with all four templates: white pages,
  light footer, and a white header and hero for Parampara. The AI can choose it too
  (ask for "white" or "light").
- **Sign-in and sign-out:**
  - `/{slug}/login/` signs in and returns to that mutt's dashboard;
  - the public site's footer has a "Mutt admin sign-in" link;
  - signed-in staff see a slim bar on their own website ("Manage website · Sign out");
  - the console sidebar has a labelled **Sign out** button.
- **Roles on screen:** the Overview says who you are and what you may do.

  | Role | Can do |
  |---|---|
  | Owner | Everything |
  | Manager | Website and office |
  | Website editor | Drafts of photos, news and events |

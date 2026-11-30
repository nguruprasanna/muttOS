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

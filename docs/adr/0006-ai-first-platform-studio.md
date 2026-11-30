# ADR 0006: AI-first platform studio; Wagtail as the store

- Status: accepted
- Date: 2026-11-30

## Context

The Phase B websites worked but looked dated, and asked mutt owners to learn a CMS. The
network wants the Sri Rayaru team to build each mutt's site for a token fee, with AI
doing most of the drafting, before opening self-service to mutt owners.

## Decision

- **The platform console (`/studio/`) is the primary surface.** Platform staff add
  mutts, describe them in chat, and pick one of four AI-drafted designs.
- **Wagtail remains the system of record:** pages, revisions, workflow, permissions,
  media and per-tenant isolation. It is no longer the main editing UI.
- **Four designed templates × five palettes**, with structured content fields on the
  home page instead of free-form layout. The AI fills structure; it does not write
  HTML or CSS. That keeps every site accessible, fast and on-brand under a strict CSP.
- **One view-model** renders both previews and live sites.
- **Claude via structured output.** The response is validated against a Pydantic
  schema and normalised to exactly four options, one per template. An offline starter
  engine keeps development and tests free of API calls.
- **Privacy by construction:** only public facts are sent to the AI.
- **Google and Microsoft sign-in** (OIDC) alongside email codes, with verified-email
  linking only.

## Consequences

- Costs per generation are small but real; they need a budget owner (decisions
  required, R1).
- Layout freedom is limited to the templates. New looks mean new templates, not
  per-mutt CSS.
- Mutt owners later get the same studio, limited to their own mutt.

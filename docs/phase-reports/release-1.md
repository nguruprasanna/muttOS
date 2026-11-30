# Release 1: AI Studio, new websites, Google/Microsoft sign-in (report)

- Date: 2026-11-30
- Branch: `release-1-ai-studio`
- Result: **all gates pass. Phase D (calendar, sevas, donations) is paused until
  Release 1 is accepted.**

## Scope delivered

| Area | Delivered |
|---|---|
| Websites | Four new templates (Divya, Utsava, Shanti, Parampara) × five palettes. Self-hosted fonts with Kannada, Tamil and Telugu scripts. Ornament artwork, mobile menu, reorderable sections. Strict CSP with no inline styles. Old designs migrated automatically |
| Platform console | `/studio/`: dashboard KPIs, mutt list with search and filters, add-a-mutt, team management. Verification, plans and field pages moved into the console |
| AI Studio | Chat → four design options with live thumbnails, full preview (desktop/phone), facts to confirm, "Use this design" publishes, audited. Claude engine (structured output) plus offline starter engine |
| Sign-in | Google and Microsoft (OIDC + PKCE, nOAuth-safe linking), email codes. New split-screen sign-in page. Local simulated providers |
| Rollout | Self-registration behind `SELF_REGISTRATION_ENABLED` (off); "contact the team" page instead. New network landing page |
| Docs | `studio.md`, ADR 0006, security and decisions updates |

## Gate results

```text
ruff / format / mypy   clean (182 files; 131 source files type-checked)
check-migrations       No changes detected
make test              520 passed, coverage 87 %
make test-e2e          5 passed, stable over reruns (incl. team builds a site with the AI Studio)
axe                    0 serious/critical violations on all templates and palettes
```

## Defects found and fixed

1. A field named `template` clashed with Wagtail's `Page.template` → `site_template`.
2. Template font variables were overridden by `body.site` → more specific selectors,
   with a test.
3. Gold eyebrow labels failed contrast (2.5–3.0:1) → per-palette `--accent-ink`
   (5.6–6.5:1).
4. Applying a design returned 403 because Wagtail checks page permissions on publish.
   Authorization is now the platform capability, and the publish skips the page check.
5. Social sign-in ignored the landing page for platform staff → `next` is only stored
   when requested.

## Known limitations

- The starter engine is rule-based. Use `STUDIO_AI_ENGINE=claude` with an API key for
  real AI copy.
- "Fine-tune in editor" (Wagtail) shows only for superusers. The platform team has no
  Wagtail access to mutts yet (decision R4).
- The mutt-owner dashboard (`/{slug}/manage/`) still uses the older styling.
- Live Google and Microsoft sign-in need OAuth client credentials (decision R2).

## Release 1.1: test-drive fixes (2026-12-01)

| Area | Delivered |
|---|---|
| Sign-in | One sign-in for everyone, routed by role: team → studio, mutt admin → their dashboard. A helpful "not allowed" page shows who is signed in and offers to switch accounts. `grant_platform_role` command for the first admin |
| Mutt admin console | `/{slug}/manage/` redesigned in the console style, with a sidebar. New **Photos & videos** screen: multi-photo upload, captions, cover photo, remove, YouTube links. Files, Drive and profile pages moved into the console |
| Public gallery | Thumbnail grid (480×360). A full-screen viewer shows the large image (1600 px), with keyboard, swipe and captions. YouTube is click-to-play via youtube-nocookie |
| Showcase | `saligramammutt`: Sri Raghavendra Swamy Mutt, Saligramam (Chennai), Parampara template, from public facts only (decision R6) |
| AI keys | Separate team and mutt API keys (`STUDIO_AI_TEAM_API_KEY` / `STUDIO_AI_MUTT_API_KEY`) |
| Fixes | AI text HTML-escaped before it becomes rich text. Host-mode media served in development. Console contrast (sidebar labels, "Live" chip) |

## Release 1.2: owner test-drive fixes (2026-12-01)

| Reported | Cause / fix |
|---|---|
| Owner could not add photos and news | Email-code sign-in always landed on the network home page (`_safe_next` turned "no next" into `/`), so owners never reached their dashboard. Now everyone lands by role. New **News & events** screen; `/{slug}/login/`; admin bar on the public site |
| No sign-out for owner | Labelled **Sign out** button in the console. Sign out in the public-site admin bar |
| Editor and owner had the same pages | Both had landed on the same public page. The console now shows the role and what it allows. Editors see only News & events, Photos & videos and the advanced editor, and their work is saved as drafts with **Publish** for the owner |
| Saligramam's current site | Facts added from saligramammutt.srirayaru.com: Raghuttama Theertha Brindavanam (1992), Smt. Savithri Ammal, go-dhana, the mutt's tagline. Six of its seven photos are watermarked stock images of Buddhist scenes from the WordPress theme, so they were not used. The Raghavendra Swamy painting is imported locally only and is now the cover (decision R6) |
| White theme | **Pure white** palette for all four templates. **Design & colours** page with live previews |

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

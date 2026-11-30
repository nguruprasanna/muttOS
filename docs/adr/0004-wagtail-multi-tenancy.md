# ADR 0004: Wagtail for public content, one subtree per tenant, deny-by-default admin

- Status: accepted
- Date: 2026-11-30

## Context

Mutts need an editable website with drafts, preview, approvals, images and
translations. Wagtail provides all of these, but its admin assumes one organisation:
several screens (reports, users, groups, tags, sites) are global, and its
`Site`-by-hostname routing does not match our `/{slug}/` addressing.

## Decision

- **Wagtail 8.1** inside the Django monolith, used for public content only.
- **One page subtree per tenant**, under a `PlatformRootPage` (one per locale). Each
  tenant also gets its own collection, editor/publisher groups and approval workflow,
  all created by `provision_tenant_cms`.
- Group membership is **derived from MuttOS capabilities**, which stay the single
  source of truth.
- **Our own serve view** routes from `request.tenant`'s home page. Page URLs are
  computed from the tenant's slug and the routing mode (path/host), with a
  `/{lang}/` prefix for non-default languages.
- **Deny-by-default admin allowlist** for non-superusers, plus chooser and explorer
  hooks. Any new admin area must be checked for tenant safety and added to the
  allowlist deliberately, with an isolation test.
- **Custom image and document models** from day one, with global tags removed from the
  forms.
- **Private evidence** (verification documents) never goes into Wagtail. It is a
  tenant-owned RLS model with private storage and an authorizing view.

## Consequences

- Wagtail upgrades must re-run `tests/isolation/test_cms_admin_isolation.py`. A new
  admin surface that leaks would show up there, or be blocked by the allowlist.
- Wagtail tables are not under RLS. This is acceptable because they hold public
  content only; the admin controls above plus tests are the boundary.
- Wagtail resolves image and document permissions against its base models
  (`wagtailimages.Image`, `wagtaildocs.Document`) even with custom models.
  Provisioning grants those.
- Changing a tenant's slug needs no content migration.

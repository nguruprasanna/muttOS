# ADR 0001: Modular Django monolith (Django + Wagtail + PostgreSQL), no FastAPI in MVP

- Status: accepted
- Date: 2026-11-30

## Context

The product needs public websites with editorial workflows, admin UX, auth, forms and a
transactional core (sevas, payments, bookings, finance). The team is small, and the
operational budget for small mutts is tiny.

## Decision

Build a single Django application organised as domain apps, deployed as
web/worker/scheduler processes from one image. Wagtail (Phase B) handles public CMS
content only. Business transactions live in explicit Django models with domain
services. Do not introduce FastAPI or microservices in the MVP.

## Consequences

- The CMS, admin, ORM, migrations and auth come mature, so the team moves fast.
- Wagtail is **not** a tenant-security boundary. Isolation is enforced by our models,
  services and PostgreSQL RLS ([ADR 0002](0002-tenant-isolation-rls.md)).
- Clean service interfaces (provider abstractions, explicit `tenant_id` in jobs) keep a
  later extraction possible, e.g. high-volume WhatsApp ingress to a separate service,
  without changing the domain models.

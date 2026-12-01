# Decisions required

Questions that code must **not** answer by itself. The relevant fields and workflows
are built to be configurable. Each entry is resolved by a named owner and recorded in
an ADR.

## Business / governance (from the blueprint)

| # | Decision | Default assumed in code until decided |
|---|---|---|
| B1 | Brand architecture: is `srirayaru.com` the permanent umbrella, or the first network on a generic platform brand? | Generic codebase ("MuttOS"); `PLATFORM_NAME` and `PLATFORM_BASE_DOMAIN` are configuration |
| B2 | Legal contracting party (Svarm vs a dedicated India entity or non-profit) | none in code |
| B3 | Payments: each mutt its own merchant account vs marketplace-linked accounts | per-tenant merchant (recommended); nothing implemented yet |
| B4 | Who has final authority to mark a Sri Raghavendra mutt "official/verified"? | the `platform.verify_tenants` capability (platform admins) |
| B5 | Can the Mantralayam Panchanga be used as a reference, and under what permission? | calendars will be tenant-entered/imported; nothing calculated is authoritative |
| B6 | Accounting scope: simple income/expense vs double-entry from the first paid release | simple model, designed to allow a ledger later |
| B7 | Launch languages | **Decided:** English, Kannada, Tamil, Telugu (`LANGUAGES`). More can be added later in settings. UI-string translations are still pending (T9) |
| B8 | Free-tier sustainability (who pays messaging and payment setup) | none in code |
| B9 | WhatsApp: one central number vs mutt-owned numbers | not implemented (Phase I) |
| B10 | Data residency: India-hosted production | recommended; hosting not chosen |

## Raised during Phase A

| # | Decision | Notes |
|---|---|---|
| T1 | **Platform cross-tenant access.** Support staff and platform reporting need to read across tenants. Options: (a) a separate `muttos_platform` DB role with `BYPASSRLS`, used only by audited platform tooling; (b) a per-tenant break-glass grant, time-boxed and visible to the tenant owner. | **Partly implemented (Phase B):** platform verifiers can read a mutt's onboarding profile and evidence only through `review_packet`/`open_document`, and every read is audited in that mutt's log. Everything else still has no cross-tenant path. Recommend (b) for support access and (a) only for aggregate reporting. |
| T2 | **Initial owner transfer** after field onboarding: who may assign the first `TENANT_OWNER` when a volunteer created the record? | **Implemented as proposed:** a platform verifier assigns the owner by email during review or after verification, only if there is no owner yet. The field volunteer's access ends automatically. Still to decide: who may act as verifier for Sri Raghavendra mutts (B4). |
| T3 | **Suspended tenants**: is read-only staff access right, or should access be fully frozen? | Read-only (`SUSPENDED_ALLOWED`) |
| T4 | **Tradition field**: free text today. Which traditions or sampradayas should be first-class options with their own default calendars and terminology? | Needs domain input |
| T5 | **Verification evidence types** and retention period for uploaded proof documents (DPDP retention) | Phase B, needs CA/legal input |
| T6 | **SMS provider + DLT registration**; production email provider and sending domain | Email via SMTP is live (Mailpit locally). SMS disabled (`OTP_SMS_ENABLED=false`). |
| T8 | **Malware scanning** of uploads (ClamAV sidecar vs a cloud scanning API) | Hook exists; currently a no-op scanner |
| T9 | **UI translations** (Kannada, Tamil, Telugu) of the platform screens. Content translation works now; the interface strings need human translators (no machine translation, per blueprint) | Strings are marked for translation; no `.po` files yet |
| T10 | **Evidence retention**: how long to keep verification documents after approval or rejection (DPDP) | Kept indefinitely for now |
| T11 | **Google Cloud project ownership** and Google OAuth app verification: which legal entity owns the project and passes Google's branding review (needed before live Drive leaves "Testing" mode) | Fake mode locally; live mode ready when credentials are supplied |
| T12 | **Which Google account a mutt should use** (a dedicated mutt account vs a trustee's personal one) and whether Workspace mutts should use **Shared Drives** | The UI recommends the mutt's own account. Shared Drives are not supported yet |
| T13 | **Platform storage provider and region** for production (AWS ap-south-1 vs R2 vs MinIO on our own servers), plus bucket retention and versioning | S3-compatible backend ready |
| T14 | **Plan sizes and prices**: confirm the starting values (Community 2 GB / 50 MB files free; Basic ₹699, 25 GB; Pro ₹2,499, 100 GB) and whether the free plan includes video | Editable at `/platform/plans/` |
| T15 | **Large videos**: anything above 250 MB needs streaming uploads (and ideally a video service with transcoding) | 250 MB hard limit |
| T7 | **MFA method** for privileged roles (TOTP vs WebAuthn vs WhatsApp OTP) | Step-up hook exists |

## Raised during Release 1

| # | Decision | Notes |
|---|---|---|
| R1 | **Anthropic API account and budget** for the AI Studio: who owns the key, monthly cap, data-processing terms | `STUDIO_AI_ENGINE=starter` until a key is supplied. Only public facts are sent |
| R2 | **Google and Microsoft sign-in apps**: which entity registers the OAuth clients (Google consent screen verification, Microsoft Entra app); work accounts allowed? | Simulated locally; production refuses fake mode |
| R3 | **When to open self-registration** to mutt owners, and the token fee for team-built sites | `SELF_REGISTRATION_ENABLED=false` |
| R4 | **Wagtail access for the platform team**: should team members edit mutt pages directly, or only through the studio? | Studio only; superusers can fine-tune |
| R5 | **Who approves AI-written copy** before publishing (team member, mutt owner, or both)? | The team applies and publishes; public visibility still requires verification |

| R6 | **Saligramam showcase facts**: the address and the 1975 installation (by the Pejawar Mutt seer) come from public listings, not the mutt. Timings and phone could not be confirmed. Who confirms with the mutt office before anything goes public? | The site says details are being confirmed. Photos are labelled illustrations |
| R7 | **YouTube thumbnails** load from `i.ytimg.com`, which shows visitors' IP addresses to Google. Acceptable, or should thumbnails be copied to our own storage? | Thumbnails from YouTube; the player loads only on tap (privacy-enhanced mode) |

## Raised during Phase D

| # | Decision | Notes |
|---|---|---|
| D1 | **80G receipt wording**: confirm with a CA the exact statement printed when a mutt is 80G-approved, and whether Form 10BE needs extra fields (donor address, PAN rules) | Current text states only what the mutt recorded (approval, URN, validity, PANs). Never printed on seva payments or foreign contributions |
| D2 | **PDF receipts in Kannada / Tamil / Telugu**: embed Noto fonts with complex-script shaping (WeasyPrint or HarfBuzz) so names print in their own script | The web receipt shows the original script. The PDF replaces non-Latin letters |
| D3 | **Receipt numbering**: is one series per mutt per financial year right, or do mutts need separate series (sevas vs donations, per counter)? | One gapless series per FY: `2026-27/00001` |
| D4 | **Refunds** for cancelled paid sevas: who approves, cash or online, and time limits | Phase E: refunds need accounts approval (`finance.approve`); partial or full; the booking must be cancelled first. **Still open:** time limits and cancellation charges per mutt |
| D5 | **Devotee data retention** and consent wording (DPDP): how long to keep phone numbers, gotra and nakshatra, and whether to ask consent at the counter | Kept; messages beyond receipts only with consent (`accepts_messages`) |
| D6 | **Matha Panchanga** (see B5): may mutts import the official Panchanga file, and in which format? | CSV/ICS import exists. The platform never calculates dates |
| D7 | **Seva rules** such as no sevas on Ekadashi or eclipses: confirmed per mutt, never assumed | Configured per seva (tags) and per date (calendar). Defaults allow sevas |

## Raised during Phase E

| # | Decision | Notes |
|---|---|---|
| E1 | **Amount-filled UPI QR**: may the platform generate a QR (NPCI `upi://pay` link) from the mutt's UPI ID? Some UPI IDs (personal or non-merchant) may refuse amounts or show warnings | Off by default; the mutt's own uploaded QR is always shown. Check with the mutt's bank |
| E2 | **Bank statement formats**: which banks do the pilot mutts use? The CSV parser finds Date / Credit / Narration / Ref columns by common names | Tested with HDFC/SBI-style layouts. A per-bank column mapping can be added when a real export fails |
| E3 | **Payment-aggregator classification**: mutts use their own Razorpay/Cashfree merchant accounts and their own UPI QR, so the platform never receives the money. Confirm with the providers and counsel that this model needs no PA licence and suits religious institutions | Nothing is split or routed through the platform. Razorpay Route / Cashfree Easy Split are not used |
| E4 | **Online donation declaration**: the donate form asks the donor to confirm "from my own funds in India (not a foreign contribution)". Confirm the wording with a CA; decide whether NRIs paying from Indian (NRO/NRE) accounts are allowed | Online donations are recorded as domestic only. Foreign contributions remain counter-only with a recorded FCRA basis |
| E5 | **Refunds of direct UPI money**: the mutt sends the money back itself and records the UTR. Who may do this, and is a second approver needed above an amount? | Accounts approval only; no amount threshold yet |
| E6 | **Receipts for refunded payments**: should a fully refunded seva's receipt be marked void (it stays valid today, with the refund recorded separately)? Refunded donations are voided | Seva receipts stay valid; the refund appears in Payments |
| E7 | **Gateway fees**: who bears gateway charges (mutt, or added to the devotee's amount)? | The devotee pays the listed amount; fees are deducted by the gateway at settlement and recorded |
| E9 | **Plan billing** (the mutt paying the Sri Rayaru team for a paid plan): which account receives it, invoices/GST, and whether to automate renewals | Not built. Platform admins assign plans and "paid until" dates by hand. Phase E covers only devotees paying mutts |
| E8 | **Hold time** for online seva payment (`PAYMENT_HOLD_MINUTES`, 30) and how long a UPI claim may hold a place unverified | 30 minutes; a UPI claim holds the place until checked or until the day passes |

## Raised during Phase F

| # | Question | Current behaviour |
|---|---|---|
| F1 | **Advance / part payment**: many halls take an advance and the balance before the event. Is this needed for the pilot mutts? | The full rent and deposit are paid at booking (or held for up to 7 days). No part payments |
| F2 | **GST on hall and room rent**: rent from letting halls or rooms may attract GST depending on the institution, the amount per day and exemptions. A CA must advise each mutt | The platform does not compute or print GST. The receipt shows rent and deposit only |
| F3 | **Deposit accounting**: a refundable deposit is not income. Should it get a separate receipt or voucher, and how should a kept deposit be recorded? | One receipt shows rent and deposit separately. A kept amount is recorded on the booking with its reason |
| F4 | **Cancellation policy defaults** for new halls | None. The rent is not refunded unless the mutt adds rules; the deposit is always returned on cancellation. The sample mutt's 30-day 90 % / 7-day 50 % rules are illustrative only |
| F5 | **Devotee self-service**: may devotees cancel or change a booking online? | No. The devotee contacts the office; staff with `reservation.manage` cancel |
| F6 | **Identity proof for rooms** (as some mutts require) and limits such as "no single-person rooms" | Not collected or enforced. Mutts write such rules in the rules text, and the office checks at check-in |
| F7 | **Free plan limit**: the blueprint says "— or 1 hall" for the smallest plan | Free plans may offer 1 hall or room (`max_resources`); paid plans have no limit. Platform admins can change this per plan |
| F8 | **Phone hold length** (at most 7 days) and its release time (8 pm on the chosen day) | As stated; the office picks the day |

**Product owner's answers (2026-12-01): built in a later phase, recorded here.**

- **F1, the booking flow:** a booking becomes a **request**. The mutt confirms it
  offline, then sends a payment request. Full or partial payment follows the mutt's
  confirmation.
- **F2, GST:** a per-mutt flag set by the mutt's admin. Nothing is computed until the
  admin switches it on.
- **F3, deposits:** a deposit gets its own receipt.
- **F4, cancellation:** agreed with the mutt and done by the mutt admin for now.
  Devotees may cancel themselves later.
- **F5, devotee self-cancellation:** later.
- **F6, identity proof:** offline for now. Devotees have no login today; they book with
  name and mobile number. A devotee login, where proofs could be uploaded, would be a
  separate feature.
- **F7, the free-plan limit of one hall or room:** agreed.
- **F8, phone holds:** 3 days normally, 7 days at most.

## Never decided in code (needs a CA or lawyer)

- 80G eligibility of any donation type (Form 10BD/10BE obligations)
- FCRA eligibility: foreign contributions stay **disabled by default**
- Trust or legal-entity classification of a mutt
- Payment-aggregator classification of any money flow
- Ritual rules (which sevas are allowed on which days): tenant configuration only

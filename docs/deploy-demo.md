# The shared demo server (muttos.srirayaru.com)

A private demo for invited testers. Everything runs from this repository with Docker,
behind the server's existing **Caddy**, which adds HTTPS and one **shared tester
password**.

| Address | What |
|---|---|
| `https://muttos.srirayaru.com/` | The platform (team console, AI Studio) |
| `https://muttos.srirayaru.com/<location>/` | Each mutt's website, e.g. `/sample-bengaluru/`; its admin at `/<location>/manage/` |
| `https://mailpit.srirayaru.com/` | The demo's inbox: **every** email the demo sends lands here, including sign-in codes |

## How it is protected

- **Shared password.** Caddy asks for the shared username/password before anything
  on either address, so strangers and search engines see nothing (`X-Robots-Tag:
  noindex`). Payment webhooks and `/healthz/` are exempt: machines cannot type a
  password, and both are safe without one.
- **Production settings** (`config.settings.demo` builds on `config.settings.prod`):
  HTTPS only, secure cookies, HSTS, generated secrets, no debug pages, row-level
  security, no fake "Continue with Google". Three demo-only exceptions:
  - all email goes to Mailpit; the demo refuses any real mail server, so test data
    can never email real people;
  - the **test payment gateway** is on; no real money can move;
  - Google Drive runs as a local simulation.
- **Signing in.** Testers enter an email address, open Mailpit, and type the 6-digit
  code. Anyone with the shared password can read every code, so the demo must hold
  **only fictional data**, and the password is for trusted testers only.

## One-time set-up on the server

Prerequisites: Docker with the compose plugin, git, and the existing Caddy. The
server needs about 2 vCPU and 4 GB RAM.

1. **DNS:** point A (and AAAA, if the server has IPv6) records for
   `muttos.srirayaru.com` and `mailpit.srirayaru.com` at the server.
2. **Code:**
   ```bash
   git clone <this repository> muttos && cd muttos
   git checkout release-1-ai-studio
   ```
3. **Secrets:** `make demo-env`. This creates `.env.demo` (mode 600) with random
   passwords and keys. Keep it on the server only; it is git-ignored and never baked
   into the image.
4. **Start:**
   ```bash
   make demo-up     # builds the production image, starts 7 containers, migrates
   make demo-seed   # optional: the fictional sample mutts, halls, sevas, payments
   ```
   Only two ports are opened, both on 127.0.0.1:
   - `8100`: the site, served by an internal nginx in front of gunicorn;
   - `8125`: Mailpit.
5. **Caddy:**
   - make the password hash with `caddy hash-password` and type the shared password;
   - add the two blocks from [`docker/caddy/Caddyfile.demo`](../docker/caddy/Caddyfile.demo)
     to the server's Caddyfile, with that hash;
   - run `caddy reload` (or `systemctl reload caddy`). Caddy fetches the certificates
     itself.

   If Caddy itself runs in Docker, `127.0.0.1` inside it is not the server. Use
   `host.docker.internal:8100` (add `extra_hosts: ["host.docker.internal:host-gateway"]`
   to Caddy's compose service), or attach Caddy to the `muttos-demo_default` network
   and use `nginx:8080` and `mailpit:8025`.
6. **Check:**
   - open `https://muttos.srirayaru.com/`; the browser asks for the password;
   - `curl https://muttos.srirayaru.com/healthz/ready` should return `"status": "ok"`;
   - `/healthz/worker` turns `ok` within a minute.

## Sample sign-ins (after `make demo-seed`)

Sign in at `/accounts/login/` with one of these, then read the code in Mailpit:

| Email | Can do |
|---|---|
| `platform-admin@example.test` | the whole platform: verify mutts, plans, AI Studio |
| `owner@sample-bengaluru.example.test` | everything in the sample mutt |
| `seva-operator@sample-bengaluru.example.test` | counter: sevas, donations, hall bookings |
| `finance-approver@sample-bengaluru.example.test` | payments, refunds, deposits |
| `content-editor@sample-bengaluru.example.test` | website content |

Other roles follow the same pattern: `tenant-manager@`, `finance-operator@`,
`auditor@`… `@sample-bengaluru.example.test`. The platform admin can add testers to
the platform team (Studio → Team). There is no screen yet for adding staff to a mutt,
so testers use the sample accounts. Codes always arrive in Mailpit, never in a real
inbox.

## Day to day

```bash
git pull && make demo-up   # deploy a new version (migrations run automatically)
make demo-logs             # follow web / worker / scheduler logs
make demo-backup           # database dump into backups/ (keep it on the server)
make demo-down             # stop; data stays in Docker volumes
```

Data lives in the Docker volumes `muttos-demo_pgdata`, `_media` and `_private_media`.
`docker compose -f docker-compose.demo.yml down -v` would delete it all. Never run that
by accident.

## Not for real mutts

This is a demo. Before a real mutt goes live, production needs:
- a real email provider (`config.settings.prod` refuses Mailpit);
- the mutt's real payment keys, with the test gateway off;
- backups off the server;
- the Phase J hardening.

# Email (sign-in codes, later receipts and notifications)

Email goes through Django's mail system, so **any SMTP server works by editing `.env`**.
No code changes are needed. SMS sign-in is **off** (`OTP_SMS_ENABLED=false`) until DLT
registration and an SMS provider exist. The login form then asks for an email address
only, and the service layer refuses phone numbers too.

## How delivery works

- `OTP_PROVIDER=email`: the code is emailed. `OTP_PROVIDER=mock`: the code is printed to
  the web log (no email at all).
- The email is sent **before** the code is saved. If the SMTP server fails, nothing is
  stored and the user immediately sees "We could not send the code just now". They never
  wait for a code that will not arrive.
- Neither the code nor the address is ever logged. Logs record only `otp.email_sent` or
  `otp.email_failed` and the error type.
- Templates: `templates/identity/email/otp_*` (subject, text, HTML), translatable.

## Local development: Mailpit (default, free, nothing leaves your machine)

`docker compose up` starts Mailpit. Every email the app sends is caught there.

- Inbox: **http://localhost:8025**
- `.env`: `EMAIL_HOST=mailpit`, `EMAIL_PORT=1025`, no TLS, no password.

## Free SMTP for testing real delivery

Limits change, so check each provider's pricing page before relying on them.

| Option | Good for | Free allowance (at time of writing) | Notes |
|---|---|---|---|
| **Mailpit** | dev, CI | unlimited | catches mail locally; nothing delivered |
| **Mailtrap Email Testing** | shared staging inbox | small monthly quota | cloud catch-all inbox; nothing delivered to real people |
| **Brevo** (ex-Sendinblue) | real delivery to testers | ~300 emails/day | verify a sender address or domain; SMTP key from the dashboard |
| **Resend** | real delivery, simple setup | ~100/day, ~3,000/month | needs a domain you own (DNS records) |
| **Gmail + App Password** | quick personal test only | ~500/day | needs 2-step verification on the account; sends as your Gmail; **not for production** |

### `.env` snippets

Brevo:
```env
EMAIL_HOST=smtp-relay.brevo.com
EMAIL_PORT=587
EMAIL_USE_TLS=true
EMAIL_HOST_USER=<your Brevo SMTP login>
EMAIL_HOST_PASSWORD=<your Brevo SMTP key>
DEFAULT_FROM_EMAIL="Sri Rayaru Mutt Network <verified-sender@yourdomain>"
```

Resend:
```env
EMAIL_HOST=smtp.resend.com
EMAIL_PORT=587
EMAIL_USE_TLS=true
EMAIL_HOST_USER=resend
EMAIL_HOST_PASSWORD=<Resend API key>
DEFAULT_FROM_EMAIL="Sri Rayaru Mutt Network <no-reply@yourdomain>"
```

Gmail (personal testing only):
```env
EMAIL_HOST=smtp.gmail.com
EMAIL_PORT=587
EMAIL_USE_TLS=true
EMAIL_HOST_USER=you@gmail.com
EMAIL_HOST_PASSWORD=<16-character app password>
DEFAULT_FROM_EMAIL="Sri Rayaru Mutt Network <you@gmail.com>"
```

Apply the change with `docker compose up -d web worker`, which recreates the containers
so they pick up the new `.env`.

## Production checklist

1. Use a transactional provider such as Amazon SES (Mumbai), Zoho ZeptoMail, Postmark or
   Brevo paid, sending from your own domain (e.g. `no-reply@srirayaru.com`).
2. Publish **SPF, DKIM and DMARC** records for that domain, or codes will land in spam.
3. Put credentials in the secret manager, never in the repo.
4. Production refuses to start with `EMAIL_HOST=mailpit/localhost`, `OTP_PROVIDER=mock`
   or `OTP_SMS_ENABLED=true` (there is no SMS provider yet).

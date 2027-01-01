# Mail and notification system plan

## Goal

Send notifications to users by email. The first use is the password reset link.
Later uses are chat events, account changes, region request updates and
superuser announcements. Each notification email must be easy to template,
safe to retry and off the request path so a slow mail server never slows the
API.

## What exists now

- `backend/app/services/mail.py` sends plain-text email over SMTP.
- SMTP is configured with environment variables: `SMTP_HOST`, `SMTP_PORT`,
  `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS`, `MAIL_FROM`.
- `FRONTEND_URL` is used to build links in email.
- `POST /auth/password-reset/request` checks the email, creates a single-use
  token and sends an email whose body is **only the reset link**.
- `GET /auth/password-reset/validate` and `POST /auth/password-reset/confirm`
  check and use the token. Only a SHA-256 hash of the token is stored, and
  tokens expire after 30 minutes (`PASSWORD_RESET_EXPIRE_MINUTES`).
- If no SMTP server is configured, `EXPOSE_PASSWORD_RESET_LINK=true` returns
  the link in the response for local development. Keep it `false` in
  production.

## Target architecture

```
event (reset, chat, region update, ...)
        |
        v
notification service  -->  email_outbox table  -->  worker  -->  SMTP / provider API
        |
        +--> optional in-app notifications table
```

1. **Event producer**: the endpoint or WebSocket handler writes a notification
   row in the same database transaction as the action. It does not call SMTP
   directly.
2. **Outbox**: one row per email to send. Fields: `id`, `user_id`, `template`,
   `payload` (JSON), `status` (`pending`, `sent`, `failed`), `attempts`,
   `next_attempt_at`, `last_error`, `created_at`, `sent_at`. The unique key
   `(user_id, template, dedupe_key)` blocks duplicate sends on retries.
3. **Worker**: an async loop in long-lived processes (same pattern as
   `purge_expired_messages`) or a scheduled job on serverless. It claims
   `pending` rows with `FOR UPDATE SKIP LOCKED` on Postgres, renders the
   template, sends through the mail provider and updates the status. Retries
   use exponential backoff, for example 1m, 5m, 30m, 2h, 6h, with at most 5
   attempts.
4. **Provider layer**: keep `send_email(to, subject, body)` as the single
   interface. Add an HTTP provider (Resend, SendGrid or Postmark) behind the
   same function if SMTP is not enough. Provider keys stay in environment
   variables and never in code.
5. **Templates**: plain text first, then HTML with a text fallback. Use
   `string.Template` or Jinja2 (already a transitive Alembic dependency) and
   render server-side. Always HTML-escape values from users. Keep the reset
   email as only the link.

## Security and privacy

- Never log reset tokens, provider keys or full email bodies. Log `user_id`
  and `template` only.
- Keep rate limits on every trigger (`password_reset_limiter`,
  `password_reset_confirm_limiter`). Add a per-user cap for notifications.
- Use a dedicated sender domain and set up SPF, DKIM and DMARC before sending
  real traffic. Use a subdomain such as `mail.example.com` for transactional
  mail to protect the main domain reputation.
- Add an unsubscribe link and a `notifications_enabled` / per-category
  preference on the user. Security and account emails (password reset,
  email change) cannot be disabled.
- Keep links short-lived and single-use. For password reset, keep 30 minutes
  and hash the token in the database.
- Do not reveal whether an email is registered on public endpoints, except
  where the product needs it (the current reset step returns 404 on purpose).
- Limit payload size. Store a reference (message id, region request id), not
  a full copy of chat text.

## Data model sketch (future migration)

- `notifications`: `id`, `user_id` (FK users, cascade), `kind`, `title`,
  `body`, `link_path`, `read_at`, `created_at`. Index on `(user_id,
  created_at)`.
- `email_outbox`: `id`, `user_id`, `template`, `dedupe_key`, `payload_json`,
  `status`, `attempts`, `next_attempt_at`, `last_error`, `created_at`,
  `sent_at`. Index on `(status, next_attempt_at)`.
- `notification_preferences`: `user_id`, `kind`, `email_enabled`,
  `in_app_enabled`, primary key `(user_id, kind)`.

## API sketch

- `GET /notifications` - signed-in user, paginated, newest first.
- `POST /notifications/{id}/read` - mark one as read.
- `POST /notifications/read-all` - mark all as read.
- `GET /users/me/notification-preferences` and
  `PUT /users/me/notification-preferences` - read/update email categories.
- `POST /admin/notifications/broadcast` - superuser only, creates outbox rows
  for all active users. Requires a preview step and a hard 24-hour rate cap.

## Phased delivery

### Phase 1 - foundation (done in this change)

- SMTP sender service and config.
- Password reset email with only the link.
- Tests for email body, token expiry/use and validation.

### Phase 2 - outbox and worker

- Add `email_outbox` model and migration.
- Move password reset mail to the outbox and run the worker loop.
- Add retry/backoff, idempotency key and an admin view of failed rows.
- Tests: worker sends once, retries on failure, stops after max attempts.

### Phase 3 - notification center

- Add `notifications` and `notification_preferences` tables.
- Trigger notifications on: region request submitted/approved/rejected, new
  direct message (digest, not one mail per message), account deactivated or
  email changed.
- Add a bell menu in the top bar and a `Notifications` page.
- Tests: preferences block email but not in-app, security emails always send.

### Phase 4 - templates and deliverability

- HTML + text templates, consistent footer and unsubscribe link.
- DMARC/SPF/DKIM records, bounce and complaint handling from the provider
  webhook, suppression list for hard bounces.
- Metrics: sent, delivered, bounced, failed, retry count. No message content
  in logs.

### Phase 5 - broadcast and operations

- Superuser broadcast with preview, audience filter (active users, group,
  region) and audit log.
- Runbook: rotate SMTP/provider keys, replay failed outbox rows, disable
  sending with one flag.

## Test plan

- Unit: template rendering and email body; token hashing and expiry.
- API: reset flow, unknown email, invalid email, reused/expired token,
  rate limits, mail failure returns 503.
- Worker: outbox claim, retry backoff, dedupe key, provider failure.
- Integration: SMTP test server or mocked provider for one send per template.
- CI: keep mail mocked. No real credentials in tests or logs. `gitleaks`
  must stay green.

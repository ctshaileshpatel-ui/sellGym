# sellGym Data & Privacy Inventory (Verified Code Audit)

**Product:** sellGym (operated by CodeTheorem, India)  
**Audit Date:** December 12, 2026  
**Sources Audited:** `app/routers/gmail_oauth.py`, `app/routers/app_oauth.py`, `app/routers/inbox.py`, `app/routers/http_email.py`, `app/routers/auth.py`, `app/sender.py`, `app/unibox.py`, `app/notifications.py`, `app/models.py`, `app/security.py`, `app/ai_classifier.py`, `app/retention.py`, `app/telemetry.py`, `app/routers/system_health.py`

> Every legal and compliance statement published under `/marketing` is strictly grounded in what the codebase currently implements below.

---

## 1. Google OAuth 2.0 Scopes Requested

### A. Inbox Connection Flow (`app/routers/gmail_oauth.py`)
Used when a user connects a Gmail / Google Workspace inbox (`GET /oauth/google/authorize` & `GET /oauth/google/callback`) to send outreach campaigns and sync replies in Unibox:
- **`https://mail.google.com/`** (`GMAIL_SCOPE`, **Restricted**) — Full Gmail mailbox access via Gmail API (send emails, list/fetch threads & messages, sync history, register push watch).
- **`https://www.googleapis.com/auth/userinfo.email`** (`USERINFO_EMAIL_SCOPE`, **Non-sensitive**) — Read the primary Google email address via `GET https://www.googleapis.com/oauth2/v2/userinfo` to label and store the connected `Inbox`.

*(Note: `GET /api/gmail/permissions` in `app/routers/gmail_oauth.py` inspects previously stored scopes against `gmail.send`, `gmail.readonly`, `gmail.modify`, `gmail.compose`, `gmail.labels`, `gmail.settings.basic`, `userinfo.email`, and `userinfo.profile`, though the authorization redirect currently requests `https://mail.google.com/` + `userinfo.email`.)*

### B. App Login / Sign-Up Flow (`app/routers/app_oauth.py`)
Optional "Sign in with Google" for the application itself (`APP_GOOGLE_SCOPES`):
- **`openid`**, **`email`**, **`profile`** — Authenticate user identity (`sub`, `email`, `name`).
- **`https://www.googleapis.com/auth/userinfo.email`** — Fetch verified email from `GET https://www.googleapis.com/oauth2/v3/userinfo`.
- **`https://www.googleapis.com/auth/gmail.send`** (**Sensitive**) — Stores notification OAuth tokens on `User` (`notif_access_token`, `notif_refresh_token`) so `app/notifications.py` can optionally email system/lead alerts from the user's own Gmail account.

---

## 2. Every Google / Gmail API Call & Purpose

| Endpoint / Method | Module | Trigger / Feature | Why Needed |
| --- | --- | --- | --- |
| `POST https://oauth2.googleapis.com/token` | `app/routers/gmail_oauth.py`, `app/routers/app_oauth.py`, `app/notifications.py` | OAuth callback & token expiry | Exchange authorization code for access/refresh tokens and refresh expired access tokens. |
| `GET https://www.googleapis.com/oauth2/v2/userinfo` & `v3/userinfo` | `app/routers/gmail_oauth.py`, `app/routers/app_oauth.py` | OAuth callback | Resolve the user's primary Gmail address (`email`) and Google subject ID (`sub`). |
| `gmail.users().messages().send` | `app/sender.py` (`_send_via_gmail`) | Scheduled campaign send, Unibox reply, `Send Test` | Deliver outbound campaign emails and follow-up replies using user's connected Gmail inbox (preserving `threadId` and RFC 822 headers). |
| `POST https://gmail.googleapis.com/gmail/v1/users/me/messages/send` | `app/notifications.py` | Alert notification emails | Send opt-in in-app alert emails via the user's app-login Gmail token. |
| `GET https://gmail.googleapis.com/gmail/v1/users/me/messages/{id}` | `app/sender.py` (`metadataHeaders=["Message-Id"]`), `app/unibox.py` | Post-send & Unibox sync | Retrieve the real RFC `Message-ID` after send for `In-Reply-To`/`References` follow-up threading, and sync thread message metadata/bodies into local Unibox cache. |
| `GET https://gmail.googleapis.com/gmail/v1/users/me/profile` | `app/unibox.py`, `app/routers/system_health.py` | Unibox sync & System Health check | Verify token health and obtain baseline `historyId` / mailbox email address. |
| `GET https://gmail.googleapis.com/gmail/v1/users/me/messages` | `app/unibox.py` | Initial Unibox sync & backfill | List recent message IDs within the backfill window (`BACKFILL_WINDOW_DAYS`). |
| `GET https://gmail.googleapis.com/gmail/v1/users/me/threads/{thread_id}` | `app/unibox.py` | On-demand Unibox thread view / hydration | Load conversation replies and full email bodies when a user opens a thread in Unibox. |
| `GET https://gmail.googleapis.com/gmail/v1/users/me/history` | `app/unibox.py` | Periodic incremental sync (`unibox_sync`) | Detect incoming prospect replies since `last_history_id` to trigger `stop_on_reply` and notify the user. |
| `POST https://gmail.googleapis.com/gmail/v1/users/me/watch` | `app/unibox.py` | Optional Google Cloud Pub/Sub push setup | Subscribe mailbox change notifications to `/api/unibox/gmail/push` when Pub/Sub is configured. |

**Negative Guarantees Verified in Code:**
- sellGym **never** uses Gmail data for advertising or user profiling.
- sellGym **never** sells Google user data or prospect lists to third parties.
- sellGym **never** sends Google user data to train third-party or proprietary AI/ML models. (Optional AI reply classification in `app/ai_classifier.py` is disabled by default and only calls a customer-configured BYO LLM API provider if explicitly enabled in Settings.)
- Human engineers do not read user Gmail messages except at user request for troubleshooting, security abuse investigation, or legal obligation.

---

## 3. Stored User Data, Location, & Encryption at Rest

| Data Category | DB Table(s) / Columns | Encryption at Rest (App-Level) | Retention / Deletion |
| --- | --- | --- | --- |
| Account credentials & API keys | `app_user` (`username`, `email`, `password_hash`, `role`), `api_key` (`key_hash`) | Passwords: `bcrypt` (12 rounds). API keys: HMAC-SHA256 (`hash_api_key`). App-login OAuth notification tokens (`notif_access_token`, `notif_refresh_token`): `EncryptedText` (**Fernet AES-128-CBC + HMAC-SHA256** when `QUICKLY_ENCRYPTION_KEY` is configured). | Retained until account deletion request via support; API keys revocable in-app. |
| Connected Gmail Inbox OAuth tokens | `gmail_account` (`google_email`, `access_token`, `refresh_token`, `token_expiry`, `scopes`), linked to `inbox` | **Plaintext SQL `Text` columns** inside hosted TLS-encrypted Postgres (**Gap #1**). | Deleted immediately on `DELETE /api/gmail/accounts/{id}` or `DELETE /api/inboxes/{id}` (cascades). |
| Microsoft / Office 365 tokens | `office365_account` (`access_token`, `refresh_token`) | **Plaintext SQL `Text` columns** (**Gap #1**). | Deleted when inbox is deleted (`cascade="all, delete-orphan"`). |
| SMTP / IMAP & HTTP Email API credentials | `smtp_account` (`smtp_password`, `imap_password`), `http_email_account` (`api_key`) | `EncryptedText` (**Fernet**) when `QUICKLY_ENCRYPTION_KEY` is set. | Deleted when inbox is deleted. |
| Mirrored Gmail messages & attachments (Unibox) | `gmail_thread`, `gmail_message` (`headers_json`, `snippet`, `body_plain`, `body_html`), `gmail_attachment` (`filename`, `mime_type`, `data`) | Plaintext SQL `Text` / `LargeBinary` in hosted Postgres. | Cascade-deleted automatically when the parent `Inbox` is deleted (`DELETE /api/inboxes/{id}`). |
| Lead / Prospect lists uploaded by users | `lead` (`email`, `name`, `custom_data` JSON), `campaign_lead`, `custom_email_override` | Plaintext SQL in hosted Postgres; scoped per tenant via `owner_id` (Phase 3). | Users can delete leads individually or in bulk anytime in UI / API. |
| Campaign templates & sent email logs | `campaign`, `sequence`, `email_log` (`subject`, `body`, `message_id`, `thread_id`), `lead_reply` | Plaintext SQL in hosted Postgres; campaigns scoped by `owner_id`. | Cascade-deleted when campaign is deleted. |
| Open/Click tracking & notification events | `email_open` (`ip_address`, `opened_at`), `email_click` (`ip_address`, `clicked_at`), `tracked_link`, `notification` | Plaintext SQL in hosted Postgres. | Automated sweep (`app/retention.py`): `EmailOpen` & `EmailClick` pruned after **365 days** (`QUICKLY_TRACKING_RETENTION_DAYS`); `Notification` pruned after **90 days** (`QUICKLY_NOTIFICATION_RETENTION_DAYS`). |
| Security & session IP logs | `known_ip` (IP heartbeats), HTTP cookies (`access_token`, `refresh_token` — `HttpOnly`, `Secure`, `SameSite=lax`) | Cookies signed via HS256 JWT; raw debug MIME logs (`QUICKLY_DEBUG_MAIL_LOGS`) default **OFF**. | `known_ip` purged or replaced as session data; raw mail logs disabled. |

---

## 4. Third Parties / Sub-Processors

1. **Vercel** (`sell-gym-weld.vercel.app`) — Static edge CDN hosting for the public marketing website and privacy-preserving **Vercel Web Analytics** (`@vercel/analytics`, aggregate pageview telemetry without third-party ad cookies).
2. **Render** (`sellgym-6022.onrender.com`) — Application container hosting for the FastAPI backend, APScheduler send queue, and React dashboard SPA.
3. **Supabase (PostgreSQL)** — Primary cloud relational database hosting tenant, campaign, lead, token, and Unibox mirror tables (TLS in transit).
4. **Google LLC (Gmail API / Google OAuth 2.0)** — Authentication and email delivery/sync only for users who connect a Google account or Gmail inbox.
5. **Microsoft Corporation (Microsoft Graph / Entra ID)** — Only if the user connects an Outlook / Office 365 inbox or Microsoft login.
6. **Customer-Selected Email API / SMTP Relays (Resend, Brevo, SendGrid, or user SMTP/IMAP host)** — Processes outbound emails only when configured by the customer for that specific inbox.
7. **Customer-Configured Optional AI Provider (BYO Key via `any_llm`)** — Only invoked if the customer explicitly enters an API key and enables `reply_classifier` (`app/ai_classifier.py`). Never receives data unless turned on by the user.
8. **Optional Usage Telemetry (`app/telemetry.py`)** — Contains a hardcoded URL (`telemetry.shortformfunnels.com`) but **sends nothing when `DEFAULT_TELEMETRY_KEY` / `QUICKLY_TELEMETRY_KEY` is unset** (which is empty by default). When enabled with a key, sends only coarse aggregate scale metrics and salted hashes—never emails, names, bodies, or IPs.

---

## 5. Honest Gaps to Fix (Engineering Backlog)

> Per policy, no backend code was modified for these items in this compliance pass; each gap is transparently accounted for in the legal copy and documented here for remediation before final Google OAuth verification submission.

1. **`GmailAccount` & `Office365Account` tokens use plain `Column(Text)` instead of `EncryptedText` (`app/models.py`):**  
   - **Impact:** Unlike `User.notif_access_token` and `HttpEmailAccount.api_key` (which use Fernet `EncryptedText`), `gmail_account.access_token`, `gmail_account.refresh_token`, `office365_account.access_token`, and `office365_account.refresh_token` are not yet app-layer Fernet-encrypted.  
   - **Fix:** Change those four columns in `app/models.py` to `EncryptedText` (Fernet's `decrypt()` already passes through legacy plaintext non-destructively!).
2. **No self-serve Account Deletion Endpoint (`DELETE /api/auth/me`):**  
   - **Impact:** Users can delete inboxes, leads, and campaigns in the dashboard, and revoke Google access, but must email `[YOUR_SUPPORT_EMAIL]` to delete their `app_user` row completely.  
   - **Fix:** Add `DELETE /api/auth/me` (cascading all owned `Inbox`, `Campaign`, `Lead`, `Webhook`, `APIKey`, `Notification`, and `User` rows).
3. **`disconnect_gmail` does not call Google's Revocation Endpoint (`app/routers/gmail_oauth.py`):**  
   - **Impact:** `DELETE /api/gmail/accounts/{id}` removes tokens from Postgres locally, but does not POST to `https://oauth2.googleapis.com/revoke?token=...`. Also, `DELETE /api/gmail/accounts/{id}` currently leaves the `Inbox` row with `provider="resend"` rather than explicitly removing unless the user clicks Delete Inbox (`DELETE /api/inboxes/{id}`).  
   - **Fix:** Call `https://oauth2.googleapis.com/revoke` best-effort when disconnecting/deleting a Gmail inbox, and scope `list_gmail_accounts` / `disconnect_gmail` / `check_gmail_permissions` in `app/routers/gmail_oauth.py` with `owner_clause` / `ensure_owner` for full multi-tenant parity.
4. **Restricted Scope Requirement (`https://mail.google.com/`):**  
   - **Impact:** Requesting `https://mail.google.com/` places the app under Google **Restricted Scope Verification**, which requires passing a paid **CASA Tier 2 Security Assessment** in addition to standard brand & homepage verification.  
   - **Options:** Either complete CASA Tier 2 for Unibox Gmail sync (`https://mail.google.com/` or `gmail.send` + `gmail.readonly`), **OR** drop Gmail read/sync scope if using `gmail.send` (**Sensitive Scope — NO CASA audit required**) plus IMAP for reply sync.
5. **Custom Domain & Redirect URI Consistency (`render.com` vs `vercel.app`):**  
   - **Impact:** Currently the marketing site lives on `https://sell-gym-weld.vercel.app` while the app & OAuth callback live on `https://sellgym-6022.onrender.com`. Google OAuth Branding verification requires **Authorized Domains** to list every domain hosting the homepage, privacy policy, terms, and OAuth redirect URI (e.g., `vercel.app` / custom domain AND `onrender.com` — note Google prefers custom owned domains verified via Google Search Console rather than shared `.onrender.com` / `.vercel.app` subdomains!).

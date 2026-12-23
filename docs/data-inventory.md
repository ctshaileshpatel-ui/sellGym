# sellGym Data & Privacy Inventory (Verified Code Audit)

**Product:** sellGym (`https://www.sellgym.in` & `https://app.sellgym.in`, India)  
**Updated Audit Date:** December 18, 2026  
**Sources Audited:** `app/routers/gmail_oauth.py`, `app/routers/app_oauth.py`, `app/routers/inbox.py`, `app/routers/office365_oauth.py`, `app/routers/leads.py`, `app/routers/unibox.py`, `app/routers/system_health.py`, `app/sender.py`, `app/unibox.py`, `app/models.py`, `app/security.py`, `app/settings_manager.py`, `scripts/encrypt_oauth_tokens.py`

> Every legal and compliance statement published under `/marketing` is strictly grounded in what the codebase implements below.

---

## 1. Google OAuth 2.0 Scopes Requested

### A. Inbox Connection Flow (`app/routers/gmail_oauth.py`)
Used when a user connects a Gmail / Google Workspace inbox (`GET /oauth/google/authorize`, `GET /oauth/connect/{token}`, and `GET /oauth/google/callback`):
- **`https://www.googleapis.com/auth/gmail.send`** (**Sensitive**) — Send campaign emails, scheduled follow-ups, and direct Unibox replies via `users.messages.send`.
- **`https://www.googleapis.com/auth/gmail.readonly`** (**Restricted**) — Identify the connected Gmail address (`users.getProfile`), fetch the Gmail-assigned RFC `Message-ID` header after sending (`users.messages.get(format="metadata")`) for `In-Reply-To`/`References` threading, and sync inbox messages/threads (`users.messages.list`, `users.messages.get(format="full")`, `users.threads.get(format="full")`, `users.history.list`, and optional `users.watch`) to display conversations in Unibox and trigger automatic follow-up cancellation (`stop_on_reply`).

*(Removed `https://mail.google.com/`, `https://www.googleapis.com/auth/gmail.modify`, and `https://www.googleapis.com/auth/userinfo.email` from active authorization URLs. Existing legacy tokens carrying `mail.google.com` or `gmail.modify` continue working seamlessly without forced disconnect.)*

### B. App Login / Sign-Up Flow (`app/routers/app_oauth.py`)
Strictly separated authentication flow (`GET /oauth/app/google/authorize` & `GET /oauth/app/google/callback`):
- **`openid`**, **`email`**, **`profile`** (**Non-sensitive**) — Authenticate user identity (`sub`, verified `email`, `name`) via `GET https://www.googleapis.com/oauth2/v3/userinfo`. Zero Gmail scopes are requested during sign-in.

---

## 2. Every Google / Gmail API Call & Purpose

| Endpoint / Method | Module | Trigger / Feature | Minimum Scope Required |
| --- | --- | --- | --- |
| `POST https://oauth2.googleapis.com/token` | `app/routers/gmail_oauth.py`, `app/routers/app_oauth.py`, `app/sender.py`, `app/unibox.py` | OAuth callback & token refresh | OAuth 2.0 (`offline`) |
| `POST https://oauth2.googleapis.com/revoke` | `app/routers/gmail_oauth.py`, `app/routers/inbox.py` | Disconnect Gmail account / delete inbox (when not shared with another active inbox row) | OAuth 2.0 |
| `GET https://www.googleapis.com/oauth2/v3/userinfo` | `app/routers/app_oauth.py` | Google Sign-In callback (`email_verified == True` enforced) | `openid email profile` |
| `GET https://gmail.googleapis.com/gmail/v1/users/me/profile` | `app/routers/gmail_oauth.py`, `app/unibox.py`, `app/routers/system_health.py` | Connect mailbox identification, sync baseline `historyId`, token probe | `gmail.readonly` |
| `gmail.users().messages().send` | `app/sender.py` (`_send_via_gmail`) | Scheduled campaign send, Unibox reply, `Send Test` | `gmail.send` |
| `GET https://gmail.googleapis.com/gmail/v1/users/me/messages/{id}` (`format=metadata` / `full`) | `app/sender.py` (`metadataHeaders=["Message-Id"]`), `app/unibox.py` | Post-send `Message-ID` lookup, delta reply sync, bounce parsing | `gmail.readonly` |
| `GET https://gmail.googleapis.com/gmail/v1/users/me/messages` (`q=after:... before:...`) | `app/unibox.py` | Initial Unibox sync & backfill within date window | `gmail.readonly` |
| `GET https://gmail.googleapis.com/gmail/v1/users/me/threads/{thread_id}` (`format=full`) | `app/unibox.py` | On-demand Unibox thread view / body hydration | `gmail.readonly` |
| `GET https://gmail.googleapis.com/gmail/v1/users/me/history` | `app/unibox.py` | Periodic incremental sync (`unibox_sync`) & Pub/Sub delta | `gmail.readonly` |
| `POST https://gmail.googleapis.com/gmail/v1/users/me/watch` | `app/unibox.py` | Optional Google Cloud Pub/Sub push registration | `gmail.readonly` |

**Negative Guarantees Verified in Code:**
- sellGym calls **zero** Gmail modify/delete/label/draft endpoints (`messages.modify`, `threads.modify`, `labels.*`, `drafts.*`, `messages.delete`).
- sellGym **never** uses Gmail data for advertising, user profiling, or AI/ML model training.
- sellGym **never** sells Google user data or prospect lists to third parties.

---

## 3. Stored User Data, Encryption at Rest & Deletion

| Data Category | DB Table(s) / Columns | Encryption at Rest (App-Level) | Retention / Deletion |
| --- | --- | --- | --- |
| Account credentials & API keys | `app_user`, `api_key` | Passwords: `bcrypt` (12 rounds). API keys: HMAC-SHA256. | Retained until account deletion request via support; API keys revocable in-app. |
| Connected Gmail & O365 OAuth tokens | `gmail_account`, `office365_account` (`access_token`, `refresh_token`) | **`EncryptedText` (Fernet)** keyed via `QUICKLY_ENCRYPTION_KEY` env var (key never stored in DB by runtime). Dual-read supports legacy plaintext prior to controlled `scripts/encrypt_oauth_tokens.py --apply`. | Purged immediately on `DELETE /api/gmail/accounts/{id}` or `DELETE /api/inboxes/{id}` + best-effort upstream `/revoke`. |
| SMTP / IMAP & HTTP Email API credentials | `smtp_account`, `http_email_account` | `EncryptedText` (**Fernet**) via `QUICKLY_ENCRYPTION_KEY`. | Deleted when inbox is deleted. |
| Mirrored Gmail messages & attachments (Unibox) | `gmail_thread`, `gmail_message`, `gmail_attachment`, `gmail_sync_state` | Hosted TLS-encrypted Postgres; scoped by `Inbox.owner_id`. | Purged immediately on Gmail disconnect (`DELETE /api/gmail/accounts/{id}`) or inbox deletion (`DELETE /api/inboxes/{id}`). |
| Tracking & notifications | `email_open`, `email_click`, `notification` | Hosted TLS-encrypted Postgres. | Automated retention (`app/retention.py`): opens/clicks pruned after **365 days**, notifications after **90 days**. |

---

## 4. Remaining Compliance Backlog

1. **Self-serve Account Deletion Endpoint (`DELETE /api/auth/me`):** Currently disclosed honestly in `/privacy` as processed via support email (`ct.shaileshpatel@gmail.com`) within 30 days; adding a self-serve endpoint remains an optional post-verification enhancement.
2. **CASA Security Assessment (ADA AL1/Tier 2):** Required upon Google Trust & Safety prompt after non-assessment verification checks pass for `gmail.readonly`.

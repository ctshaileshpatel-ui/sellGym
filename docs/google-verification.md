# Google OAuth Verification Pack & Migration Runbook — sellGym

**Product Name (Consent Screen):** `sellGym`  
**Marketing Homepage:** `https://www.sellgym.in`  
**Web Application & OAuth Callback Host:** `https://app.sellgym.in`  
**Support / Contact Email:** `ct.shaileshpatel@gmail.com`  
**Audit Reference:** [docs/data-inventory.md](data-inventory.md)

---

## 1. Final Scope Justification (Ready to Paste into Google Cloud Console)

### Separation of Auth Flows
- **Sign in with Google (`/oauth/app/google/authorize`):** Requests **only** `openid`, `email`, and `profile` for workspace login. Never requests Gmail permissions.
- **Connect Gmail Inbox (`/oauth/google/authorize`):** Requests **only** `https://www.googleapis.com/auth/gmail.send` and `https://www.googleapis.com/auth/gmail.readonly`. (`https://mail.google.com/` and `https://www.googleapis.com/auth/gmail.modify` are NOT requested.)

### Scope A: `https://www.googleapis.com/auth/gmail.send` (Sensitive)
> **Why Gmail Sending Is Necessary:** `sellGym` is a B2B cold outreach and reply-automation SaaS platform. Users connect their own Gmail / Google Workspace account so sellGym can deliver scheduled outreach sequence emails, multi-step follow-ups, test emails, and manual replies composed inside the in-app Unibox (`users.messages.send`). Read-only or profile scopes cannot send email on the user's behalf.

### Scope B: `https://www.googleapis.com/auth/gmail.readonly` (Restricted)
> **Why Gmail Reading Is Necessary:** Automated B2B outreach requires automatic reply detection and follow-up cancellation (`stop_on_reply`) so prospects who reply never receive subsequent automated follow-ups, alongside unified reply management inside Unibox. Specifically, sellGym uses `gmail.readonly` to:
> 1. Confirm the connected mailbox address (`users.getProfile`), eliminating the need for `userinfo.email`.
> 2. Read back the Gmail-assigned RFC `Message-ID` header right after sending (`users.messages.get` with `format=metadata`) so follow-up steps set valid `In-Reply-To` and `References` headers in the same email thread.
> 3. Synchronize recent mailbox activity and full conversation bodies (`users.messages.list` with date-range search queries, `users.messages.get` with `format=full`, `users.threads.get` with `format=full`, `users.history.list`, and optional `users.watch`) to display prospect replies in Unibox, detect mailer-daemon bounces, and immediately cancel queued follow-up emails when a prospect replies.
>
> **Why Narrower Permissions Cannot Work:** `gmail.send` provides zero read, search, or reply-detection access. `gmail.metadata` explicitly forbids email bodies (`format=full`) and message search queries (`q=`), preventing full conversation display in Unibox and bounce content parsing. `sellGym` does not call `messages.modify`, `threads.modify`, `labels`, `drafts`, or `delete`, so `gmail.modify` and `mail.google.com` are not requested.

---

## 2. Updated Demonstration Video Checklist (Unlisted YouTube)

**Recording Rules (CRITICAL):**
- Keep Chrome maximized with the **full browser address bar 100% visible and legible** in every shot (`client_id=...`, `scope=...`, `redirect_uri=https://app.sellgym.in/oauth/google/callback`).
- Do **not** cut or skip the OAuth consent flow; revoke prior test permissions at `https://myaccount.google.com/permissions` before recording.
- Upload to YouTube as **Unlisted**.

### Shot-by-Shot Walkthrough
1. **Branding & Privacy Policy (`0:00–0:30`):**
   - Open `https://www.sellgym.in`, show `sellGym` logo & homepage copy, scroll to footer, open `https://www.sellgym.in/privacy`, pause 3s on **Section 3 (Google User Data)** showing `gmail.send`, `gmail.readonly`, and the Google Limited Use statement.
2. **Separate Login + Gmail Consent Flow (`0:30–1:30`):**
   - Log into `https://app.sellgym.in` with the non-admin reviewer test account (`email` + `password`).
   - Navigate to **Inboxes -> Add Inbox -> Gmail / Google Workspace -> Connect with Google**.
   - On Google's consent screen, pause 4s highlighting the address bar (`client_id`, `redirect_uri=https://app.sellgym.in/oauth/google/callback`, `scope=https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.readonly`).
   - Approve both permission checkboxes and click **Continue**.
   - Return to `https://app.sellgym.in/inboxes` showing the connected Gmail address as **Active**.
3. **Demonstrate `gmail.send` + Source Gmail Verification (`1:30–2:20`):**
   - Open **Campaigns -> Verification Demo Campaign -> Sequences**, click **Send Test** (or trigger Step 1 to the test prospect).
   - **Switch browser tab to the source Gmail account (`https://mail.google.com`) -> Sent folder**, refresh, and open the sent email showing the exact subject/body delivered via sellGym.
4. **Demonstrate `gmail.readonly` + Reply Auto-Stop + Unibox Reply + Source Gmail (`2:20–3:35`):**
   - From the prospect test mailbox, reply to the outreach email.
   - **Show the incoming reply inside the source Gmail Inbox (`https://mail.google.com`)**.
   - Switch back to `https://app.sellgym.in`, open **Unibox**, click **Sync**, and open the conversation thread showing the **full reply body**.
   - Open **Campaigns -> Verification Demo Campaign -> Leads** (status changed to **Replied** / follow-up cancelled) and **Queue** (**0 scheduled**, proving `stop_on_reply`).
   - Inside **Unibox**, compose and send a direct reply back to the prospect, then refresh **source Gmail Sent (`mail.google.com`)** to show the Unibox reply in the exact same Gmail thread.
5. **Disconnect & Revocation (`3:35–4:05`):**
   - Open **Inboxes**, disconnect/delete the test Gmail inbox, then refresh `https://myaccount.google.com/permissions` showing access removed.

---

## 3. Step-by-Step Reviewer Instructions & Test Account Setup

### Non-Admin Reviewer Account Requirements (Create Before Submitting)
- Create a dedicated **non-admin** SaaS user account (`is_admin = False`, `role = "user"`) with an active paid/trial entitlement (`plan_expires_at` well beyond the 6-week review window so billing expiry never interrupts review). **Do NOT share administrator credentials.**
- Pre-populate inside that reviewer workspace:
  - 1 realistic campaign (**"Q1 Outbound Verification Demo"**) with 2 sequence steps (Step 1 Day 0, Step 2 Wait 2 Days, `stop_on_reply = True`).
  - 1 reviewer-owned test lead (safe synthetic contact/prospect email under your control).
- Also ensure the Cloud Console **Authorized redirect URIs** include `https://app.sellgym.in/oauth/google/callback` and `https://app.sellgym.in/oauth/app/google/callback`, and **Data Access Scopes** match **only** `gmail.send` and `gmail.readonly` (plus non-sensitive `openid`, `email`, `profile`).

### Reviewer Navigation Steps (Paste into Verification Form)
1. Go to `https://app.sellgym.in/login` and sign in using the provided non-admin reviewer email and password.
2. In the left sidebar, click **Inboxes** -> **Add Inbox** -> select **Gmail / Google Workspace** -> click **Connect with Google** to review the OAuth consent screen (`gmail.send` + `gmail.readonly`).
3. Open **Campaigns** -> click **Verification Demo Campaign** -> **Sequences** -> click **Send Test** to verify `gmail.send` delivery (visible in Gmail **Sent**).
4. Reply to the message from the recipient mailbox, then open **Unibox** in the left sidebar -> click **Sync** -> select the thread to view the full synced reply (`gmail.readonly`), verify **Queue** shows follow-ups automatically cancelled, and send a reply directly from Unibox (`gmail.send`).
5. Return to **Inboxes** and click **Delete** (or disconnect) to verify immediate credential removal and OAuth token revocation.

---

## 4. Controlled Encryption Migration, Recovery & Rollback Runbook

### Important Notes for Existing Production Data
- **Existing `https://mail.google.com/` Connections:** Existing `gmail_account` rows continue operating seamlessly (both `app/routers/gmail_oauth.py` and `app/routers/system_health.py` recognize legacy `mail.google.com` / `gmail.modify` grants as covering `send` + `readonly`). Users are **not** forced to disconnect; after Google verification completes, an optional in-app re-consent prompt can rotate legacy connections to the two narrow scopes (`reauth_recommended: true`).
- **Dual-Read Safety:** `app.models.GmailAccount` and `app.models.Office365Account` use `app.security.EncryptedText`, which automatically reads **both** legacy plaintext strings and `gAAAAA...` Fernet ciphertext.

### Step-by-Step Production Key & Encryption Migration
1. **Check Existing Key (CRITICAL — Do Not Overwrite Used Key):**
   - If `QUICKLY_ENCRYPTION_KEY` is NOT yet set in Render Env Vars, check whether `app_setting.quickly_encryption_key` already exists in production Postgres (because `SmtpAccount`, `HttpEmailAccount`, and `User.notif_*` may already be encrypted with it!).
   - Export that exact value into Render's `QUICKLY_ENCRYPTION_KEY` secret/environment variable, OR generate a fresh key (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`) if no rows are currently encrypted.
   - Store an offline backup of `QUICKLY_ENCRYPTION_KEY` in an external password manager / secret vault (never in Git or SQL dumps).
2. **Take a Database Snapshot** before running any write migration.
3. **Dry-Run Audit (Read-Only):**
   ```bash
   python scripts/encrypt_oauth_tokens.py --dry-run
   ```
4. **Apply Idempotent Encryption Backfill:**
   ```bash
   python scripts/encrypt_oauth_tokens.py --apply
   ```
   *(Encrypts only non-empty plaintext rows in batches of 200; safe to re-run.)*
5. **Verify Decryption & Purge Legacy DB Key Copy:**
   ```bash
   python scripts/encrypt_oauth_tokens.py --verify
   python scripts/encrypt_oauth_tokens.py --purge-db-key
   ```
6. **Emergency Rollback Procedure:**
   - Rolling back application code while retaining `EncryptedText` requires **no DB change** (just keep the same `QUICKLY_ENCRYPTION_KEY`).
   - Only if rolling back to older code that lacks `EncryptedText` on `GmailAccount`/`Office365Account`, decrypt safely first while `QUICKLY_ENCRYPTION_KEY` is still available:
     ```bash
     python scripts/encrypt_oauth_tokens.py --decrypt-rollback --confirm-plaintext-rollback
     ```

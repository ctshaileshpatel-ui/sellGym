# Google OAuth Verification Pack — sellGym

**Product Name (must match Consent Screen):** `sellGym`  
**Operated by:** CodeTheorem (India)  
**Marketing Homepage:** `https://sell-gym-weld.vercel.app`  
**Web Application & OAuth Redirect Host:** `https://sellgym-6022.onrender.com`  
**Audit Reference:** See [docs/data-inventory.md](data-inventory.md)

---

## 1. Ready-to-Paste "Scopes Justification" Form Text

### Scope A: `https://mail.google.com/` (Restricted — Inbox Connection)
> **Justification:** `sellGym` is a B2B email outreach and reply-automation tool. Users connect their own Gmail / Google Workspace inbox so sellGym can send scheduled outreach sequences on their behalf (`users.messages.send`), read back the RFC `Message-ID` header of sent messages (`users.messages.get`) to preserve email thread continuity (`In-Reply-To` / `References` / `threadId`) on multi-step follow-ups, and synchronize recent thread history (`users.history.list`, `users.threads.get`, `users.watch`) into the in-app Unibox so automated follow-up sequences stop the instant a recipient replies. A narrower send-only scope (`gmail.send`) cannot read the RFC `Message-ID` or sync incoming replies to trigger `stop_on_reply`, and a read-only scope cannot send emails or manage reply threading. *(Note: See Section 4 regarding narrowing to `gmail.send` + `gmail.readonly` or `gmail.send` alone before submitting to avoid/reduce Restricted CASA assessment burden.)*

### Scope B: `https://www.googleapis.com/auth/gmail.send` (Sensitive — App Login Notification Delivery)
> **Justification:** When a user chooses "Sign in with Google" to log into `sellGym`, we optionally request `gmail.send` so the platform can deliver user-configured account alerts (such as reply notifications or bounce warnings) directly through the user's own Gmail address rather than an external relay. We do not read, list, or store inbox messages under this login token. A narrower profile scope (`userinfo.email`) cannot dispatch outgoing notification emails on the user's behalf.

### Scope C: `https://www.googleapis.com/auth/userinfo.email` (+ `openid`, `email`, `profile`)
> **Justification:** Requested during Google Sign-In and Gmail Inbox Connection strictly to retrieve the user's verified primary Google email address and subject identifier (`sub`), display the connected sender identity inside the `sellGym` Inboxes dashboard, and associate OAuth tokens with the correct workspace account.

---

## 2. Demo Video Script (3.5–4.5 Minutes, English Narration)

> **Google Reviewer Rule:** You MUST keep the browser address bar clearly visible throughout the video so reviewers can verify the **`client_id=...`**, **`scope=...`**, and **`redirect_uri=...`** URL parameters, and ensure the video is uploaded to YouTube as **Unlisted** (not Private).

### Shot 1 (0:00–0:35) — Homepage, App Branding & Privacy Link
- **Screen:** Open `https://sell-gym-weld.vercel.app` in Chrome. Slowly scroll down to show the `sellGym` logo, product overview, Google Workspace Transparency card, and click **Privacy Policy** (`https://sell-gym-weld.vercel.app/privacy`) showing the **Google User Data** section.
- **Narration:** *"Hello Google OAuth Review Team. This is a walkthrough of sellGym, an automated B2B outreach and reply-tracking web application operated by CodeTheorem. On our homepage, the app name sellGym matches our Google OAuth consent screen, and our Privacy Policy is linked directly in the hero and footer, explaining exactly how Google User Data is handled under Google's Limited Use requirements."*

### Shot 2 (0:35–1:40) — Full OAuth Flow with Consent Screen & `client_id` Visible
- **Screen:** Switch to `https://sellgym-6022.onrender.com`, log in, click **Inboxes -> Add Inbox -> Gmail / Google Workspace -> Connect with Google**. Pause briefly on the Google Sign-In & OAuth Consent Screen. Zoom/highlight the browser URL bar showing `client_id=YOUR_CLIENT_ID` and `scope=https://mail.google.com/...`. Show the requested permissions screen, check the consent boxes, and click **Continue**.
- **Narration:** *"Now inside the sellGym dashboard, a user navigates to Inboxes, clicks Add Inbox, selects Gmail, and initiates the OAuth 2.0 flow. In the address bar, you can clearly see our Cloud Project client ID and the requested scopes. Here on the Google consent screen, the app branding matches sellGym. After reviewing the permissions for sending campaign emails and syncing inbox replies, the user clicks Continue and is redirected back to the Inboxes page showing the connected email address."*

### Shot 3 (1:40–2:30) — `gmail.send` / Sending & `Message-ID` Threading
- **Screen:** Navigate to **Campaigns**, open a test campaign, go to **Sequences**, click **Send Test** (or launch a 1-lead test campaign to your own test recipient), and switch to Gmail Sent Mail showing the delivered message.
- **Narration:** *"Once connected, the user configures a campaign sequence with personalization tags. Using the Gmail send permission, sellGym dispatches the email directly through the user's authorized Gmail account and reads the returned RFC Message-ID and threadId so scheduled follow-ups stay inside the exact same email thread."*

### Shot 4 (2:30–3:25) — Unibox Sync & `stop_on_reply`
- **Screen:** From the test recipient mailbox, reply to the outreach email. Return to sellGym, open **Unibox**, click **Sync**, open the synced reply thread, and switch to **Campaigns -> Leads** showing the lead's status changed to **Replied** with remaining follow-up slots automatically cancelled.
- **Narration:** *"When a prospect replies, sellGym's Unibox periodic sync uses the Gmail history and thread APIs to detect the reply, surface the conversation in Unibox for the user to respond, and automatically pause any remaining scheduled follow-up emails for that prospect so they never receive unwanted messages."*

### Shot 5 (3:25–4:05) — Disconnect & Token Removal
- **Screen:** Navigate to **Inboxes**, select the connected Gmail inbox, click **Delete inbox** (confirm), and then open `https://myaccount.google.com/permissions` showing **Remove Access** for `sellGym`.
- **Narration:** *"Finally, users remain in complete control of their data. Deleting the inbox inside sellGym immediately removes stored OAuth tokens and local thread mirrors from our database, and users can also revoke OAuth permissions at any time from their Google Account Permissions page. Thank you."*

---

## 3. Pre-Submission Checklist (Google Cloud Console)

1. **Same-Origin Branding & Privacy URL Check (CRITICAL):**
   - Google OAuth Branding expects the **Application home page** and **Privacy policy link** to live under a **verified top-level domain you own** in **Google Search Console**, and expects the OAuth `redirect_uri` authorized domains to be verified too.
   - **Recommended Production Setup:** Buy one custom domain (e.g., `sellgym.com` / `sellgym.in`), point `sellgym.com` -> Vercel (`marketing/`), point `app.sellgym.com` -> Render (`sellgym-6022.onrender.com`), verify `sellgym.com` once via DNS TXT in Google Search Console, and register `sellgym.com` in **Authorized Domains**. *(Free `.vercel.app` and `.onrender.com` shared subdomains are harder or blocked for Search Console ownership verification during Google Trust & Safety review!)*
2. **Exact Branding Match:**
   - OAuth Consent Screen **App name**: `sellGym` (matches homepage header/logo/footer `sellGym`).
   - **App logo**: upload the square `sellGym` circuit-S emblem (`marketing/public/favicon.svg` exported as 120×120 PNG).
   - **Application home page**: `https://sell-gym-weld.vercel.app` (or your custom domain once connected).
   - **Privacy policy link**: `https://sell-gym-weld.vercel.app/privacy`.
   - **Terms of service link**: `https://sell-gym-weld.vercel.app/terms`.
   - **User support email & Developer contact email**: `[YOUR_SUPPORT_EMAIL]` (must match a real monitored inbox you control!).
3. **Publishing Status:**
   - Switch OAuth Audience from **Testing** (100-user cap, tokens expire in 7 days) to **In production** once ready to submit for verification.
4. **Sensitive vs. Restricted Scope Audit Decision:**
   - **Restricted Scope (`https://mail.google.com/` / `gmail.readonly` / `gmail.modify`):** Triggers **CASA Tier 2 Security Assessment** (~$540–$4,500+/yr paid third-party lab scan) before Google approves public production users!
   - **Sensitive Scope ONLY (`https://www.googleapis.com/auth/gmail.send` + `userinfo.email`):** **NO CASA audit required** — only Google's free Brand + Demo Video verification! *(If staying 100% free tier, consider connecting Gmail for sending via `gmail.send` + optional IMAP/app-password for reply sync, or keep Gmail App Password SMTP for external users alongside HTTP Email APIs like Resend/Brevo!)*

---

## 4. Engineering "Gaps to Fix" Before Google Verification Submission

Carried over verbatim from [docs/data-inventory.md](data-inventory.md#L101):

1. **Encrypt `GmailAccount` & `Office365Account` tokens at rest (`app/models.py`):** Change `access_token` and `refresh_token` from `Column(Text)` to `Column(EncryptedText)` so Google OAuth tokens share the same Fernet encryption already implemented for `User.notif_access_token`, `SmtpAccount`, and `HttpEmailAccount`.
2. **Add self-serve Account Deletion endpoint (`DELETE /api/auth/me`):** Currently users delete inboxes/leads/campaigns in-app and must email `[YOUR_SUPPORT_EMAIL]` for full `app_user` deletion. Adding a one-click "Delete Account" endpoint satisfies stricter reviewer & DPDP/GDPR expectations.
3. **Call `https://oauth2.googleapis.com/revoke` on Gmail disconnect (`app/routers/gmail_oauth.py`):** Programmatically revoke the refresh/access token with Google on `DELETE /api/gmail/accounts/{id}` and `DELETE /api/inboxes/{id}`, and apply `owner_clause`/`ensure_owner` scoping to `app/routers/gmail_oauth.py`.
4. **Verify custom domain ownership & update Authorized Redirect URIs:** Move off shared `*.vercel.app` / `*.onrender.com` URLs onto your own verified root domain (`yourdomain.com` + `app.yourdomain.com`) before pressing "Submit for Verification" in Google Cloud Console.
5. **Narrow Gmail scope if avoiding CASA Tier 2 cost:** Either complete CASA Tier 2 for `https://mail.google.com/` or narrow `GMAIL_SCOPE` to `https://www.googleapis.com/auth/gmail.send` (Sensitive only) if Unibox Gmail API sync isn't required during initial launch.

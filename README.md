<p align="center">
  <a href="https://www.sellgym.in">
    <img src="docs/sellgym-logo.svg" alt="sellGym — Sales, on autopilot." width="360" />
  </a>
</p>

<h1 align="center">sellGym — Sales, on Autopilot</h1>

<p align="center">
  <strong>Human-paced B2B outbound email automation built for high primary-inbox deliverability and measurable pipeline growth.</strong>
</p>

<p align="center">
  <a href="https://www.sellgym.in">Website: www.sellgym.in</a>
  &nbsp;&bull;&nbsp;
  <a href="https://app.sellgym.in">Web App: app.sellgym.in</a>
  &nbsp;&bull;&nbsp;
  <a href="mailto:shaileshvpatel18@gmail.com">Support: shaileshvpatel18@gmail.com</a>
</p>

---

## Our Mission

Democratize B2B outbound sales by giving founders, lean teams, and agencies an intuitive, deliverability-first outreach engine without enterprise bloat or per-seat pricing taxes.

## Our Vision

Become the operating system for human-paced, high-reply outbound communication—where every personalized email lands in the primary inbox and every conversation turns into measurable revenue.

---

## Core Platform Capabilities

- **Multi-Step Automated Sequences:** Build unlimited Day 1 and follow-up touches with configurable wait days, automatic reply threading (`In-Reply-To` / `References`), dynamic `{first_name}` / `{company}` merge tags, and A/B copy variants.
- **Human-Like Send Jitter & Timezone Pacing:** Protect sender reputation with randomized minute/second intervals, daily per-inbox ramp-up caps, and campaign-level business-hour windows matched to prospect timezones.
- **Auto-Stop on Reply:** Replies detected across connected inboxes immediately cancel remaining scheduled follow-up slots so you never follow up after a prospect has already engaged.
- **Unified Unibox:** Read, thread, classify, and reply to prospect conversations across multiple inboxes inside one centralized workspace.
- **Multi-Inbox Rotation (Google OAuth & Custom SMTP/IMAP):** Connect Gmail / Google Workspace via OAuth 2.0, Microsoft 365, custom SMTP/IMAP mailboxes, or HTTP Email APIs (Resend, Brevo, SendGrid) with transparent daily rotation and RFC 8058 one-click unsubscribe headers.
- **Real-Time Pipeline Analytics:** Monitor delivery counts, open and click events, reply rates, and per-campaign conversion timelines in real time.

---

## Architecture & Tech Stack

| Layer | Deployment & Stack |
| --- | --- |
| **Marketing Website (`www.sellgym.in`)** | Static multi-page Vite + Tailwind CSS site deployed on **Vercel** (`/marketing`) |
| **Web App & API (`app.sellgym.in`)** | **FastAPI** (Python 3.12), **React 18** + Vite + Tailwind CSS (`/frontend`), and **APScheduler** worker deployed on **Render** (`/app`) |
| **Database** | Managed **PostgreSQL** (Supabase) via async SQLAlchemy 2.0 + lock-safe idempotent startup migrations |
| **Billing & Anti-Fraud Receipts** | USD plan entitlements (30-day trial, Monthly, Yearly, 3-Year Mega), automated renewal reminders, and cryptographic QR + PDF receipts |
| **Security & Tenant Isolation** | `HttpOnly`/`Secure` HS256 JWT sessions, strict per-tenant `owner_id` query scoping, super-admin RBAC, and Fernet-encrypted inbox credentials |

---

## Support & Legal

- **Support Email:** [shaileshvpatel18@gmail.com](mailto:shaileshvpatel18@gmail.com)
- **Privacy Policy:** [https://www.sellgym.in/privacy](https://www.sellgym.in/privacy)
- **Terms of Service:** [https://www.sellgym.in/terms](https://www.sellgym.in/terms)

---

<p align="center">&copy; 2026 sellGym. All rights reserved.</p>

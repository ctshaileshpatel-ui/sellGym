<p align="center">
  <img src="https://img.shields.io/badge/Platform-sellGym-062056" alt="sellGym Cold Email Automation" />
  <img src="https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white" alt="Docker Ready" />
  <img src="https://img.shields.io/badge/Website-www.sellgym.in-84F500" alt="www.sellgym.in" />
  <img src="https://img.shields.io/badge/AI_Reply_Classification-19_Providers-orange" alt="AI Reply Classification" />
</p>

<h1 align="center">sellGym — Sales, on Autopilot</h1>

<p align="center"><strong>Automated B2B cold email outreach, multi-step follow-up sequences, inbox rotation, and live Unibox reply tracking.</strong></p>

<p align="center">
  <a href="https://www.sellgym.in">Website</a> &nbsp;|&nbsp;
  <a href="https://app.sellgym.in">Live App</a> &nbsp;|&nbsp;
  <a href="docs/INSTALL.md">Installation Guide</a> &nbsp;|&nbsp;
  <a href="docs/API.md">API Docs</a> &nbsp;|&nbsp;
  <a href="docs/MCP.md">MCP (AI agents)</a> &nbsp;|&nbsp;
  <a href="docs/WEBHOOKS.md">Webhooks</a>
</p>

---

## Screenshots

<p align="center">
  <img src="static/Campaigns%20page.png" alt="sellGym Campaigns dashboard" width="30%">
  <img src="static/campaign%20sequences%20tab.png" alt="sellGym Sequence builder" width="30%">
  <img src="static/Unibox%20page.png" alt="sellGym Unified inbox" width="30%">
</p>

---

## What is sellGym?

**sellGym** (`https://www.sellgym.in` · `https://app.sellgym.in`) is a fast, reliable B2B cold email automation platform designed for founders, sales teams, and agencies.

Connect Gmail / Google Workspace (OAuth 2.0), Microsoft 365 / Outlook, SMTP/IMAP inboxes, or HTTP Email APIs (Resend, Brevo, SendGrid), upload prospect CSVs, build personalized sequences with automated follow-ups, and manage replies in one unified **Unibox**.

---

## Key Capabilities

### Core Sending & Deliverability
* **Multi-step email sequences** — Unlimited follow-up steps, configurable wait days, automatic reply threading (`In-Reply-To` / `References`), and HTML or plain-text delivery.
* **Smart inbox rotation** — Distribute sends across Gmail, Microsoft 365, SMTP, and HTTP Mail API inboxes while enforcing per-inbox daily limits.
* **Human-like pacing & warm-up** — Configurable ramp-up caps, randomized minute/second jitter, and campaign timezone sending windows.
* **Bounce & unsubscribe protection** — Automatic hard-bounce detection and RFC 8058 one-click `List-Unsubscribe` support.

### Personalization & Analytics
* **Dynamic merge variables** — Use `{first_name}`, `{company}`, `{title}`, or any CSV column across subjects and bodies, plus `{{random: a | b}}` text variations.
* **A/B variant testing** — Test multiple subject/copy variants per step and track open, click, and reply metrics.
* **Real-time analytics** — Per-campaign and per-step delivery, open, click, and reply tracking charts.

### Unibox & Automation
* **Unified inbox (Unibox)** — Sync incoming prospect replies automatically and cancel queued follow-ups immediately (`stop_on_reply`).
* **AI reply classification** — Automatically label replies (`interested`, `not_interested`, `out_of_office`, `wrong_person`, `auto_reply`, `unsubscribed`) across 19 providers including OpenAI, Anthropic, Gemini, and Ollama.
* **Webhooks, REST API & MCP** — 15 event webhooks, 90+ JWT/API-key endpoints, and Streamable HTTP MCP server at `/api/mcp`.

---

## Production Architecture

| Layer | Technology |
| --- | --- |
| Marketing Site (`/marketing`) | Vite, Tailwind CSS on Vercel (`https://www.sellgym.in`) |
| App Frontend (`/frontend`) | React 18, Vite, Tailwind CSS (`https://app.sellgym.in`) |
| Backend & Scheduler (`/app`) | Python 3.12, FastAPI, SQLAlchemy 2.0 (async), APScheduler |
| Database | Managed PostgreSQL (Supabase Session Pooler) |
| Email Providers | Gmail API (OAuth2), Microsoft Graph (OAuth2), SMTP/IMAP, Resend/Brevo/SendGrid |
| Auth & Encryption | JWT HS256 (`HttpOnly`/`Secure` cookies), bcrypt, HMAC API keys, Fernet encryption |

---

## Local Development

```bash
git clone https://github.com/ctshaileshpatel-ui/sellGym.git
cd sellGym

python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate

pip install -r requirements.txt
cp .env.example .env
# Edit .env: set BASE_URL=http://localhost:8000

uvicorn app.main:app --reload    # API at http://localhost:8000

# In a separate terminal:
cd frontend && npm install && npm run dev   # UI at http://localhost:5173
```

### Key Environment Variables

All campaign, warm-up, and AI settings live in the **Settings** UI; deployment environment variables include:

| Variable | Required | Description |
| --- | --- | --- |
| `BASE_URL` | **Yes** | Public app origin, e.g. `https://app.sellgym.in` |
| `DATABASE_URL` | **Yes** | PostgreSQL connection string (`asyncpg`) |
| `CORS_ORIGINS` | **Yes** | Comma-separated allowed origins (e.g. `https://app.sellgym.in,https://www.sellgym.in,https://sellgym.in`) |
| `GOOGLE_CLIENT_ID` | For Gmail | Google OAuth 2.0 client ID |
| `GOOGLE_CLIENT_SECRET` | For Gmail | Google OAuth 2.0 client secret |
| `QUICKLY_SECRET_KEY` | **Yes** | JWT signing secret (`secrets.token_urlsafe(64)`) |
| `QUICKLY_ENCRYPTION_KEY` | **Yes** | Fernet key for encrypting stored SMTP/API/OAuth secrets |
| `QUICKLY_SETUP_CODE` | First boot | 8-character setup code required to create the initial admin |
| `QUICKLY_MODE` | Production | Set to `production` to enable strict HTTPS defaults |

See [`.env.example`](.env.example) for the complete reference and [docs/keep-alive.md](docs/keep-alive.md) for Render health-check & scheduler instructions.

---

## Support

Questions, onboarding help, or bug reports? Contact **shaileshvpatel18@gmail.com** or visit [www.sellgym.in/contact](https://www.sellgym.in/contact).

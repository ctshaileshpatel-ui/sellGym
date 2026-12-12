# Render Free-Tier Keep-Alive & Scheduler Resilience Guide

## Why Keep-Alive Is Needed

The sellGym backend and React UI run on Render's **Free** Web Service tier (`https://sellgym-6022.onrender.com`).

On Render's Free tier:
- If a web service receives **no inbound HTTP traffic for 15 minutes**, Render spins the container down to save compute.
- While spun down, the in-process Python scheduler (`APScheduler`) stops running — meaning `run_slot_scan_job` does not execute, queued campaign emails wait until the next HTTP wake-up request, and cold starts take ~30–50 seconds.
- When a deploy or container restart happens, in-flight tasks stop immediately.

To keep the scheduler running continuously on the free tier, an external pinger calls `GET /healthz` every **5 minutes** (well under the 15-minute idle threshold), and the backend itself runs catch-up reconciliation (`run_startup_slot_catchup`), atomic `scheduled -> sending -> sent` slot locks, stuck-slot recovery (>10 min), and Supabase connection-pool pre-ping/recycling if a restart or brief sleep ever occurs.

---

## Exact Render Dashboard Settings

Because there is no `render.yaml` in this repository, configure the health check path manually in the Render Dashboard:

1. Open your **sellGym** Web Service in the Render Dashboard.
2. Go to **Settings -> Health Check Path**.
3. Set Health Check Path to:
   ```text
   /healthz
   ```
4. Save changes.

---

## Exact `cron-job.org` Setup Steps

1. Sign in to [cron-job.org](https://cron-job.org) (free tier supports 1-minute or 5-minute intervals).
2. Click **Create cronjob** and enter these exact values:
   - **Title:** `sellGym Keep-Alive`
   - **URL:** `https://sellgym-6022.onrender.com/healthz`
   - **Execution schedule:** Every **5 minutes** (`*/5 * * * *`)
   - **Request method:** `GET`
   - **Expected response / status:** `200` (2xx OK)
   - **Request timeout:** `30 seconds`
   - **Authentication:** None (the `/healthz` route is public, exempt from auth and rate limiting, does zero database queries, and returns `{"status":"ok"}` with `Cache-Control: no-store`)
3. Enable email failure alerts if the job fails multiple times in a row, then click **Create**.

*(Optional monitoring)*: If you want an alert when Postgres is unreachable, APScheduler stops, or `run_slot_scan_job` has not completed in the last 3 minutes, set up a second monitor targeting `GET https://sellgym-6022.onrender.com/healthz/deep` (returns HTTP `200` when healthy, `503` when unhealthy). Do **not** use `/healthz/deep` as the primary keep-alive ping if you want zero idle DB load every 5 minutes — keep `cron-job.org` keep-alive pointed at `/healthz`.

---

## How to Verify

After deploying:

1. **Liveness (`GET` and `HEAD`):**
   ```bash
   curl -i https://sellgym-6022.onrender.com/healthz
   curl -I https://sellgym-6022.onrender.com/healthz
   ```
   Expected: `HTTP/2 200`, `Cache-Control: no-store`, body `{"status":"ok"}` (not the React SPA HTML).

2. **Deep Readiness (`GET`):**
   ```bash
   curl -i https://sellgym-6022.onrender.com/healthz/deep
   ```
   Expected when healthy: `HTTP/2 200`, `{"ok":true,"database":true,"scheduler":true,"scan_recent":true,"last_scan_at":"..."}`.

3. **Logs check in Render:**
   - `/healthz` hits from `cron-job.org` are filtered out of Uvicorn `INFO` access logs so they do not spam your logs.
   - Immediately on boot or restart, look for:
     `startup catch-up: N overdue slots found`
   - Any overdue backlog is spaced by each inbox's configured `wait_minutes_between` + `max_jitter_seconds`, daily cap, and campaign sending window instead of burst-sending all at once.

---

## Limits of Render Free Tier & When to Upgrade

- **750 free instance hours/month:** Render provides 750 free web-service hours per workspace per month (~31.25 days × 24h = 744 hours). Running **1** free web service 24/7 stays within 750 hours/month, **as long as no other free Web Services are running in the same workspace**. Free hours are shared across all free web services in your Render account/workspace.
- **Restarts on deploy & maintenance:** Render restarts the container during git deploys and occasional platform maintenance. Every restart resets uptime briefly (~30–60s) and triggers `startup catch-up` plus 10-minute stuck-slot recovery automatically.
- **CPU / memory sharing:** Free tier shares CPU and has 512 MB RAM, which is why APScheduler jobs have `misfire_grace_time=3600` and occasional 1–2s scheduling jitter warnings are harmless.
- **When to upgrade to Render Starter (\$7/month):**
  1. You run a second always-on service on Render (which would exhaust the shared 750 free hours/month mid-month).
  2. You start onboarding paying customers who expect zero cold-start/maintenance downtime or strict SLA guarantees.
  3. You grow beyond ~5–10 active sending inboxes/campaigns running concurrently where dedicated CPU prevents APScheduler tick drift.

# SellGym Brand Identity & Visual Asset System

> **"Sales is a discipline. Train consistently. Automate intelligently. Grow stronger."**

SellGym is a **B2B cold email automation SaaS**—not a gym management tool. Our fitness-inspired brand identity connects the daily discipline of physical strength training (consistent reps, measured progression, proper equipment) with repeatable outbound sales execution.

## 1. Visual Language & Color Palette

| Token | Value | Usage |
|---|---|---|
| Deep Navy | `#062056` | Primary brand authority, headlines, mascot jersey, pricing spotlight |
| Deep Midnight | `#06183D` | App sidebar shell, footer, dark showcase cards |
| Slate Navy | `#0B2F70` | Secondary accents, mascot hair/joggers, hover states |
| Electric Lime | `#84F500` | Energy accent, primary CTA, dumbbell/plate trim, sparks |
| Canvas Surface | `#F8FAFC` | Crisp light workspace & marketing canvas |
| Typography | `Plus Jakarta Sans` (Marketing) / `Figtree` (App) | Clean, bold geometric SaaS clarity |

## 2. Original Brand Mascot: **Coach Rep**

- **Personality:** Disciplined, consistent, approachable, confident, and results-driven. Never intimidating, aggressive, or cartoonish.
- **Locked Character Specs:** Short neat dark-navy swept hair, warm skin shading with three-point studio highlights, deep navy (`#062056`) athletic jersey with electric lime (`#84F500`) `'S'` chest emblem and collar trim, navy joggers with lime stripe, and lime-soled trainers.
- **7 Coordinated Poses** (`marketing/public/assets/brand/mascot/` & editable masters in `marketing/brand-assets/masters/mascot/`):
  1. `mascot-hero.svg` — Curling a 3D navy/lime dumbbell while presenting an electric-lime verified email card.
  2. `mascot-welcome.svg` — Friendly wave greeting paired with a side dumbbell.
  3. `mascot-training.svg` — Two-hand overhead shoulder press demonstrating campaign discipline.
  4. `mascot-success.svg` — Celebrating fist raise with reply envelope & lime burst.
  5. `mascot-progress.svg` — Standing beside ascending electric-lime outreach bar chart.
  6. `mascot-thinking.svg` — Strategic sequence planning pose with checkmark thought bubble.
  7. `mascot-pointing.svg` — Directing visitor attention toward primary conversion CTAs.

## 3. 3D Gym Equipment Sticker Collection

Located in `marketing/public/assets/brand/stickers/` (editable masters in `marketing/brand-assets/masters/stickers/`):
- `sticker-dumbbell-mail.svg` — Beveled hex dumbbell + verified outbound envelope (Automation & Daily Reps).
- `sticker-weight-plate.svg` — Calibrated Olympic plate with progress arc (Productivity & Volume).
- `sticker-stopwatch.svg` — Precision metallic stopwatch with lime sweep hand (Follow-Up Timing & Send Jitter).
- `sticker-kettlebell.svg` — Sculpted navy/lime kettlebell with check emblem (Inbox Deliverability & Health).
- `sticker-barbell-growth.svg` — Loaded Olympic barbell with ascending pipeline arrow (Consistent Sales Growth).
- `sticker-gym-bag.svg` — Athletic gear bag tagged with envelope emblem (Complete Outreach Kit).

## 4. Asset Generation & Ownership

- **Creation Method:** 100% original in-house 3D-shaded modular SVG illustrations generated via `marketing/brand-assets/build_assets.py` (Nano Banana `gemini-nano-banana-3` was unavailable with `HTTP 503` during this cycle).
- **Commercial Rights:** Full, unencumbered 100% first-party ownership by SellGym with zero third-party stock licensing constraints.
- **Performance & Accessibility:** Every asset is crisp at any DPI, lightweight (~3.4–8.1 KB raw, ~1–2 KB gzipped), carries `aria-hidden="true"` when decorative, and respects `@media (prefers-reduced-motion: reduce)` with automatic offscreen animation pausing via `IntersectionObserver`.

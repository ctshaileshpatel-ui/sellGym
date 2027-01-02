import './style.css';
import { inject } from '@vercel/analytics';
import { initEmailStudioShowcase } from './emailStudioShowcase';

// Initialize Vercel Web Analytics
inject();
initEmailStudioShowcase();

// 1. Mobile Navigation Drawer (works on homepage + auto-mounts on subpages)
(function initMobileMenu() {
  let mobileMenuBtn = document.getElementById('mobile-menu-btn');
  let mobileDrawer = document.getElementById('mobile-drawer');
  const header = document.querySelector('header');

  if (!mobileMenuBtn && header) {
    const topRow = header.firstElementChild;
    const actionWrap = topRow ? topRow.lastElementChild : null;
    if (actionWrap) {
      mobileMenuBtn = document.createElement('button');
      mobileMenuBtn.id = 'mobile-menu-btn';
      mobileMenuBtn.type = 'button';
      mobileMenuBtn.setAttribute('aria-label', 'Toggle Menu');
      mobileMenuBtn.setAttribute('aria-expanded', 'false');
      mobileMenuBtn.className = 'md:hidden inline-flex items-center justify-center rounded-xl border border-slate-200 p-2 text-slate-700 hover:bg-slate-100';
      mobileMenuBtn.innerHTML = `<svg class="h-5 w-5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M4 6h16M4 12h16M4 18h16" /></svg>`;
      actionWrap.appendChild(mobileMenuBtn);
    }

    mobileDrawer = document.createElement('div');
    mobileDrawer.id = 'mobile-drawer';
    mobileDrawer.className = 'hidden md:hidden border-t border-slate-200 bg-white px-4 py-4 space-y-3';
    mobileDrawer.innerHTML = `
      <a href="/features/gmail-cold-email" class="block text-sm font-semibold text-slate-700 py-1.5">Features</a>
      <a href="/alternatives/instantly" class="block text-sm font-semibold text-slate-700 py-1.5">Alternatives</a>
      <a href="/tools/cold-email-templates" class="block text-sm font-semibold text-slate-700 py-1.5">Free SEO Tools</a>
      <a href="/use-cases/saas-founders" class="block text-sm font-semibold text-slate-700 py-1.5">Use Cases</a>
      <a href="/guide" class="block text-sm font-semibold text-slate-700 py-1.5">Email Guide</a>
      <a href="/#pricing" class="block text-sm font-semibold text-slate-700 py-1.5">Pricing</a>
      <a href="/privacy" class="block text-sm font-semibold text-slate-700 py-1.5">Privacy Policy</a>
      <a href="/contact" class="block text-sm font-semibold text-slate-700 py-1.5">Contact</a>
      <div class="pt-2 flex flex-col gap-2 border-t border-slate-100">
        <a href="https://app.sellgym.in/login" class="w-full text-center py-2.5 rounded-xl border border-slate-200 text-sm font-bold text-[#062056]">Log In</a>
        <a href="https://app.sellgym.in/signup" class="w-full text-center py-2.5 rounded-xl bg-[#84F500] text-sm font-extrabold text-[#062056]">Start Sending Free →</a>
      </div>
    `;
    header.appendChild(mobileDrawer);
  }

  if (mobileMenuBtn && mobileDrawer) {
    mobileMenuBtn.addEventListener('click', () => {
      const isHidden = mobileDrawer.classList.contains('hidden');
      mobileDrawer.classList.toggle('hidden', !isHidden);
      mobileMenuBtn.setAttribute('aria-expanded', String(isHidden));
    });
    mobileDrawer.querySelectorAll('a').forEach(link => {
      link.addEventListener('click', () => {
        mobileDrawer.classList.add('hidden');
        mobileMenuBtn.setAttribute('aria-expanded', 'false');
      });
    });
  }
})();

// 2. Interactive Product Showcase Tabs
const tabButtons = document.querySelectorAll('[data-demo-tab]');
const tabPanels = document.querySelectorAll('[data-demo-panel]');

tabButtons.forEach(btn => {
  btn.addEventListener('click', () => {
    const target = btn.getAttribute('data-demo-tab');
    tabButtons.forEach(b => {
      const active = b === btn;
      b.setAttribute('aria-selected', String(active));
      b.classList.toggle('bg-[#062056]', active);
      b.classList.toggle('text-white', active);
      b.classList.toggle('shadow-sm', active);
      b.classList.toggle('text-slate-600', !active);
      b.classList.toggle('hover:bg-slate-100', !active);
    });
    tabPanels.forEach(panel => {
      panel.classList.toggle('hidden', panel.getAttribute('data-demo-panel') !== target);
    });
  });
});

// 3. Cold Email Pipeline ROI Calculator
const dailyInput = document.getElementById('calc-daily');
const replyInput = document.getElementById('calc-reply');
const closeInput = document.getElementById('calc-close');
const dealInput = document.getElementById('calc-deal');

const dailyVal = document.getElementById('calc-daily-val');
const replyVal = document.getElementById('calc-reply-val');
const closeVal = document.getElementById('calc-close-val');
const dealVal = document.getElementById('calc-deal-val');

const outEmails = document.getElementById('out-emails');
const outReplies = document.getElementById('out-replies');
const outWins = document.getElementById('out-wins');
const outPipeline = document.getElementById('out-pipeline');

function updateCalculator() {
  if (!dailyInput || !replyInput || !closeInput || !dealInput) return;
  const daily = Number(dailyInput.value);
  const replyPct = Number(replyInput.value);
  const closePct = Number(closeInput.value);
  const deal = Number(dealInput.value);

  // 22 business days per month
  const monthlyEmails = daily * 22;
  const monthlyReplies = Math.round(monthlyEmails * (replyPct / 100));
  const monthlyWins = Math.max(1, Math.round(monthlyReplies * (closePct / 100)));
  const monthlyRevenue = monthlyWins * deal;

  if (dailyVal) dailyVal.textContent = `${daily} / day`;
  if (replyVal) replyVal.textContent = `${replyPct}%`;
  if (closeVal) closeVal.textContent = `${closePct}%`;
  if (dealVal) dealVal.textContent = `$${deal.toLocaleString()}`;

  if (outEmails) outEmails.textContent = monthlyEmails.toLocaleString();
  if (outReplies) outReplies.textContent = monthlyReplies.toLocaleString();
  if (outWins) outWins.textContent = monthlyWins.toLocaleString();
  if (outPipeline) outPipeline.textContent = `$${monthlyRevenue.toLocaleString()}`;
}

[dailyInput, replyInput, closeInput, dealInput].forEach(el => {
  if (el) el.addEventListener('input', updateCalculator);
});
updateCalculator();

// 4. Billing Cycle Toggle (Monthly vs Annual -20%)
const billingToggle = document.getElementById('billing-toggle');
const billingKnob = document.getElementById('billing-knob');
const priceElements = document.querySelectorAll('[data-price-monthly]');
const periodLabels = document.querySelectorAll('[data-billing-note]');
let isAnnual = true;

function renderPricing() {
  if (billingToggle && billingKnob) {
    billingToggle.setAttribute('aria-pressed', String(isAnnual));
    billingKnob.classList.toggle('translate-x-6', isAnnual);
    billingKnob.classList.toggle('translate-x-1', !isAnnual);
  }
  priceElements.forEach(el => {
    const monthly = el.getAttribute('data-price-monthly');
    const annual = el.getAttribute('data-price-annual');
    el.textContent = isAnnual ? `$${annual}` : `$${monthly}`;
  });
  periodLabels.forEach(el => {
    el.textContent = isAnnual ? 'per month, billed annually (save 20%)' : 'per month, billed monthly';
  });
}

if (billingToggle) {
  billingToggle.addEventListener('click', () => {
    isAnnual = !isAnnual;
    renderPricing();
  });
  renderPricing();
}

// 5. FAQ Accordion
const faqTriggers = document.querySelectorAll('[data-faq-trigger]');
faqTriggers.forEach(trigger => {
  trigger.addEventListener('click', () => {
    const item = trigger.closest('[data-faq-item]');
    const content = item?.querySelector('[data-faq-content]');
    const icon = trigger.querySelector('[data-faq-icon]');
    const expanded = trigger.getAttribute('aria-expanded') === 'true';

    trigger.setAttribute('aria-expanded', String(!expanded));
    if (content) content.classList.toggle('hidden', expanded);
    if (icon) icon.classList.toggle('rotate-180', !expanded);
  });
});

// 6. Interactive 4-Screen Product Tour Series (#tour)
const tourButtons = document.querySelectorAll('[data-tour-step]');
const tourPanels = document.querySelectorAll('[data-tour-panel]');
const tourPrev = document.getElementById('tour-prev');
const tourNext = document.getElementById('tour-next');
const tourCounter = document.getElementById('tour-counter');
let currentTourStep = 0;

function setTourStep(step) {
  if (!tourPanels.length) return;
  currentTourStep = ((step % tourPanels.length) + tourPanels.length) % tourPanels.length;
  tourButtons.forEach((btn, idx) => {
    const active = idx === currentTourStep;
    btn.classList.toggle('bg-[#062056]', active);
    btn.classList.toggle('text-white', active);
    btn.classList.toggle('text-slate-600', !active);
    btn.classList.toggle('hover:bg-slate-100', !active);
  });
  tourPanels.forEach((panel, idx) => {
    panel.classList.toggle('hidden', idx !== currentTourStep);
  });
  if (tourCounter) {
    tourCounter.textContent = `${currentTourStep + 1} / ${tourPanels.length}`;
  }
}

if (tourPanels.length) {
  tourButtons.forEach((btn, idx) => {
    btn.addEventListener('click', () => setTourStep(idx));
  });
  if (tourPrev) tourPrev.addEventListener('click', () => setTourStep(currentTourStep - 1));
  if (tourNext) tourNext.addEventListener('click', () => setTourStep(currentTourStep + 1));
}

// 6b. Cold Email Masterclass Interactive Tabs + Copy Template Buttons (/guide)
const mcTabs = document.querySelectorAll('[data-mc-tab]');
const mcPanels = document.querySelectorAll('[data-mc-panel]');
const mcShowAllBtn = document.getElementById('mc-show-all');
let mcShowingAll = false;

function activateMcLesson(idx) {
  mcShowingAll = false;
  if (mcShowAllBtn) mcShowAllBtn.textContent = 'View All';
  mcTabs.forEach((btn, i) => {
    const active = i === idx;
    btn.classList.toggle('bg-[#062056]', active);
    btn.classList.toggle('text-white', active);
    btn.classList.toggle('shadow-sm', active);
    btn.classList.toggle('bg-slate-50', !active);
    btn.classList.toggle('hover:bg-slate-100', !active);
    btn.classList.toggle('text-slate-800', !active);
    btn.classList.toggle('border', !active);
    btn.classList.toggle('border-slate-200', !active);
    const label = btn.querySelector('div:first-child');
    if (label) {
      label.classList.toggle('text-[#84F500]', active);
      label.classList.toggle('text-[#0B2F70]', !active);
    }
    const sub = btn.querySelector('div:last-child');
    if (sub) {
      sub.classList.toggle('opacity-80', active);
      sub.classList.toggle('text-slate-500', !active);
    }
  });
  mcPanels.forEach((panel, i) => {
    panel.classList.toggle('hidden', i !== idx);
  });
  window.scrollTo({ top: 180, behavior: 'smooth' });
}

if (mcTabs.length && mcPanels.length) {
  mcTabs.forEach((btn, idx) => {
    btn.addEventListener('click', () => activateMcLesson(idx));
  });
  document.querySelectorAll('[data-mc-next]').forEach(btn => {
    btn.addEventListener('click', () => {
      const nextIdx = Number(btn.getAttribute('data-mc-next') || '0');
      activateMcLesson(nextIdx);
    });
  });
  if (mcShowAllBtn) {
    mcShowAllBtn.addEventListener('click', () => {
      mcShowingAll = !mcShowingAll;
      mcShowAllBtn.textContent = mcShowingAll ? 'Single Lesson' : 'View All';
      mcPanels.forEach((panel, i) => {
        panel.classList.toggle('hidden', !mcShowingAll && i !== 0);
      });
    });
  }
}

document.querySelectorAll('[data-copy-target]').forEach(btn => {
  btn.addEventListener('click', () => {
    const targetId = btn.getAttribute('data-copy-target');
    const el = targetId ? document.getElementById(targetId) : null;
    if (!el) return;
    navigator.clipboard?.writeText(el.textContent || '');
    const orig = btn.textContent;
    btn.textContent = 'Copied ✓';
    setTimeout(() => {
      btn.textContent = orig;
    }, 1800);
  });
});

// 6b. Monthly / Yearly Pricing Switch on Homepage
(function initPricingIntervalToggle() {
  const toggleBtns = document.querySelectorAll('[data-pricing-toggle]');
  if (!toggleBtns.length) return;

  function applyMode(mode) {
    toggleBtns.forEach((btn) => {
      const active = btn.getAttribute('data-pricing-toggle') === mode;
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      btn.classList.toggle('bg-[#062056]', active);
      btn.classList.toggle('text-white', active);
      btn.classList.toggle('text-slate-600', !active);
    });
    document.querySelectorAll('[data-price-monthly]').forEach((el) => {
      el.textContent = el.getAttribute(`data-price-${mode}`) || '';
    });
    document.querySelectorAll('[data-cadence-monthly]').forEach((el) => {
      el.textContent = el.getAttribute(`data-cadence-${mode}`) || '';
    });
    document.querySelectorAll('[data-note-monthly]').forEach((el) => {
      el.textContent = el.getAttribute(`data-note-${mode}`) || '';
    });
    document.querySelectorAll('[data-href-monthly]').forEach((el) => {
      const href = el.getAttribute(`data-href-${mode}`);
      const label = el.getAttribute(`data-cta-${mode}`);
      if (href) el.setAttribute('href', href);
      if (label) el.textContent = label;
    });
  }

  toggleBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      const mode = btn.getAttribute('data-pricing-toggle') || 'yearly';
      applyMode(mode);
    });
  });
})();

// 7. sellGym Interactive Help & Onboarding Chatbot Widget
(function mountSellGymAssistant() {
  const answers = [
    {
      match: /pric|cost|free|plan|trial|inbox|20\.99|209|49|490|solo|agency|yearly|monthly/,
      reply:
        'sellGym starts with a <strong>14-day free trial (2 inboxes, 500 emails, 500 contacts)</strong> — no card required. Upgrade anytime to <strong>Solo ($20.99/mo or $209/yr for 5 inboxes)</strong> or <strong>Agency ($49/mo or $490/yr for 10 inboxes)</strong>.',
    },
    {
      match: /write|template|subject|copy|spam|cold email|guide/,
      reply:
        'Keep subjects 2–4 words, body under 90 words, and use 2–3 follow-ups. Check our <a href="/guide" class="underline font-bold text-[#0B2F70]">Cold Email Writing Playbook →</a> for ready-to-paste templates!',
    },
    {
      match: /gmail|oauth|smtp|connect|setup|inbox/,
      reply:
        'Sign in at <a href="https://app.sellgym.in" class="underline font-bold text-[#0B2F70]">app.sellgym.in</a> → open <strong>Inboxes → Add Inbox</strong>. Choose Gmail OAuth, SMTP/IMAP, or Resend/Brevo/SendGrid and set 20–50/day with warm-up enabled.',
    },
    {
      match: /follow|reply|unibox|stop|sequence/,
      reply:
        'Add follow-up steps inside <strong>Campaigns → Sequences</strong> (e.g., Wait 3 days, Wait 5 days). sellGym threads replies automatically and stops all future follow-ups the moment a prospect replies in Unibox.',
    },
    {
      match: /support|contact|email|help|human/,
      reply:
        'You can reach our team anytime at <a href="mailto:sellgym.support@gmail.com" class="underline font-bold text-[#0B2F70]">sellgym.support@gmail.com</a> (or visit <a href="/contact" class="underline font-bold text-[#0B2F70]">/contact</a>).',
    },
  ];

  const root = document.createElement('div');
  root.className = 'fixed bottom-5 right-5 z-50 font-sans';
  root.innerHTML = `
    <div id="sg-chat-box" class="hidden mb-3 w-80 sm:w-96 rounded-2xl border border-slate-200 bg-white shadow-2xl overflow-hidden">
      <div class="bg-[#062056] text-white px-4 py-3 flex items-center justify-between">
        <div>
          <div class="text-sm font-extrabold">sell<span class="text-[#84F500]">G</span>ym Guide</div>
          <div class="text-[11px] text-slate-300">Ask about setup, email copy, or pricing</div>
        </div>
        <button id="sg-chat-close" type="button" aria-label="Close help assistant" class="text-slate-300 hover:text-white text-lg leading-none px-1">✕</button>
      </div>
      <div id="sg-chat-messages" class="p-3.5 space-y-2.5 max-h-72 overflow-y-auto text-xs bg-slate-50">
        <div class="rounded-xl bg-white border border-slate-200 p-2.5 text-slate-700 leading-relaxed">
          Hi! Need help launching your first campaign, connecting Gmail/SMTP, or writing cold emails? Pick a quick topic below or ask a question.
        </div>
      </div>
      <div class="px-3 py-2 flex flex-wrap gap-1.5 border-t border-slate-100 bg-white">
        <button type="button" data-sg-q="How does pricing work?" class="rounded-full bg-slate-100 hover:bg-slate-200 px-2.5 py-1 text-[11px] font-semibold text-[#062056]">Pricing</button>
        <button type="button" data-sg-q="How do I write cold emails?" class="rounded-full bg-slate-100 hover:bg-slate-200 px-2.5 py-1 text-[11px] font-semibold text-[#062056]">Email Guide</button>
        <button type="button" data-sg-q="How do I connect Gmail or SMTP?" class="rounded-full bg-slate-100 hover:bg-slate-200 px-2.5 py-1 text-[11px] font-semibold text-[#062056]">Connect Inbox</button>
        <button type="button" data-sg-q="Contact support email" class="rounded-full bg-slate-100 hover:bg-slate-200 px-2.5 py-1 text-[11px] font-semibold text-[#062056]">Support</button>
      </div>
      <form id="sg-chat-form" class="p-2.5 border-t border-slate-200 bg-white flex gap-2">
        <input id="sg-chat-input" type="text" placeholder="Ask anything about sellGym..." class="flex-1 rounded-xl border border-slate-200 px-3 py-1.5 text-xs focus:outline-none focus:border-[#062056]" />
        <button type="submit" class="rounded-xl bg-[#062056] text-white px-3 py-1.5 text-xs font-bold hover:bg-[#0B2F70]">Ask</button>
      </form>
    </div>
    <button id="sg-chat-toggle" type="button" class="ml-auto flex items-center gap-2 rounded-full bg-[#062056] text-white px-4 py-3 text-xs font-extrabold shadow-xl ring-2 ring-[#84F500] hover:bg-[#0B2F70] transition-transform hover:-translate-y-0.5">
      <span class="h-2 w-2 rounded-full bg-[#84F500]"></span>
      <span>Help &amp; Guide</span>
    </button>
  `;
  document.body.appendChild(root);

  const box = root.querySelector('#sg-chat-box');
  const toggle = root.querySelector('#sg-chat-toggle');
  const close = root.querySelector('#sg-chat-close');
  const msgs = root.querySelector('#sg-chat-messages');
  const form = root.querySelector('#sg-chat-form');
  const input = root.querySelector('#sg-chat-input');

  function appendMsg(html, fromUser = false) {
    const el = document.createElement('div');
    el.className = fromUser
      ? 'ml-8 rounded-xl bg-[#062056] text-white p-2.5 leading-relaxed'
      : 'mr-4 rounded-xl bg-white border border-slate-200 p-2.5 text-slate-700 leading-relaxed';
    el.innerHTML = html;
    msgs.appendChild(el);
    msgs.scrollTop = msgs.scrollHeight;
  }

  function respond(question) {
    const clean = question.replace(/[<>]/g, '');
    appendMsg(clean, true);
    const hit = answers.find(a => a.match.test(question.toLowerCase()));
    const reply = hit
      ? hit.reply
      : 'Good question! Start with our <a href="/guide" class="underline font-bold text-[#0B2F70]">Cold Email Playbook</a> or email us directly at <a href="mailto:sellgym.support@gmail.com" class="underline font-bold text-[#0B2F70]">sellgym.support@gmail.com</a>.';
    setTimeout(() => appendMsg(reply, false), 150);
  }

  toggle.addEventListener('click', () => box.classList.toggle('hidden'));
  close.addEventListener('click', () => box.classList.add('hidden'));
  root.querySelectorAll('[data-sg-q]').forEach(btn => {
    btn.addEventListener('click', () => respond(btn.getAttribute('data-sg-q') || ''));
  });
  form.addEventListener('submit', e => {
    e.preventDefault();
    const val = (input.value || '').trim();
    if (!val) return;
    input.value = '';
    respond(val);
  });
})();

// 8. Scroll Reveal Observer (synchronously reveals in-view sections, with failsafe)
const revealEls = document.querySelectorAll('.reveal');
function revealInView() {
  const cutoff = (window.innerHeight || 900) * 1.15;
  revealEls.forEach(el => {
    if (!el.classList.contains('is-visible')) {
      const rect = el.getBoundingClientRect();
      if (rect.top < cutoff) {
        el.classList.add('is-visible');
      }
    }
  });
}

if ('IntersectionObserver' in window && revealEls.length > 0) {
  revealInView();
  const observer = new IntersectionObserver(
    entries => {
      entries.forEach(entry => {
        if (entry.isIntersecting) {
          entry.target.classList.add('is-visible');
          observer.unobserve(entry.target);
        }
      });
    },
    { threshold: 0.01, rootMargin: '250px 0px' }
  );
  revealEls.forEach(el => {
    if (!el.classList.contains('is-visible')) observer.observe(el);
  });
  window.addEventListener('hashchange', revealInView);
  setTimeout(() => {
    revealEls.forEach(el => el.classList.add('is-visible'));
  }, 450);
} else {
  revealEls.forEach(el => el.classList.add('is-visible'));
}

// 9. Pause off-screen decorative mascot/sticker animations to save CPU/GPU
const animatedBrandEls = document.querySelectorAll('[data-sg-animate]');
if ('IntersectionObserver' in window && animatedBrandEls.length > 0) {
  const animObserver = new IntersectionObserver(
    entries => {
      entries.forEach(entry => {
        entry.target.classList.toggle('sg-paused', !entry.isIntersecting);
      });
    },
    { rootMargin: '80px 0px' }
  );
  animatedBrandEls.forEach(el => animObserver.observe(el));
}

// 10. Smart High-CTR Conversion Modal (single-fire: 18s delay OR exit intent)
//     + subtle rotating value toast (non-intrusive, honest product facts only).
(function initConversionPrompts() {
  const MODAL_KEY = 'sg_trial_modal_dismissed_v1';
  const TOAST_KEY = 'sg_value_toast_dismissed_v1';

  let modalShown = false;
  let modalEl = null;

  function dismissModal() {
    if (!modalEl) return;
    modalEl.classList.add('hidden');
    try {
      sessionStorage.setItem(MODAL_KEY, '1');
    } catch {}
  }

  function showTrialModal() {
    if (modalShown) return;
    try {
      if (sessionStorage.getItem(MODAL_KEY) === '1') return;
    } catch {}
    modalShown = true;

    modalEl = document.createElement('div');
    modalEl.id = 'sg-trial-modal';
    modalEl.setAttribute('role', 'dialog');
    modalEl.setAttribute('aria-modal', 'true');
    modalEl.setAttribute('aria-label', 'Start your 14-day free sellGym trial');
    modalEl.className = 'fixed inset-0 z-50 flex items-center justify-center p-4 bg-[#041438]/65 backdrop-blur-sm';
    modalEl.innerHTML = `
      <div class="relative w-full max-w-md rounded-3xl bg-white border border-slate-200 shadow-2xl p-6 sm:p-8 text-center space-y-5">
        <button
          type="button"
          data-sg-modal-close
          aria-label="Close popup"
          class="absolute right-4 top-4 h-8 w-8 rounded-full bg-slate-100 hover:bg-slate-200 text-slate-600 font-bold text-lg leading-none flex items-center justify-center"
        >&times;</button>
        <div class="inline-flex items-center gap-1.5 rounded-full bg-[#84F500]/20 border border-[#69C700]/40 px-3 py-1 text-[11px] font-extrabold uppercase tracking-wider text-[#062056]">
          No Credit Card Required
        </div>
        <h2 class="text-2xl sm:text-3xl font-extrabold tracking-tight text-[#062056] leading-tight">
          Stop losing replies &amp; unpaid invoices.
        </h2>
        <p class="text-sm text-slate-600 leading-relaxed">
          Launch your first branded follow-up sequence in 60 seconds with <strong>14 days free</strong> — 2 inboxes, 500 emails &amp; 500 contacts included.
        </p>
        <div class="space-y-2.5 pt-1">
          <a
            href="https://app.sellgym.in/signup"
            class="block w-full rounded-2xl bg-[#84F500] hover:bg-[#76dc00] text-[#062056] font-extrabold text-sm py-3.5 px-5 transition-colors shadow-sm"
          >
            Start Free 14-Day Trial →
          </a>
          <a
            href="https://app.sellgym.in/domain-check"
            class="block w-full rounded-2xl border border-slate-200 hover:bg-slate-50 text-[#062056] font-bold text-xs py-3 px-5 transition-colors"
          >
            Or run a free SPF / DMARC / TLS domain check
          </a>
        </div>
        <button
          type="button"
          data-sg-modal-close
          class="text-xs font-semibold text-slate-400 hover:text-slate-600"
        >
          No thanks, I'll keep browsing
        </button>
      </div>
    `;
    modalEl.addEventListener('click', (e) => {
      if (e.target === modalEl || e.target.closest('[data-sg-modal-close]')) {
        dismissModal();
      }
    });
    document.body.appendChild(modalEl);
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && modalEl && !modalEl.classList.contains('hidden')) {
      dismissModal();
    }
  });

  // Trigger once after 18s of reading OR desktop exit intent (never spams every second)
  setTimeout(showTrialModal, 18000);
  document.addEventListener('mouseout', (e) => {
    if (!e.relatedTarget && e.clientY <= 4) {
      showTrialModal();
    }
  });

  // Subtle bottom-left rotating product highlight toast (desktop/tablet, dismissible)
  try {
    if (sessionStorage.getItem(TOAST_KEY) === '1') return;
  } catch {}

  const highlights = [
    { badge: '14-Day Trial', text: '2 inboxes & 500 emails free — no card needed.' },
    { badge: 'Auto-Stop', text: 'Follow-ups stop the moment a real human replies.' },
    { badge: 'Free Tool', text: 'Check SPF, DMARC, TLS & headers in 5 seconds.', href: 'https://app.sellgym.in/domain-check', cta: 'Check →' },
    { badge: 'Compliant', text: 'Visible CAN-SPAM unsubscribe link on every send.' },
  ];

  const toast = document.createElement('div');
  toast.id = 'sg-value-toast';
  toast.className = 'hidden sm:flex fixed left-4 bottom-4 z-40 max-w-xs items-start gap-2.5 rounded-2xl bg-white/95 backdrop-blur border border-slate-200 shadow-lg p-3.5 text-left transition-all';
  toast.innerHTML = `
    <div class="flex-1 min-w-0">
      <div class="flex items-center gap-1.5">
        <span class="h-2 w-2 rounded-full bg-[#69C700]"></span>
        <span data-sg-toast-badge class="text-[10px] font-extrabold uppercase tracking-wider text-[#062056]"></span>
      </div>
      <p data-sg-toast-text class="text-xs text-slate-700 mt-1 leading-snug"></p>
      <a data-sg-toast-link href="https://app.sellgym.in/signup" class="inline-block text-xs font-extrabold text-[#062056] hover:text-[#0B2F70] underline mt-1.5">Start Free →</a>
    </div>
    <button type="button" data-sg-toast-close aria-label="Dismiss tip" class="text-slate-400 hover:text-slate-700 text-base leading-none px-1">&times;</button>
  `;
  const badgeEl = toast.querySelector('[data-sg-toast-badge]');
  const textEl = toast.querySelector('[data-sg-toast-text]');
  const linkEl = toast.querySelector('[data-sg-toast-link]');
  let idx = 0;

  function renderToast() {
    const h = highlights[idx % highlights.length];
    badgeEl.textContent = h.badge;
    textEl.textContent = h.text;
    linkEl.href = h.href || 'https://app.sellgym.in/signup';
    linkEl.textContent = h.cta || 'Start Free →';
    idx += 1;
  }

  toast.querySelector('[data-sg-toast-close]').addEventListener('click', () => {
    toast.remove();
    try {
      sessionStorage.setItem(TOAST_KEY, '1');
    } catch {}
  });

  setTimeout(() => {
    renderToast();
    document.body.appendChild(toast);
    const timer = setInterval(() => {
      if (!document.body.contains(toast)) {
        clearInterval(timer);
        return;
      }
      renderToast();
    }, 8000);
  }, 4000);
})();

// 11. Referral Code Capture & Auto-Forwarding to app.sellgym.in/signup
(function initReferralTracking() {
  const REF_KEY = 'sg_ref_code_v1';
  let ref = '';
  try {
    const params = new URLSearchParams(window.location.search);
    const urlRef = (params.get('ref') || '').trim().toUpperCase();
    if (/^[A-Z0-9-]{4,32}$/.test(urlRef)) {
      localStorage.setItem(REF_KEY, urlRef);
      ref = urlRef;
    } else {
      ref = (localStorage.getItem(REF_KEY) || '').trim().toUpperCase();
    }
  } catch {}
  if (!ref) return;

  function tagLinks() {
    document.querySelectorAll('a[href*="app.sellgym.in"]').forEach((a) => {
      try {
        const u = new URL(a.href);
        if (!u.searchParams.has('ref')) {
          u.searchParams.set('ref', ref);
          a.href = u.toString();
        }
      } catch {}
    });
  }
  tagLinks();
  setTimeout(tagLinks, 1000);
})();

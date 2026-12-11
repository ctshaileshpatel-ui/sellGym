import './style.css';
import { inject } from '@vercel/analytics';

// Initialize Vercel Web Analytics
inject();

// 1. Mobile Navigation Drawer
const mobileMenuBtn = document.getElementById('mobile-menu-btn');
const mobileDrawer = document.getElementById('mobile-drawer');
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

// 6. Scroll Reveal Observer
const revealEls = document.querySelectorAll('.reveal');
if ('IntersectionObserver' in window && revealEls.length > 0) {
  const observer = new IntersectionObserver(
    entries => {
      entries.forEach(entry => {
        if (entry.isIntersecting) {
          entry.target.classList.add('is-visible');
          observer.unobserve(entry.target);
        }
      });
    },
    { threshold: 0.12 }
  );
  revealEls.forEach(el => observer.observe(el));
} else {
  revealEls.forEach(el => el.classList.add('is-visible'));
}

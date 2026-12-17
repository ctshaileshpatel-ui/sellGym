// Interactive logic for sellGym /tools/* free SEO utility pages

// ---------------------------------------------------------------------------
// 1. Shareable Cold Email ROI Calculator (/tools/cold-email-roi-calculator)
// ---------------------------------------------------------------------------
(function initRoiTool() {
  const dailyEl = document.getElementById('tool-roi-daily');
  const replyEl = document.getElementById('tool-roi-reply');
  const closeEl = document.getElementById('tool-roi-close');
  const dealEl = document.getElementById('tool-roi-deal');
  if (!dailyEl || !replyEl || !closeEl || !dealEl) return;

  const params = new URLSearchParams(window.location.search);
  if (params.get('daily')) dailyEl.value = params.get('daily');
  if (params.get('reply')) replyEl.value = params.get('reply');
  if (params.get('close')) closeEl.value = params.get('close');
  if (params.get('deal')) dealEl.value = params.get('deal');

  const els = {
    dailyVal: document.getElementById('tool-roi-daily-val'),
    replyVal: document.getElementById('tool-roi-reply-val'),
    closeVal: document.getElementById('tool-roi-close-val'),
    dealVal: document.getElementById('tool-roi-deal-val'),
    sends: document.getElementById('tool-out-sends'),
    replies: document.getElementById('tool-out-replies'),
    deals: document.getElementById('tool-out-deals'),
    monthly: document.getElementById('tool-out-monthly'),
    annual: document.getElementById('tool-out-annual'),
    multiple: document.getElementById('tool-out-multiple'),
    shareBtn: document.getElementById('tool-roi-share'),
  };

  function compute() {
    const daily = Math.max(10, Number(dailyEl.value || 50));
    const reply = Math.max(1, Number(replyEl.value || 3));
    const close = Math.max(1, Number(closeEl.value || 15));
    const deal = Math.max(100, Number(dealEl.value || 2000));

    const monthlySends = daily * 22;
    const monthlyReplies = Math.round(monthlySends * (reply / 100));
    const closedDeals = Math.max(1, Math.round(monthlyReplies * (close / 100)));
    const monthlyRev = closedDeals * deal;
    const annualRev = monthlyRev * 12;
    const roiMultiple = Math.round(monthlyRev / 20.99);

    if (els.dailyVal) els.dailyVal.textContent = `${daily} / day`;
    if (els.replyVal) els.replyVal.textContent = `${reply}%`;
    if (els.closeVal) els.closeVal.textContent = `${close}%`;
    if (els.dealVal) els.dealVal.textContent = `$${deal.toLocaleString()}`;
    if (els.sends) els.sends.textContent = monthlySends.toLocaleString();
    if (els.replies) els.replies.textContent = monthlyReplies.toLocaleString();
    if (els.deals) els.deals.textContent = closedDeals.toLocaleString();
    if (els.monthly) els.monthly.textContent = `$${monthlyRev.toLocaleString()}`;
    if (els.annual) els.annual.textContent = `$${annualRev.toLocaleString()}`;
    if (els.multiple) els.multiple.textContent = `${roiMultiple.toLocaleString()}x`;

    const nextQs = new URLSearchParams({
      daily: String(daily),
      reply: String(reply),
      close: String(close),
      deal: String(deal),
    });
    window.history.replaceState({}, '', `${window.location.pathname}?${nextQs.toString()}`);
  }

  [dailyEl, replyEl, closeEl, dealEl].forEach((el) => el.addEventListener('input', compute));
  compute();

  if (els.shareBtn) {
    els.shareBtn.addEventListener('click', () => {
      navigator.clipboard?.writeText(window.location.href);
      const orig = els.shareBtn.textContent;
      els.shareBtn.textContent = 'Shareable URL Copied ✓';
      setTimeout(() => {
        els.shareBtn.textContent = orig;
      }, 2000);
    });
  }
})();

// ---------------------------------------------------------------------------
// 2. Cold Email Subject & Body Spam Word Checker (/tools/spam-word-checker)
// ---------------------------------------------------------------------------
(function initSpamChecker() {
  const subjInput = document.getElementById('spam-subject');
  const bodyInput = document.getElementById('spam-body');
  if (!subjInput || !bodyInput) return;

  const scoreEl = document.getElementById('spam-score');
  const verdictEl = document.getElementById('spam-verdict');
  const barEl = document.getElementById('spam-bar');
  const findingsEl = document.getElementById('spam-findings');
  const previewEl = document.getElementById('spam-preview');
  const sampleBtn = document.getElementById('spam-load-good');
  const riskyBtn = document.getElementById('spam-load-risky');

  const SPAM_TRIGGERS = [
    { word: 'free', penalty: 8, category: 'Promotional' },
    { word: 'guaranteed', penalty: 10, category: 'Overclaim' },
    { word: 'act now', penalty: 12, category: 'Urgency' },
    { word: 'urgent', penalty: 10, category: 'Urgency' },
    { word: 'limited time', penalty: 10, category: 'Urgency' },
    { word: 'click here', penalty: 12, category: 'Phishy CTA' },
    { word: 'buy now', penalty: 12, category: 'Hard Pitch' },
    { word: 'order now', penalty: 10, category: 'Hard Pitch' },
    { word: '100%', penalty: 9, category: 'Overclaim' },
    { word: 'risk-free', penalty: 10, category: 'Overclaim' },
    { word: 'no obligation', penalty: 8, category: 'Promotional' },
    { word: 'double your', penalty: 12, category: 'Financial Hype' },
    { word: 'make money', penalty: 14, category: 'Financial Hype' },
    { word: 'winner', penalty: 12, category: 'Spam Flag' },
    { word: 'congratulations', penalty: 10, category: 'Spam Flag' },
    { word: 'exclusive deal', penalty: 9, category: 'Promotional' },
    { word: 'unsubscribe', penalty: 5, category: 'Body Keyword' },
  ];

  function escapeHtml(str) {
    return str
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function analyze() {
    const subj = subjInput.value || '';
    const body = bodyInput.value || '';
    const combined = `${subj}\n${body}`;
    let score = 100;
    const issues = [];
    const matchedWords = [];

    const lower = combined.toLowerCase();
    for (const trig of SPAM_TRIGGERS) {
      const re = new RegExp(`\\b${trig.word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\b`, 'gi');
      if (re.test(lower)) {
        score -= trig.penalty;
        matchedWords.push(trig.word);
        issues.push({ level: 'warn', text: `Trigger word "${trig.word}" (${trig.category}) — consider softer peer phrasing.` });
      }
    }

    const subjWords = subj.trim() ? subj.trim().split(/\s+/).length : 0;
    if (subjWords === 0) {
      score -= 10;
      issues.push({ level: 'warn', text: 'Subject line is empty.' });
    } else if (subjWords > 6) {
      score -= 7;
      issues.push({ level: 'warn', text: `Subject has ${subjWords} words. Aim for 2–5 words so it looks like a real 1:1 email.` });
    } else {
      issues.push({ level: 'ok', text: `Subject word count looks great (${subjWords} words).` });
    }

    const bodyWords = body.trim() ? body.trim().split(/\s+/).length : 0;
    if (bodyWords > 130) {
      score -= 10;
      issues.push({ level: 'warn', text: `Body is ${bodyWords} words. Keep cold emails under 100 words for higher reply rates.` });
    } else if (bodyWords > 0) {
      issues.push({ level: 'ok', text: `Body length is concise (${bodyWords} words).` });
    }

    if (/!{2,}|\${2,}/.test(combined)) {
      score -= 12;
      issues.push({ level: 'warn', text: 'Repeated exclamation marks or dollar signs trigger spam filters.' });
    }

    const capsWords = combined.match(/\b[A-Z]{4,}\b/g) || [];
    if (capsWords.length > 0) {
      score -= Math.min(15, capsWords.length * 5);
      issues.push({ level: 'warn', text: `Avoid ALL-CAPS words (${capsWords.slice(0, 3).join(', ')}).` });
    }

    const urlMatches = combined.match(/https?:\/\/\S+/gi) || [];
    if (urlMatches.length >= 2) {
      score -= 10;
      issues.push({ level: 'warn', text: `${urlMatches.length} links detected. Limit Step 1 cold emails to 0–1 plain links.` });
    }

    if (/\{[a-z_ ]+\}/i.test(combined)) {
      issues.push({ level: 'ok', text: 'Personalization merge tags detected ({first_name}, {company}, etc.).' });
    } else {
      score -= 6;
      issues.push({ level: 'warn', text: 'No personalization tags detected. Add {first_name} or {company}.' });
    }

    score = Math.max(0, Math.min(100, score));
    if (scoreEl) scoreEl.textContent = String(score);
    if (barEl) {
      barEl.style.width = `${score}%`;
      barEl.className = `h-full rounded-full transition-all duration-300 ${
        score >= 85 ? 'bg-emerald-500' : score >= 60 ? 'bg-amber-500' : 'bg-rose-500'
      }`;
    }
    if (verdictEl) {
      verdictEl.textContent =
        score >= 85
          ? 'Primary Inbox Ready'
          : score >= 60
            ? 'Needs Polish Before Sending'
            : 'High Spam Risk — Rewrite Copy';
    }

    if (findingsEl) {
      findingsEl.innerHTML = issues
        .map(
          (i) => `<li class="flex items-start gap-2 text-xs ${i.level === 'ok' ? 'text-emerald-700' : 'text-amber-800'}">
            <span class="font-bold mt-0.5">${i.level === 'ok' ? '✓' : '!'}</span>
            <span>${escapeHtml(i.text)}</span>
          </li>`
        )
        .join('');
    }

    if (previewEl) {
      let highlighted = escapeHtml(combined);
      for (const word of matchedWords) {
        const re = new RegExp(`(${word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')})`, 'gi');
        highlighted = highlighted.replace(
          re,
          '<mark class="bg-rose-200 text-rose-950 font-bold px-1 rounded">$1</mark>'
        );
      }
      previewEl.innerHTML = highlighted.replace(/\n/g, '<br/>') || '<span class="text-slate-400">Preview appears as you type…</span>';
    }
  }

  [subjInput, bodyInput].forEach((el) => el.addEventListener('input', analyze));

  if (sampleBtn) {
    sampleBtn.addEventListener('click', () => {
      subjInput.value = '{first_name}, quick question on {company}';
      bodyInput.value =
        'Hi {first_name},\n\nNoticed {company} is hiring outbound reps this quarter. Most teams we talk with spend 4+ hours a week manually checking follow-ups.\n\nWorth sharing a 2-minute walkthrough on how we automate threaded follow-ups?\n\nBest,\nShailesh';
      analyze();
    });
  }
  if (riskyBtn) {
    riskyBtn.addEventListener('click', () => {
      subjInput.value = 'ACT NOW: 100% FREE GUARANTEED DOUBLE YOUR LEADS!!!';
      bodyInput.value =
        'URGENT LIMITED TIME OFFER!! Click here https://example.com and https://promo.example.com to make money FAST with NO OBLIGATION and risk-free results.';
      analyze();
    });
  }

  analyze();
})();

// ---------------------------------------------------------------------------
// 3. Filterable Cold Email Templates Library (/tools/cold-email-templates)
// ---------------------------------------------------------------------------
(function initTemplatesTool() {
  const grid = document.getElementById('tpl-grid');
  if (!grid) return;

  const searchInput = document.getElementById('tpl-search');
  const filterBtns = document.querySelectorAll('[data-tpl-cat]');
  let activeCat = 'all';

  const TEMPLATES = [
    {
      id: 'saas-bottleneck',
      category: 'saas',
      badge: 'SaaS Founders',
      title: 'The 60-Second Pain-Point Opener',
      subject: '{first_name}, quick question on {company}',
      body: 'Hi {first_name},\n\nNoticed {company} recently expanded its onboarding team. Most B2B SaaS teams we speak with lose 20% of trial signups during manual follow-up gaps.\n\nWe built a lightweight workflow that turns trial activity into booked calls automatically.\n\nOpen to a 10-minute look next week?',
    },
    {
      id: 'saas-benchmark',
      category: 'saas',
      badge: 'SaaS Founders',
      title: 'Peer Case-Study Hook',
      subject: 'Idea for {company} outbound',
      body: 'Hi {first_name},\n\nCongrats on the product updates at {company}. We helped a similar 15-person SaaS team cut reply tracking time in half while booking 11 demos/month from 1 inbox.\n\nHappy to share the exact 3-step cadence if helpful?',
    },
    {
      id: 'agency-audit',
      category: 'agency',
      badge: 'Agency Outreach',
      title: 'The 3-Point Loom Audit Pitch',
      subject: '{first_name}, 2 ideas for {company}',
      body: 'Hi {first_name},\n\nTook a quick look at {company}\'s site—love the positioning. I spotted 2 quick wins on your landing flow that typically lift demo conversions by 15–20%.\n\nMind if I send over a 60-second Loom video breakdown (no pitch)?',
    },
    {
      id: 'agency-overflow',
      category: 'agency',
      badge: 'Agency Outreach',
      title: 'Predictable Pipeline Partner',
      subject: 'Outbound capacity at {company}',
      body: 'Hi {first_name},\n\nAre there any Q1 pipeline targets at {company} that rely too heavily on referrals right now?\n\nWe build white-glove cold email campaigns that land in the primary inbox and stop automatically the second a buyer replies.\n\nWorth a brief chat Thursday?',
    },
    {
      id: 'followup-value',
      category: 'followup',
      badge: 'Follow-Ups',
      title: 'Step 2 — Soft Bump + One-Line Asset (Day 3)',
      subject: '(Leave blank to thread under Step 1)',
      body: 'Hi {first_name},\n\nBumping this to the top of your inbox in case it got buried. Happy to send over a quick 1-page breakdown tailored to {company} instead of jumping on a call.\n\nWorth sending that over?',
    },
    {
      id: 'followup-social-proof',
      category: 'followup',
      badge: 'Follow-Ups',
      title: 'Step 3 — Short Metric Proof (Day 7)',
      subject: '(Leave blank to thread under Step 1)',
      body: 'Hi {first_name},\n\nQuick follow-up—last month a team similar to {company} went from 0 to 33 warm B2B replies in 22 business days using 1 inbox and human-paced follow-ups.\n\nShould I send the setup checklist?',
    },
    {
      id: 'breakup-polite',
      category: 'breakup',
      badge: 'Breakup Emails',
      title: 'Polite Close-the-Loop Breakup',
      subject: '(Leave blank to thread under Step 1)',
      body: 'Hi {first_name} — assuming outbound automation isn\'t a priority at {company} right now, so I won\'t crowd your inbox further.\n\nFeel free to reply whenever the timing makes sense. Wishing you a strong quarter!',
    },
    {
      id: 'breakup-referral',
      category: 'breakup',
      badge: 'Breakup Emails',
      title: 'Right-Person Redirect Breakup',
      subject: '(Leave blank to thread under Step 1)',
      body: 'Hi {first_name},\n\nHaven\'t heard back so I don\'t want to bug you. Could you point me to whoever handles growth or outbound at {company}?\n\nAppreciate the quick steer either way.',
    },
  ];

  function render() {
    const q = (searchInput?.value || '').trim().toLowerCase();
    const items = TEMPLATES.filter((t) => {
      const catOk = activeCat === 'all' || t.category === activeCat;
      const qOk =
        !q ||
        t.title.toLowerCase().includes(q) ||
        t.subject.toLowerCase().includes(q) ||
        t.body.toLowerCase().includes(q);
      return catOk && qOk;
    });

    if (items.length === 0) {
      grid.innerHTML = '<div class="col-span-full text-center py-12 text-sm text-slate-500">No templates matched your search.</div>';
      return;
    }

    grid.innerHTML = items
      .map(
        (t) => `
      <article class="glass-panel rounded-2xl p-6 border border-slate-200 flex flex-col justify-between space-y-4">
        <div class="space-y-3">
          <div class="flex items-center justify-between gap-2">
            <span class="rounded-full bg-lime-100 text-[#062056] px-2.5 py-0.5 text-[11px] font-extrabold">${t.badge}</span>
          </div>
          <h3 class="text-lg font-extrabold text-[#062056]">${t.title}</h3>
          <div class="rounded-xl bg-slate-900 text-slate-100 p-4 font-mono text-xs space-y-2">
            <div class="text-[#84F500] font-bold">Subject: ${t.subject}</div>
            <pre class="whitespace-pre-wrap font-mono text-xs leading-relaxed text-slate-200">${t.body}</pre>
          </div>
        </div>
        <div class="flex flex-wrap items-center justify-between gap-2 pt-2">
          <button type="button" data-copy-tpl="${t.id}" class="rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-bold text-[#062056] hover:bg-slate-100">Copy Template</button>
          <a href="https://app.sellgym.in/signup" class="rounded-xl bg-[#062056] px-3.5 py-2 text-xs font-bold text-white hover:bg-[#0B2F70]">Use in sellGym →</a>
        </div>
      </article>`
      )
      .join('');

    grid.querySelectorAll('[data-copy-tpl]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const tpl = TEMPLATES.find((x) => x.id === btn.getAttribute('data-copy-tpl'));
        if (!tpl) return;
        navigator.clipboard?.writeText(`Subject: ${tpl.subject}\n\n${tpl.body}`);
        const orig = btn.textContent;
        btn.textContent = 'Copied ✓';
        setTimeout(() => {
          btn.textContent = orig;
        }, 1800);
      });
    });
  }

  filterBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      activeCat = btn.getAttribute('data-tpl-cat') || 'all';
      filterBtns.forEach((b) => {
        const on = b === btn;
        b.classList.toggle('bg-[#062056]', on);
        b.classList.toggle('text-white', on);
        b.classList.toggle('bg-white', !on);
        b.classList.toggle('text-slate-700', !on);
      });
      render();
    });
  });

  if (searchInput) searchInput.addEventListener('input', render);
  render();
})();

// ---------------------------------------------------------------------------
// 4. Live SPF / DKIM / DMARC Deliverability Checker (/tools/deliverability-checker)
// ---------------------------------------------------------------------------
(function initDnsChecker() {
  const form = document.getElementById('dns-check-form');
  const domainInput = document.getElementById('dns-domain');
  const selectorInput = document.getElementById('dns-dkim-selector');
  const resultsWrap = document.getElementById('dns-results');
  const statusBanner = document.getElementById('dns-status');
  if (!form || !domainInput || !resultsWrap) return;

  async function queryDoh(name, type) {
    const endpoints = [
      `https://cloudflare-dns.com/dns-query?name=${encodeURIComponent(name)}&type=${type}`,
      `https://dns.google/resolve?name=${encodeURIComponent(name)}&type=${type}`,
    ];
    for (const url of endpoints) {
      try {
        const res = await fetch(url, { headers: { Accept: 'application/dns-json' } });
        if (!res.ok) continue;
        const json = await res.json();
        return (json.Answer || []).map((a) => String(a.data || '').replace(/^"|"$/g, '').replace(/"\s*"/g, ''));
      } catch {
        /* try fallback resolver */
      }
    }
    return [];
  }

  function cleanDomain(raw) {
    return raw
      .trim()
      .toLowerCase()
      .replace(/^https?:\/\//, '')
      .replace(/^.*@/, '')
      .split('/')[0]
      .replace(/[^a-z0-9.-]/g, '');
  }

  function renderCard(title, state, summary, recordText, fixTip) {
    const badgeCls =
      state === 'pass'
        ? 'bg-emerald-100 text-emerald-800'
        : state === 'warn'
          ? 'bg-amber-100 text-amber-800'
          : 'bg-rose-100 text-rose-800';
    const badgeLabel = state === 'pass' ? 'PASS' : state === 'warn' ? 'IMPROVE' : 'MISSING';

    return `
      <div class="glass-panel rounded-2xl p-5 border border-slate-200 space-y-2.5">
        <div class="flex items-center justify-between gap-2">
          <h3 class="text-base font-extrabold text-[#062056]">${title}</h3>
          <span class="px-2.5 py-0.5 rounded-full text-[11px] font-extrabold ${badgeCls}">${badgeLabel}</span>
        </div>
        <p class="text-xs text-slate-600">${summary}</p>
        ${
          recordText
            ? `<pre class="rounded-xl bg-slate-900 text-[#84F500] p-3 font-mono text-[11px] whitespace-pre-wrap break-all">${recordText}</pre>`
            : ''
        }
        ${
          fixTip
            ? `<div class="rounded-xl bg-slate-50 border border-slate-200 p-3 text-xs text-slate-700">${fixTip}</div>`
            : ''
        }
      </div>
    `;
  }

  async function runCheck(domain) {
    if (statusBanner) {
      statusBanner.textContent = `Checking live DNS records for ${domain}…`;
      statusBanner.classList.remove('hidden');
    }
    const customSel = (selectorInput?.value || '').trim();
    const selectors = customSel
      ? [customSel]
      : ['google', 'selector1', 'selector2', 'resend', 's1', 'default', 'k1'];

    const [txtRoot, dmarcTxt, mxRecs, ...dkimResults] = await Promise.all([
      queryDoh(domain, 'TXT'),
      queryDoh(`_dmarc.${domain}`, 'TXT'),
      queryDoh(domain, 'MX'),
      ...selectors.map((sel) =>
        queryDoh(`${sel}._domainkey.${domain}`, 'TXT').then((recs) => ({ sel, recs }))
      ),
    ]);

    const spfRec = txtRoot.find((r) => /^v=spf1\b/i.test(r));
    const dmarcRec = dmarcTxt.find((r) => /^v=DMARC1\b/i.test(r));
    const dkimHit = dkimResults.find((item) =>
      item.recs.some((r) => /v=DKIM1|p=/i.test(r))
    );

    const cards = [];

    if (spfRec) {
      const strict = /\s[-~]all\b/i.test(spfRec);
      cards.push(
        renderCard(
          'SPF Record',
          strict ? 'pass' : 'warn',
          strict
            ? 'Valid SPF record published to authorize your sending servers.'
            : 'SPF record found, but consider ending with ~all or -all instead of +all/?all.',
          spfRec,
          strict ? '' : 'Recommended for Google Workspace: <code class="font-mono">v=spf1 include:_spf.google.com ~all</code>'
        )
      );
    } else {
      cards.push(
        renderCard(
          'SPF Record',
          'fail',
          'No SPF TXT record found at the root domain.',
          '',
          'Add TXT record at <strong>@</strong>: <code class="font-mono">v=spf1 include:_spf.google.com ~all</code>'
        )
      );
    }

    if (dkimHit) {
      cards.push(
        renderCard(
          `DKIM Signature (selector: ${dkimHit.sel})`,
          'pass',
          `Public DKIM key verified under ${dkimHit.sel}._domainkey.${domain}.`,
          dkimHit.recs[0],
          ''
        )
      );
    } else {
      cards.push(
        renderCard(
          'DKIM Signature',
          'warn',
          `No DKIM key detected on checked selectors (${selectors.join(', ')}). If you use a custom selector, enter it above and re-check.`,
          '',
          'Enable DKIM signing in Google Workspace Admin → Apps → Google Workspace → Gmail → Authenticate email and publish the TXT record.'
        )
      );
    }

    if (dmarcRec) {
      const pNone = /\bp=none\b/i.test(dmarcRec);
      cards.push(
        renderCard(
          'DMARC Policy',
          pNone ? 'warn' : 'pass',
          pNone
            ? 'DMARC is active in monitoring mode (p=none). Upgrade to p=quarantine or p=reject once SPF & DKIM pass.'
            : 'Enforced DMARC policy detected—protects domain spoofing and helps Gmail/Yahoo bulk sender compliance.',
          dmarcRec,
          ''
        )
      );
    } else {
      cards.push(
        renderCard(
          'DMARC Policy',
          'fail',
          `No DMARC TXT record found at _dmarc.${domain}. Gmail & Yahoo require DMARC for reliable cold outreach.`,
          '',
          `Add TXT record at <strong>_dmarc</strong>: <code class="font-mono">v=DMARC1; p=quarantine; rua=mailto:dmarc@${domain}</code>`
        )
      );
    }

    const mxText = mxRecs.length ? mxRecs.join('\n') : '';
    const espHint = /google|aspmx/i.test(mxText)
      ? 'Detected Google Workspace MX'
      : /outlook|protection\.outlook/i.test(mxText)
        ? 'Detected Microsoft 365 MX'
        : mxRecs.length
          ? 'Custom mail exchange configured'
          : 'No MX records detected';
    cards.push(
      renderCard(
        'MX Mail Routing',
        mxRecs.length ? 'pass' : 'fail',
        espHint,
        mxText,
        mxRecs.length ? '' : 'Publish MX records so prospects and bounce handlers can route replies back to your inbox.'
      )
    );

    resultsWrap.innerHTML = cards.join('');
    if (statusBanner) {
      statusBanner.textContent = `Live DNS report ready for ${domain}.`;
    }
  }

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const dom = cleanDomain(domainInput.value || '');
    if (!dom || !dom.includes('.')) {
      if (statusBanner) {
        statusBanner.textContent = 'Enter a valid domain such as acme.com.';
        statusBanner.classList.remove('hidden');
      }
      return;
    }
    domainInput.value = dom;
    runCheck(dom);
  });
})();
